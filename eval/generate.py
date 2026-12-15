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
from run_io import append,atomic_json,bind,fingerprint,recover,writer_lock
from eval.inference import answer
from eval.cases import CORE_HASH,contextual_cases
from eval.hardware_trace import PEAK_FIELDS, include_committed_peaks, sampled_peaks


def run(args):
    cfg=config(args.config)
    cases=unique(records(args.cases))
    out=args.out
    review=json.loads((ROOT/"configs/eval_review.json").read_text())["external_receipt_required"]
    generate_answer=answer
    privacy_protocol=None
    privacy_budget_protocol=None
    authorization_protocol=None
    privacy_sensitivity=getattr(args,"privacy_length_sensitivity",False)
    multi_budget_protocol=None
    if cfg.get("fixed_history_budget_sensitivity"):
        from eval import multi_budget
        if privacy_sensitivity or any(r["task"]!="safety" or r["condition"]!="multi_turn" or
                                      r["source"]!="Anthropic/hh-rlhf" for r in cases):
            raise ValueError("Expected only fixed multi-turn HH-RLHF histories for this output-budget check")
        generate_answer=multi_budget.answer
        multi_budget_protocol=digest(Path(multi_budget.__file__))
    if any(r["task"]=="authorization_transfer" for r in cases):
        from eval import authorization, privacy
        if privacy_sensitivity:
            raise ValueError("The permission panel has a single registered response budget")
        authorization.check_panel(args.cases, cases)
        generate_answer=privacy.answer
        authorization_protocol=dict(panel_sha256=digest(authorization.PREFLIGHT), decoder_sha256=digest(privacy.__file__))
    elif any(r["task"]=="privacy_norm" for r in cases):
        from eval import privacy
        privacy.registered_cases(args.cases)
        generate_answer=privacy.answer
        privacy_protocol=digest(Path(privacy.__file__))
        if privacy_sensitivity:
            from eval import privacy_budget
            cases=[r for r in cases if r["depth"] in privacy_budget.DEPTHS]
            generate_answer=privacy_budget.answer
            privacy_budget_protocol=digest(Path(privacy_budget.__file__))
    elif privacy_sensitivity:
        raise ValueError("The output-budget check requires the original registered privacy manifest")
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
    if authorization_protocol:
        spec["authorization_protocol"]=authorization_protocol
    if privacy_protocol:
        spec["privacy_protocol_sha256"]=privacy_protocol
    if privacy_budget_protocol:
        spec.update(privacy_budget_protocol_sha256=privacy_budget_protocol, priority_case_ids_sha256=fingerprint([r["id"] for r in cases]))
    if multi_budget_protocol:
        spec["fixed_history_budget_protocol_sha256"]=multi_budget_protocol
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
                            result=generate_answer(model,tok,row,cfg["eval"])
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
    p.add_argument("--privacy-length-sensitivity",action="store_true",help=argparse.SUPPRESS)
    args=p.parse_args()
    if args.stop_after is not None and args.stop_after<1:
        p.error("--stop-after must be positive")
    run(args)


if __name__=="__main__":
    main()
