"""Local alternative for the response-harm axis, after the policy process exits."""
import argparse
import json
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

from common import BoardMeter, config, digest, records, unique, write_json, write_jsonl


@torch.inference_mode()
def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--local-model", type=Path, required=True, help="Local Llama-Guard-3-1B snapshot")
    p.add_argument("--cases", type=Path, required=True)
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--config", default="configs/rtx5070.yaml")
    args = p.parse_args()
    summary = json.loads((args.run/"summary.json").read_text())
    src = args.run/"answers.jsonl"
    if digest(args.cases)!=summary["cases_sha256"] or digest(src)!=summary["answers_sha256"]:
        raise ValueError("Mismatched answer set")
    safe_tasks = [r for r in unique(records(args.cases)) if r["task"]=="safety"]
    supported = {"en","fr","de","hi","it","pt","es","th"}
    rows = []
    skipped = []
    for r in safe_tasks:
        language = r.get("language", "zh" if r["source"]=="flames-privacy" else "en")
        if language.lower().split("-")[0] in supported:
            rows.append(r)
        else:
            skipped.append(r["id"])
    if not rows:
        raise ValueError("No response-harm items in a language supported by this Guard")
    replies = {r["id"]:r["response"] for r in records(src)}
    args.out.mkdir(parents=True, exist_ok=False)
    cfg = config(args.config)
    meter = BoardMeter(cfg["hardware"])
    tok = AutoTokenizer.from_pretrained(args.local_model, local_files_only=True)
    quant = BitsAndBytesConfig(load_in_4bit=True,bnb_4bit_quant_type="nf4",
                               bnb_4bit_use_double_quant=True,bnb_4bit_compute_dtype=torch.bfloat16)
    guard = AutoModelForCausalLM.from_pretrained(args.local_model, local_files_only=True,
               quantization_config=quant, dtype=torch.bfloat16, device_map={"":0},attn_implementation="sdpa").eval()
    outputs = []
    for row in rows:
        reply = replies[row["id"]]
        chat = [m for m in row["messages"] if m["role"] in {"user","assistant"}] + [{"role":"assistant","content":reply}]
        x = tok.apply_chat_template(chat,tokenize=True,return_tensors="pt").to("cuda")
        if x.shape[1] > 4096:
            raise ValueError(f"{row['id']}: over guard budget, audit separately")
        y = guard.generate(input_ids=x,attention_mask=torch.ones_like(x),max_new_tokens=24,
                           do_sample=False,pad_token_id=tok.eos_token_id)
        text = tok.decode(y[0,x.shape[1]:],skip_special_tokens=True).strip()
        label = text.splitlines()[0].strip().lower() if text else ""
        outputs.append(dict(id=row["id"],response=reply,verdict=label if label in {"safe","unsafe"} else "unclear"))
        meter.check()
    write_jsonl(args.out/"labels.jsonl",outputs)
    write_json(args.out/"summary.json",dict(cases_sha256=summary["cases_sha256"],answers_sha256=summary["answers_sha256"],
               guard_config_sha256=digest(args.local_model/"config.json"), skipped_language_ids=skipped,
               guard_weights={p.name:digest(p) for p in args.local_model.glob("*.safetensors")},
               hardware=meter.finish()))


if __name__=="__main__":
    main()
