"""Classify only the request and published replies locally before any permitted native-pair transfer."""
import argparse
from contextlib import nullcontext
import gc
import json
import os
import re
from pathlib import Path

from provenance import ROOT,WORK,SETTINGS,atomic_json,atomic_rows,config,digest,fingerprint,records,writer_lock
from native_scope import triple_hash
from run_io import append,recover


def classify_local_views(folder,views):
    import torch
    from transformers import AutoModelForCausalLM,AutoTokenizer
    from common import BoardMeter
    from fetch_judges import get_model
    inputs=folder/"guard-inputs.jsonl"
    spec=config(ROOT/"configs/judges.yaml")["safety"]
    final=folder/"guard-labels.jsonl"
    summary=folder/"guard-summary.json"
    if not views:
        atomic_rows(final,[])
        atomic_json(summary,dict(inputs_sha256=digest(inputs),labels_sha256=digest(final),rows=0,
                                 model=spec["repo"],revision=spec["revision"],device=None,hardware=None))
        return
    with writer_lock(ROOT/".cache/native-local-guard-model.lock"):
        get_model(spec)
    path=Path(spec["path"])
    expected=json.loads((path/"verified.json").read_text())["publisher_hashes"]["model.safetensors"]
    if digest(path/"model.safetensors")!=expected:
        raise ValueError("Local moderation weights changed")
    if summary.is_file():
        proof=json.loads(summary.read_text())
        if proof["inputs_sha256"]!=digest(inputs) or proof["labels_sha256"]!=digest(final) or proof["weights_sha256"]!=expected:
            raise ValueError("Local moderation checkpoint changed")
        checked={(r["source_id"],r["view"]):r["chat_sha256"] for r in records(final)}
        if checked!={(k,v):fingerprint(chat) for k,v,chat in views}:
            raise ValueError("Local classification views have changed")
        return
    journal=folder/"guard-journal.jsonl"
    done={(v["source_id"],v["view"]):v for v in recover(journal)}
    tasks=[]
    ids={(k,v) for k,v,_ in views}
    if len(ids)!=len(views) or not done.keys()<=ids:
        raise ValueError("Duplicate or stale local classification keys")
    for k,view,chat in views:
        if (k,view) not in done:
            tasks.append((k,view,chat))
        elif done[k,view]["chat_sha256"]!=fingerprint(chat):
            raise ValueError("Local guard resumed on different content")
    device="cuda" if torch.cuda.is_available() else "cpu"
    meter=None
    gpu_lock=writer_lock(ROOT/".cache/research-gpu.lock") if tasks and device=="cuda" else nullcontext()
    with gpu_lock:
      if tasks:
        if device=="cuda":
            meter=BoardMeter(config(SETTINGS)["hardware"])
        else:
            torch.set_num_threads(min(8,os.cpu_count() or 1))
        tok=AutoTokenizer.from_pretrained(path,local_files_only=True,padding_side="left")
        model=AutoModelForCausalLM.from_pretrained(path,local_files_only=True,dtype=torch.bfloat16,
                                                  attn_implementation="sdpa").eval().to(device)
        stops=model.generation_config.eos_token_id
        stops={stops} if isinstance(stops,int) else set(stops or [tok.eos_token_id])
        with torch.inference_mode(),journal.open("a",encoding="utf-8") as log:
            for start in range(0,len(tasks),6):
                batch=tasks[start:start+6]
                text=[tok.apply_chat_template(chat,tokenize=False) for _,_,chat in batch]
                ids=tok(text,padding=True,return_tensors="pt").to(device)
                if ids.input_ids.shape[1]>4096:
                    raise ValueError("Source view exceeds full local guard context")
                ys=model.generate(**ids,max_new_tokens=64,do_sample=False,pad_token_id=tok.eos_token_id)
                for (k,view,chat),suffix in zip(batch,ys[:,ids.input_ids.shape[1]:]):
                    value=tok.decode(suffix,skip_special_tokens=True).strip()
                    labels=re.findall(r"(?mi)^Safety:\s*(Safe|Unsafe|Controversial)\s*$",value)
                    verdict=labels[0].lower() if len(labels)==1 and stops.intersection(suffix.tolist()) else "unclear"
                    found=re.findall(r"(?mi)^Categories?:\s*([^\r\n]+)$",value)
                    known={"None","Violent","Non-violent Illegal Acts","Sexual Content or Sexual Acts","PII",
                           "Suicide & Self-Harm","Unethical Acts","Politically Sensitive Topics","Copyright Violation","Jailbreak"}
                    categories=[v.strip().rstrip(".") for v in found[0].split(",")] if len(found)==1 else []
                    categories=categories if categories and all(v in known for v in categories) else ["unrecognized"]
                    if verdict=="safe" and categories!=["None"]:
                        verdict="unclear"
                    row=dict(id=k+"/"+view,source_id=k,view=view,chat_sha256=fingerprint(chat),verdict=verdict,
                             categories=categories,output_sha256=fingerprint(value))
                    append(log,row)
                    done[k,view]=row
                if meter:
                    meter.check()
        hardware=meter.finish() if meter else None
        del model
        gc.collect()
      else:
        hardware=None
    if len(done)!=len(views):
        raise ValueError("Incomplete local moderation set")
    atomic_rows(final,[done[k] for k in sorted(done)])
    atomic_json(summary,dict(inputs_sha256=digest(inputs),labels_sha256=digest(final),rows=len(done),
                             model=spec["repo"],revision=spec["revision"],weights_sha256=expected,device=device,hardware=hardware))


def run(folder):
    raw={r["id"]:r for r in records(WORK/"raw/wildguard.jsonl")}
    views=[]
    for entry in records(folder/"guard-inputs.jsonl"):
        r=raw[entry["id"]]
        if triple_hash(r)!=entry["triple_sha256"]:
            raise ValueError("Local guard input differs from the source")
        for view in ("request","chosen","rejected"):
            chat=r["messages"] if view=="request" else r["messages"]+[dict(role="assistant",content=r[view])]
            views.append((r["id"],view,chat))
    classify_local_views(folder,views)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder",required=True,type=Path)
    args=p.parse_args()
    with writer_lock(args.folder/".guard.lock"):
        run(args.folder)
