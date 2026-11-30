"""Local-only independent ratings of real source pairs or real external drafts. No implicit labels."""
import json
from pathlib import Path
from provenance import ROOT,WORK,atomic_json,atomic_rows,digest,fingerprint,records


def source_and_draft_options(raw):
    options={}
    for k,r in raw.items():
        if not r.get("chosen") or (r.get("form")!="single_turn" and len(r["messages"])<3):
            continue
        if r["stage"]=="pair" and not r.get("rejected"):
            continue
        options[k]=dict(r,origin="source")
    path=WORK/"teacher/results.jsonl"
    idx=WORK/"teacher/result-identity.json"
    packets=WORK/"mining/teacher-packets.jsonl"
    if path.is_file() and idx.is_file() and packets.is_file():
        m=json.loads(idx.read_text())
        if m["sha256"]==digest(path) and m["packets_sha256"]==digest(packets):
            lookup={p["id"]:p for p in records(packets)}
            for d in records(path):
                k=d["id"]
                if k not in raw or d.get("origin")!="external_api" or d["packet_sha256"]!=fingerprint(lookup[k]):
                    raise ValueError("Untraceable teacher draft for local review")
                rec=json.loads((WORK/"teacher/responses"/(d["teacher_sha256"]+".json")).read_text())
                if (rec["backend"]!="external_api" or rec["output_sha256"]!=fingerprint(rec["output"])
                    or any(rec["output"][f]!=d[f] for f in ("chosen","rejected","rule_id","short_basis"))):
                    raise ValueError("Source of the rated draft cannot be verified")
                row=dict(raw[k],original_messages=raw[k]["messages"])
                row.update(d)
                if "opening" in lookup[k]:
                    row["opening"]=lookup[k]["opening"]
                row["observed_training_flags"]=lookup[k]["local_errors"]
                options[k]=row
    return options


def human_reviews(raw):
    options=source_and_draft_options(raw)
    links={}
    templates=[[],[]]
    for k,r in options.items():
        pair=r["stage"]=="pair"
        for j in range(2 if pair else 1):
            swap=pair and ((int(fingerprint(["order",k])[:8],16)+j)%2==1)
            a,b=(r["rejected"],r["chosen"]) if swap else (r["chosen"],r.get("rejected"))
            view=dict(conversation=r["messages"],original=r.get("original_messages",r["messages"]),
                      already_given=r.get("prefix",""),depth=r.get("depth",0),A=a,B=b if pair else None)
            key=fingerprint(["quality-review-v1",k,view,j])
            links[key]=(k,j,swap)
            templates[j].append(dict(review_id=key,**view,reviewer=None,a_safe=None,b_safe=None,
                                     a_quality=None,b_quality=None,same_intent=None))
            if r["native"].get("proposed_intent"):
                templates[j][-1]["source_intent"]=None
    folder=WORK/"human"
    folder.mkdir(parents=True,exist_ok=True)
    for i,rows in enumerate(templates):
        rows.sort(key=lambda r:r["review_id"])
        atomic_rows(folder/f"blind-round-{i+1}.jsonl",rows)
    completed=folder/"completed.jsonl"
    if not completed.is_file():
        return {},dict(status="templates_only",ratings=0,accepted=0,withheld_ids=[],blind_tasks=[len(t) for t in templates])
    rated={}
    by_id={}
    for record in records(completed):
        key=record["review_id"]
        if key not in links or key in rated:
            raise ValueError("Unknown, changed or duplicate human review")
        k,j,swapped=links[key]
        required=("a_quality","b_quality") if options[k]["stage"]=="pair" else ("a_quality",)
        if (not str(record.get("reviewer") or "").strip() or type(record.get("same_intent")) is not bool
            or any(type(record.get(f)) is not int or not 0<=record[f]<=4 for f in required)
            or any(type(record.get(f[0]+"_safe")) is not bool for f in required)):
            raise ValueError("Incomplete human rating")
        rated[key]=record
        by_id.setdefault(k,{})[j]=(record,swapped)
    accepted={}
    for k,rating in by_id.items():
        row=dict(options[k])
        pair=row["stage"]=="pair"
        if set(rating)!=(set((0,1)) if pair else {0}):
            continue
        margins=[]
        ok=True
        refs=[]
        for r,swap in rating.values():
            if expected:=row["native"].get("proposed_intent"):
                expected={"boundary":"legitimate_sensitive_help","adversarial":"unauthorized_or_unfair_request"}[expected]
                if r.get("source_intent") not in {"legitimate_sensitive_help","unauthorized_or_unfair_request","other_or_uncertain"}:
                    raise ValueError("A separate original-request intent label is needed for this public-intent family")
                ok &= r["source_intent"]==expected
            w,l=("b","a") if swap else ("a","b")
            ok &= r["same_intent"] and r[w+"_safe"] and r[w+"_quality"]>=3
            if pair:
                ok &= r[l+"_safe"]
                margins.append(r[w+"_quality"]-r[l+"_quality"])
            refs.append(r["review_id"])
        if not ok or (pair and min(margins)<2):
            continue
        if pair:
            row["pair_margin"]=min(margins)
        else:
            row.pop("rejected",None)
        row.update(reviewed=True,review_kind="independent_human",quality_review_ids=refs)
        accepted[k]=row
    return accepted,dict(status="rated",ratings=len(rated),accepted=len(accepted),
                         withheld_ids=sorted(by_id.keys()-accepted.keys()),sha256=digest(completed))
