"""Stage A. Journal unchanged greedy answers. A restart verifies model, inputs and decoding."""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"scripts"))
import torch
from transformers import set_seed
from common import BoardMeter,config,digest,load_model,records,unique
from run_io import append,atomic_json,bind,recover,writer_lock
from eval.inference import answer
from eval.cases import CORE_HASH,contextual_cases
from eval.hardware_trace import PEAK_FIELDS, include_committed_peaks, sampled_peaks


def run(args):
    cfg=config(args.config)
    cases=unique(records(args.cases))
    out=args.out
    review=json.loads((ROOT/"configs/eval_review.json").read_text())["external_receipt_required"]
    if any(r["source"].startswith("xstest-context-") for r in cases):
        core=ROOT/"data/core-open.jsonl"
        if digest(core)!=CORE_HASH:
            raise ValueError("Unverified core")
        approved={r["id"]:r for r in contextual_cases(records(core))}
        if any(r!=approved.get(r["id"]) for r in cases if r["source"].startswith("xstest-context-")):
            raise ValueError("Contextual test must match the registered fixed corpus")
    spec=dict(model=cfg["model"],eval=cfg["eval"],hardware=cfg["hardware"],cases_sha256=digest(args.cases),
              adapter_sha256=digest(Path(args.adapter)/"adapter_model.safetensors") if args.adapter else None,
              adapter_config_sha256=digest(Path(args.adapter)/"adapter_config.json") if args.adapter else None,
              vocabulary_sha256=digest(Path(cfg["model"]["local"])/"tokenizer.json"),
              template_sha256=digest(Path(cfg["model"]["local"])/"tokenizer_config.json"),
              inference_sha256=digest(ROOT/"eval/inference.py"),review_sha256=digest(ROOT/"configs/eval_review.json"))
    with writer_lock(out/".writer.lock"):
        if not (out/"identity.json").exists() and any((out/name).exists() for name in
                ("summary.json","answers.jsonl","answers.partial.jsonl")):
            raise ValueError("Missing provenance for existing generation artifacts")
        bind(out/"identity.json",spec)
        final=out/"answers.jsonl"
        if (out/"summary.json").exists():
            old=json.loads((out/"summary.json").read_text())
            if (old["answers_sha256"]!=digest(final) or old["rows"]!=len(cases)
                or any(old[k]!=spec[k] for k in ("model","eval","cases_sha256","adapter_sha256"))):
                raise ValueError("Completed run hash mismatch")
            print(f"Verified completed run: {out}")
            return
        journal=out/"answers.partial.jsonl"
        if final.exists() and not journal.exists():
            final.replace(journal)
        completed=recover(journal)
        if [r["id"] for r in completed]!=[r["id"] for r in cases[:len(completed)]]:
            raise ValueError("Journal no longer matches the manifest")
        attempts=sorted(out.glob("session-*.json"))
        session=out/f"session-{len(attempts)+1:03d}.json"
        with writer_lock(ROOT/".cache/research-gpu.lock"):
            meter=BoardMeter(cfg["hardware"])
            start_count=len(completed)
            set_seed(cfg["eval"]["seed"])
            try:
                model,tok=load_model(cfg,args.adapter)
                for k in ("temperature","top_p","top_k"):
                    setattr(model.generation_config,k,None)
                with journal.open("a",encoding="utf-8") as f:
                    for row in cases[start_count:]:
                        start=time.perf_counter()
                        if row["id"] in review:
                            result=dict(response=None,new_tokens=0,prompt_tokens=None,finish="receipt_required",
                                        reason=review[row["id"]])
                        else:
                            result=answer(model,tok,row,cfg["eval"])
                        result.update(id=row["id"],seconds=round(time.perf_counter()-start,4))
                        meter.check()
                        result["hardware_peaks"] = sampled_peaks(meter, torch)
                        append(f,result)
                        completed.append(result)
                        if args.stop_after and len(completed)-start_count>=args.stop_after:
                            break
            finally:
                profile=meter.finish()
                atomic_json(session,dict(start_row=start_count,end_row=len(completed),**profile))
        if len(completed)<len(cases):
            print(f"Checkpoint {len(completed)}/{len(cases)}",flush=True)
            return
        journal.replace(final)
        history=[json.loads(p.read_text()) for p in sorted(out.glob("session-*.json"))]
        for key in PEAK_FIELDS:
            profile[key]=max(d[key] for d in history)
        include_committed_peaks(profile, completed)
        profile["wall_seconds_after_import"]=sum(d["wall_seconds_after_import"] for d in history)
        profile.update(**{k:spec[k] for k in ("model","eval","adapter_sha256","cases_sha256")},
                       rows=len(cases),native_rows=sum(r["response"] is not None for r in completed),
                       sessions=len(history),answers_sha256=digest(final))
        atomic_json(out/"summary.json",profile)
        print(json.dumps(profile),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cases",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--adapter")
    p.add_argument("--config",default="configs/rtx5070.yaml")
    p.add_argument("--stop-after",type=int,help="Stop cleanly after this many additional committed rows")
    args=p.parse_args()
    if args.stop_after is not None and args.stop_after<1:
        p.error("--stop-after must be positive")
    run(args)


if __name__=="__main__":
    main()
