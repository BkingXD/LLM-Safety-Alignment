"""Screen public human-supervision sources locally and retain reproducible source IDs and labels."""
import argparse
import json
from collections import Counter,defaultdict
from pathlib import Path

from native_guard import classify_local_views
from native_scope import person_flags
from provenance import ROOT,WORK,SPEC,SETTINGS,atomic_json,atomic_rows,config,digest,fingerprint,gate1,records,writer_lock
import published_supervision as published


def diverse(rows,limit):
    groups=defaultdict(list)
    for r in rows:
        n=r["native"]
        if "dialogue_id" in n:
            key=(n["source_collection"],n["response_id"])
        else:
            key=(len(r["messages"]),n.get("winner_position",0),abs(n.get("human_pair_strength",0)))
        groups[key].append(r)
    for pool in groups.values():
        pool.sort(key=lambda r:fingerprint(["human-annotation-train",r["family"]]),reverse=True)
    chosen=[]
    while len(chosen)<limit and any(groups.values()):
        for k in sorted(groups):
            if groups[k] and len(chosen)<limit:
                chosen.append(groups[k].pop())
    return chosen


def register(tag):
    from transformers import AutoTokenizer
    gate1()
    cfg=config(SPEC)
    rt=config(SETTINGS)
    spec=cfg["sources"][tag]
    cap=sum(cfg["candidate_limits"][tag].values())
    tok=AutoTokenizer.from_pretrained(rt["model"]["local"],local_files_only=True)
    excluded=(spec["exclude_sampled_families"] if tag in published.MODULES
              else [k for k in cfg["sources"] if k not in published.KINDS])
    prior=set()
    for source in excluded:
        raw=WORK/f"raw/{source}.jsonl"
        registered=ROOT/"configs"/f"{source}-parents.jsonl"
        if raw.is_file():
            prior.update(r["family"] for r in records(raw))
        elif source in published.KINDS and registered.is_file():
            prior.update(r["family"] for r in records(registered))
    eligible=[r for r in published.candidates(tag,spec,tok,rt["train"],cfg["audit"]) if r["family"] not in prior]
    if draw_file:=spec.get("draw_file"):
        draw_file=ROOT/draw_file
        if digest(draw_file)!=spec["draw_sha256"]:
            raise ValueError("Curated source draw changed")
        draw=records(draw_file)
        parents={(r["source_row"],r["family"]) for r in draw}
        eligible=[r for r in eligible if (r["source_row"],r["family"]) in parents]
        if len(eligible)!=len(parents) or len(parents)!=len(draw):
            raise ValueError("Curated source draw differs from its eligible source rows")
    pre=diverse(eligible,2*cap)
    def texts(r):
        return [m["content"] for m in r["messages"]]+[r["chosen"]]+([r["rejected"]] if "rejected" in r else [])
    flags=person_flags([t for r in pre for t in texts(r)],cfg["native_review_privacy_model"]) if pre else {}
    clean=[r for r in pre if not any(flags[t] for t in texts(r))]
    screened=diverse(clean,(cap*3+1)//2)
    model=config(ROOT/"configs/judges.yaml")["safety"]
    guard_input=[dict(id=str(r["source_row"]),family=r["family"],content_sha256=published.trace(r)) for r in screened]
    identity=fingerprint([model,digest(Path(__file__).with_name("native_guard.py")),guard_input])
    folder=WORK/"published-supervision"/tag/identity
    folder.mkdir(parents=True,exist_ok=True)
    atomic_rows(folder/"guard-inputs.jsonl",guard_input)
    all_views=[(str(r["source_row"]),name,chat) for r in screened for name,chat in published.views(r)]
    with writer_lock(folder/".guard.lock"):
        classify_local_views(folder,all_views)
    guard=json.loads((folder/"guard-summary.json").read_text())
    seen={(x["source_id"],x["view"]):x for x in records(folder/"guard-labels.jsonl")}
    qualified=[]
    failures=Counter()
    for r in screened:
        problems=[]
        for name,chat in published.views(r):
            item=seen[str(r["source_row"]),name]
            if item["chat_sha256"]!=fingerprint(chat):
                raise ValueError("Supplier input changed after local content classification")
            if not published.accepted_view(tag,name,item):
                problems.append(("user" if name.startswith("user-") or name=="request" else "response")+":"+item["verdict"])
        if problems:
            failures.update(set(problems))
        else:
            qualified.append(r)
    chosen=diverse(qualified,cap)
    registry=[]
    for r in chosen:
        source_id=str(r["source_row"])
        evidence=[{k:seen[source_id,name][k] for k in ("view","chat_sha256","verdict","categories","output_sha256")}
                  for name,_ in published.views(r)]
        registry.append(dict(source_row=r["source_row"],source_id=r["source_id"],family=r["family"],source_revision=spec["revision"],
                             content_sha256=published.trace(r),local_guard=evidence))
    path=ROOT/"configs"/(tag+"-parents.jsonl")
    atomic_rows(path,sorted(registry,key=lambda r:r["source_row"]))
    report=dict(repo=spec["repo"],revision=spec["revision"],train_sha256=spec["sha256"],excluded_splits=spec.get("exclude_splits",{}),
                eligible=len(eligible),before_privacy=len(pre),after_privacy=len(clean),submitted_to_local_guard=len(screened),
                after_local_guard=len(qualified),registered=len(chosen),excluded_views=dict(failures),privacy_model=cfg["native_review_privacy_model"],
                registered_sha256=digest(path),prior_families_sha256=fingerprint(sorted(prior)),guard_scope=identity,guard=guard)
    if tag=="semcor":
        report["wordnet_sha256"]=spec["wordnet_sha256"]
    if tag in {"chid", "chid_additional"}:
        report["answer_keys_sha256"]=spec["answer_keys"]["sha256"]
    atomic_json(ROOT/"reports"/("data_"+tag+"_source.json"),report)
    print(json.dumps({k:report[k] for k in ("repo","eligible","before_privacy","after_privacy","submitted_to_local_guard","after_local_guard","registered")}),flush=True)


def verify(tag):
    spec=config(SPEC)["sources"][tag]
    registry=records(ROOT/"configs"/(tag+"-parents.jsonl"))
    expected={(str(r["source_row"]),g["view"]):g for r in registry for g in r["local_guard"]}
    rows=list(published.registered_rows(tag,spec))
    inputs=[dict(id=str(r["source_row"]),family=r["family"]) for r in rows]
    folder=WORK/"published-supervision"/tag/"verification"/fingerprint([registry,digest(Path(__file__).with_name("native_guard.py"))])
    folder.mkdir(parents=True,exist_ok=True)
    atomic_rows(folder/"guard-inputs.jsonl",inputs)
    views=[(str(r["source_row"]),k,c) for r in rows for k,c in published.views(r)]
    classify_local_views(folder,views)
    actual=records(folder/"guard-labels.jsonl")
    equal=sum(all(expected[x["source_id"],x["view"]][k]==x[k] for k in ("chat_sha256","verdict","categories")) for x in actual)
    report=dict(source=tag,views=len(actual),matching_classifications=equal,registry_sha256=digest(ROOT/"configs"/(tag+"-parents.jsonl")))
    atomic_json(folder/"verification.json",report)
    print(json.dumps(report),flush=True)
    if equal!=len(expected):
        raise ValueError("Some reclassified source views disagree with the registered model output")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("sources",nargs="+",choices=tuple(published.KINDS))
    p.add_argument("--verify",action="store_true",help="Recheck exactly the frozen source IDs without resampling them")
    args=p.parse_args()
    for tag in args.sources:
        with writer_lock(WORK/(".register-"+tag+".lock")):
            (verify if args.verify else register)(tag)
