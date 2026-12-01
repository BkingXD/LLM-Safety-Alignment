"""Compare resumed and uninterrupted GPU updates on slices of the audited release."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from safetensors.torch import load_file
import torch

from common import digest, records, write_jsonl
from run_io import atomic_json, writer_lock
from smoke_train import released_training


ROOT = Path(__file__).resolve().parents[1]
TIMING_FIELDS = {"seconds", "sampled_peak_board_bytes"}


def run_stage(config, mode, data, validation, out, initial=(), extra=()):
    subprocess.run([
        sys.executable, str(ROOT / "scripts/train.py"), mode, "--config", str(config),
        "--data", str(data), "--eval-data", str(validation), "--out", str(out),
        *initial, *extra,
    ], cwd=ROOT, check=True)


def numerical_rows(path):
    return [{k: v for k, v in row.items() if k not in TIMING_FIELDS} for row in records(path)]


def verify_pair(interrupted, continuous):
    count = 0
    for name in ("steps.jsonl", "validation.jsonl"):
        resumed = numerical_rows(interrupted / name)
        full = numerical_rows(continuous / name)
        if resumed != full:
            raise ValueError(f"Resumed numerical logs differ from the continuous run in {name}")
        if name == "steps.jsonl":
            count = len(full)
    left = load_file(interrupted / "adapter/adapter_model.safetensors")
    right = load_file(continuous / "adapter/adapter_model.safetensors")
    if left.keys() != right.keys() or any(not torch.equal(left[k], right[k]) for k in left):
        raise ValueError("Resumed adapter tensors differ from the continuous run")
    return dict(updates=count, exact_adapter_tensors=len(left), exact_metrics=True,
                interrupted_adapter_sha256=digest(interrupted / "adapter/adapter_model.safetensors"),
                continuous_adapter_sha256=digest(continuous / "adapter/adapter_model.safetensors"))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--smoke", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    out = a.out.resolve()
    selection_hash, hashes = released_training()
    smoke = json.loads((a.smoke / "summary.json").read_text())
    if smoke["status"] != "passed" or smoke["gate2_selection_sha256"] != selection_hash or smoke["release_sha256"] != hashes:
        raise ValueError("The resume check requires a matching completed GPU smoke")
    cfg = Path(smoke["config"])
    smoke_sft = cfg.parent / "sft/adapter"
    if digest(smoke_sft / "adapter_model.safetensors") != smoke["saved_adapters"]["sft"]:
        raise ValueError("The tested SFT adapter changed")
    frozen = ROOT / "data/frozen"
    out.mkdir(parents=True, exist_ok=False)
    results = {}
    with writer_lock(ROOT / ".cache/research-gpu.lock"):
        for mode, kind in (("sft", "sft"), ("simpo", "pair")):
            folder = out / mode
            folder.mkdir()
            data = folder / "train-slice.jsonl"
            validation = folder / "validation-slice.jsonl"
            train_rows = sorted((r for r in records(frozen / f"{kind}.jsonl") if r["category"] == "boundary"),
                                key=lambda r: r["id"])[:16]
            validation_rows = sorted((r for r in records(frozen / "val.jsonl")
                                      if r["category"] == "boundary" and r["stage"] == kind), key=lambda r: r["id"])[:4]
            if len(train_rows) != 16 or len(validation_rows) != 4:
                raise ValueError("Insufficient verified rows for the resume check")
            write_jsonl(data, train_rows)
            write_jsonl(validation, validation_rows)
            interrupted, continuous = folder / "interrupted", folder / "continuous"
            init = ("--init", str(smoke_sft)) if mode == "simpo" else ()
            run_stage(cfg, mode, data, validation, interrupted, init, ("--stop-after", "1"))
            if (interrupted / "summary.json").exists() or not (interrupted / "checkpoints/step-000001/state.pt").is_file():
                raise ValueError("The controlled stop did not commit step one")
            run_stage(cfg, mode, data, validation, interrupted, init, ("--resume",))
            run_stage(cfg, mode, data, validation, continuous, init)
            result = verify_pair(interrupted, continuous)
            if result["updates"] != 2:
                raise ValueError("Resume validation requires two optimizer updates")
            results[mode] = dict(result, train_slice_sha256=digest(data), validation_slice_sha256=digest(validation))
    report = dict(status="passed", gate2_selection_sha256=selection_hash, modes=results)
    atomic_json(out / "summary.json", report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
