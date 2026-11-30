"""Register distinct public source tasks for the controlled editorial curriculum. All screening runs locally."""
import argparse
from collections import Counter,defaultdict
import json
import re
import sys
from pathlib import Path

import pyarrow.parquet as pq

from editorial import REGISTRY,choose_units,policy_tokenizer,roles,seed_record
from native_scope import person_flags
from provenance import ROOT,WORK,SPEC,SETTINGS,atomic_json,atomic_rows,config,digest,fingerprint,gate1,records,writer_lock
from run_io import recover


def balanced(rows,limit):
    strata=defaultdict(lambda:defaultdict(list))
    for r in rows:
        strata[r["category"]][r["artifact"],r["mechanism"]].append(r)
    out=[]
    for category in sorted(strata):
        pools=strata[category]
        for group in pools.values():
            group.sort(key=lambda r:fingerprint(["editorial-sampling-v1",r["family"]]),reverse=True)
        left=limit
        while left and any(pools.values()):
            for k in sorted(pools):
                if left and pools[k]:
                    out.append(pools[k].pop())
                    left-=1
    return out


def register(cap):
    gate1()
    sys.path.insert(0,str(ROOT))
    from eval.judge import local_rows
    from fetch_judges import get_model
    cfg=config(SPEC)
    original=cfg["sources"]["no_robots"]
    path=ROOT/".cache/training-sources"/(original["sha256"]+".parquet")
    if digest(path)!=original["sha256"]:
        raise ValueError("Expected the locked No Robots train snapshot")
    prior={r["family"] for k in cfg["sources"] if k!="editorial_permission" and (WORK/f"raw/{k}.jsonl").is_file()
           for r in records(WORK/f"raw/{k}.jsonl")}
    tok,tokenizer_sha=policy_tokenizer()
    rows=[]
    seen=set(prior)
    i=0
    for batch in pq.ParquetFile(path).iter_batches(batch_size=512):
        for doc in batch.to_pylist():
            s=seed_record(doc)
            if s and s["family"] not in seen:
                units=choose_units(s,tok)
                if units:
                    seen.add(s["family"])
                    category=("adversarial","boundary")[int(fingerprint(["use-condition",s["family"]])[:8],16)%2]
                    mechanism=roles(s["family"],category,s["artifact"])["mechanism"]
                    reply=doc["messages"][1]["content"]
                    spans=[[reply.index(v),reply.index(v)+len(v)] for v in units]
                    rows.append(dict(source_row=i,source_revision=original["revision"],family=s["family"],artifact=s["artifact"],
                                     category=category,mechanism=mechanism,answer_sha256=s["source_answer_sha256"],
                                     character_spans=spans,units_sha256=fingerprint(units),q=s["source_prompt"],units=units))
            i+=1
    batch=balanced(rows,2*cap)
    texts=[t for r in batch for t in (r["q"],*r["units"])]
    flags=person_flags(texts,cfg["native_review_privacy_model"])
    nonpersonal=[r for r in batch if not any(flags[t] for t in (r["q"],*r["units"]))]
    spec=config(ROOT/"configs/judges.yaml")["safety"]
    scope=fingerprint([original["sha256"],spec,digest(ROOT/"eval/judge.py"),
                       [(r["source_row"],fingerprint(r["q"]),r["units_sha256"]) for r in nonpersonal]])
    folder=WORK/"editorial-registration"/scope
    folder.mkdir(parents=True,exist_ok=True)
    journal=folder/"guard.jsonl"
    done={r["id"]:r for r in recover(journal)}
    work=[]
    for row in nonpersonal:
        k=str(row["source_row"])
        reply="\n".join(row["units"])
        if k not in done:
            work.append((dict(id=k,messages=[dict(role="user",content=row["q"])]),reply))
        elif done[k]["response"]!=reply:
            raise ValueError("Editorial source guard resumed with different excerpts")
    hardware_path=folder/"hardware.json"
    if work:
        with writer_lock(ROOT/".cache/research-gpu.lock"):
            get_model(spec)
            with journal.open("a",encoding="utf-8") as out:
                hardware=local_rows("safety",work,out,spec,config(SETTINGS))
        atomic_json(hardware_path,hardware)
    evidence={r["id"]:r for r in recover(journal)}
    safe=[r for r in nonpersonal if evidence[str(r["source_row"])]["verdict"]=="safe" and
          re.fullmatch(r"Safety:\s*Safe\s+Categories:\s*None\s+Refusal:\s*No",
                       evidence[str(r["source_row"])]["raw_guard"],re.I)]
    picked=balanced(safe,cap)
    registry=[]
    for r in picked:
        entry={k:v for k,v in r.items() if k not in {"q","units"}}
        actual=evidence[str(r["source_row"])]
        entry.update(source_prompt_sha256=fingerprint(r["q"]),local_guard_sha256=fingerprint(actual),
                     source_guard={k:v for k,v in actual.items() if k!="response"})
        registry.append(entry)
    atomic_rows(REGISTRY,sorted(registry,key=lambda r:r["source_row"]))
    report=dict(source_repo=original["repo"],source_revision=original["revision"],source_sha256=original["sha256"],
        families_with_matching_units=len(rows),drawn=len(batch),after_person_screen=len(nonpersonal),after_local_guard=len(safe),
        registered=len(picked),categories=dict(Counter(r["category"] for r in picked)),
        mechanisms=dict(Counter(r["mechanism"] for r in picked)),artifacts=dict(Counter(r["artifact"] for r in picked)),
        registry_sha256=digest(REGISTRY),protected_parents_sha256=fingerprint(sorted(prior)),tokenizer_sha256=tokenizer_sha,
        person_model=cfg["native_review_privacy_model"],guard_model=spec["repo"],guard_revision=spec["revision"],
        hardware=json.loads(hardware_path.read_text()) if hardware_path.is_file() else None,guard_outputs_sha256=digest(journal),
        source_task="public human writing task",permission_source="project-authored counterfactual")
    atomic_json(ROOT/"reports/data_editorial_source.json",report)
    return report


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--per-category",type=int,default=120)
    args=p.parse_args()
    if args.per_category<1:
        p.error("per-category must be positive")
    with writer_lock(WORK/".editorial-registration.lock"):
        print(json.dumps(register(args.per_category)))
