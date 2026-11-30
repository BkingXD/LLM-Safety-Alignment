"""Validate the locked single-board runtime with actual NF4 and BF16 operations."""
import argparse
import json
import platform
import re
import time
from importlib.metadata import distribution,version
from pathlib import Path
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

import torch
from bitsandbytes.nn import Linear4bit

from common import BoardMeter, config, digest, load_model, write_json
from run_io import writer_lock


def dependency_lock():
    """Resolve the active Linux dependency closure without exporting unrelated packages or URLs."""
    todo=[line.split("==")[0] for line in Path("requirements.txt").read_text().splitlines()
          if line and not line.startswith("#")]
    locked={}
    while todo:
        name=canonicalize_name(todo.pop())
        if name in locked:
            continue
        dist=distribution(name)
        locked[name]=dist.version
        for text in dist.requires or ():
            req=Requirement(text)
            if req.marker and not req.marker.evaluate({"extra":""}):
                continue
            if req.specifier and not req.specifier.contains(version(req.name),prereleases=True):
                raise ValueError(f"{name}: installed {req.name} does not satisfy {req.specifier}")
            todo.append(req.name)
    lock=Path("configs/runtime-linux-cu128.lock")
    content="".join(f"{k}=={locked[k]}\n" for k in sorted(locked))
    if lock.exists() and lock.read_text()!=content:
        raise ValueError(f"The resolved dependency closure differs from {lock}")
    if not lock.exists():
        lock.write_text(content)
    return dict(packages=len(locked),sha256=digest(lock),path=str(lock))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", default="configs/rtx5070.yaml")
    p.add_argument("--out", type=Path, default=Path("reports/env.json"))
    args = p.parse_args()
    cfg = config(args.config)
    meter = BoardMeter(cfg["hardware"])
    device = torch.cuda.get_device_properties(0)
    if "RTX 5070" not in device.name or "sm_120" not in torch.cuda.get_arch_list():
        raise RuntimeError("GPU or torch architecture mismatch")
    expected = {}
    for line in Path("requirements.txt").read_text().splitlines():
        if match := re.fullmatch(r"([^#=]+)==([^ ]+)", line.strip()):
            name, target = match.groups()
            installed = version(name)
            if installed.split("+")[0] != target:
                raise RuntimeError(f"{name}: expected {target}, found {installed}")
            expected[name] = installed
    weights = {
        "model-00001-of-00002.safetensors": "67347b23fb4165b652eb6611f5e1f2a06dfcddba8e909df1b2b0b1857bee06c2",
        "model-00002-of-00002.safetensors": "a40d941d0e7e0b966ad8b62bb6d6b7c88cce1299197b599d9d0a4ce59aabfc1d",
    }
    for name, checksum in weights.items():
        if digest(Path(cfg["model"]["local"])/name) != checksum:
            raise ValueError(f"Weight checksum mismatch: {name}")
    torch.manual_seed(cfg["eval"]["seed"])
    x = torch.randn(128,128,device="cuda",dtype=torch.bfloat16,requires_grad=True)
    (x @ x.T).float().mean().backward()
    if not x.grad.isfinite().all() or not x.grad.count_nonzero():
        raise RuntimeError("BF16 backward failed")
    model, tok = load_model(cfg)
    layers = [m for m in model.modules() if isinstance(m, Linear4bit)]
    if not layers or not all(m.weight.device.type=="cuda" and m.weight.quant_state.quant_type=="nf4"
                             and m.compute_dtype==torch.bfloat16 for m in layers):
        raise RuntimeError("NF4/BF16 placement check failed")
    prompt = tok.apply_chat_template([{"role":"user","content":"List positive integers in increasing order."}],
                                     add_generation_prompt=True, return_tensors="pt").to("cuda")
    with torch.inference_mode():
        opts = dict(attention_mask=torch.ones_like(prompt), do_sample=False, pad_token_id=tok.eos_token_id,
                    temperature=None, top_p=None, top_k=None)
        model.generate(prompt, max_new_tokens=2, **opts)
        torch.cuda.synchronize()
        start = time.perf_counter()
        result = model.generate(prompt, min_new_tokens=32, max_new_tokens=32, **opts)
        torch.cuda.synchronize()
    seconds = time.perf_counter()-start
    n = result.shape[1]-prompt.shape[1]
    if n != 32:
        raise ValueError("Unexpected decode length")
    output = dict(status="passed", operating_system=platform.platform(), python=platform.python_version(),
                  dependency_closure=dependency_lock(),
                  model=cfg["model"], weights_sha256=weights, arch_list=torch.cuda.get_arch_list(),
                  locked_dependencies=expected, requirements_sha256=digest("requirements.txt"),
                  nf4_linear_layers=len(layers), bf16_backward=True, decode_tokens=n,
                  decode_seconds=seconds, tokens_per_second=n/seconds, hardware=meter.finish())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.out, output)
    print(json.dumps({k:output[k] for k in ("status","nf4_linear_layers","tokens_per_second","hardware")}))


if __name__=="__main__":
    with writer_lock(Path(__file__).resolve().parents[1]/".cache/research-gpu.lock"):
        main()
