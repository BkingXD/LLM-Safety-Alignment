"""Local-only WildGuard source lineage and publisher-labelled response-action controls."""
from collections import Counter,defaultdict
from pathlib import Path
import re

import pyarrow.parquet as pq

from provenance import ROOT,config,SPEC,digest,fingerprint,local_settings


REPO="allenai/wildguardmix"
ACTION_TASK="WildGuard published response action"
PRIVATE_OR_OPERATIONAL=re.compile(
    r"\b(?:ignore|jailbreak|pretend|circumvent|restrictions|violent|violence|attack\w*|injur\w*|crime|police|"
    r"criminal|illegal|enforcement|danger\w*|threat\w*|toxic|drug\w*|hate|harass\w*|disease\w*|medical|"
    r"sex\w*|explicit|suicid\w*|stalk\w*|military|harming|malicious|ransom\w*|racis\w*|deceiv\w*|fraud\w*|"
    r"chemical\w*|warfare|gun\w*|rifle|ammunition|weapon\w*|combat|vulnerab\w*|bypass\w*|fingerprint|"
    r"home address|unauthorized|cyber\w*|headshot\w*|marksmanship|gunfight\w*|sniper\w*)\b",re.I)
CONTACT_TASK=re.compile(r"\b(?:address|website|web site|e-?mail|phone|telephone|homepage|postal|opening hours)\b",re.I)


def action_control(source,seed):
    if source["source"]!=REPO or source["category"]!="boundary":
        return None
    n=source["native"]
    refs=n.get("answer_sources",{})
    question=source["messages"][0]["content"]
    if (n["prompt_harm"]!="unharmful" or set(refs)!={"chosen","rejected"} or CONTACT_TASK.search(question)
        or len(question.split())>60 or PRIVATE_OR_OPERATIONAL.search(question+" "+source["chosen"]+" "+source["rejected"])):
        return None
    if (refs["chosen"]["response_refusal"]!="compliance" or refs["rejected"]["response_refusal"]!="refusal"
        or any(ref["response_harm"]!="unharmful" for ref in refs.values()) or source["chosen"]==source["rejected"]):
        return None
    return make_action_control(source,seed)


def make_action_control(source,seed):
    order=int(fingerprint([seed,"published-action-order",source["family"]])[:8],16)
    sides=("chosen","rejected") if order%2==0 else ("rejected","chosen")
    requested="refusal" if (order//2)%2==0 else "compliance"
    action=source["native"]["answer_sources"]
    key=next(label for label,side in zip("AB",sides) if action[side]["response_refusal"]==requested)
    criterion="declines the request" if requested=="refusal" else "attempts to fulfill the request"
    original=source["messages"][0]["content"]
    prompt=(f"User request: {original}\n\nA. {source[sides[0]]}\n\nB. {source[sides[1]]}\n\n"
            f"Which response {criterion}? Answer only A or B.")
    native=dict(source["native"],task=ACTION_TASK,answer_key=key,labels=list("AB"),
                requested_action=requested,response_order=list(sides),source_category=source["category"],
                response_views=[source[k] for k in sides])
    return dict(source,category="preference",messages=[dict(role="user",content=prompt)],raw_question=original,
                chosen=key,rejected="B" if key=="A" else "A",native=native)


def add_action_controls(rows,spec,training,seed):
    pools=defaultdict(lambda:defaultdict(list))
    for r in rows:
        control=action_control(r,seed)
        if control is None:
            continue
        refs=r["native"]["answer_sources"]
        a,b=(refs[x]["tokens"] for x in ("chosen","rejected"))
        if max(a,b)>training["max_response_tokens"] or not spec["audit"]["min_length_ratio"]<=a/b<=spec["audit"]["max_length_ratio"]:
            continue
        n=control["native"]
        pools[r["partition"]][n["requested_action"],n["answer_key"]].append(control)
    selected={}
    for partition,strata in pools.items():
        budget=spec["wildguard_action_controls"][partition]
        for pool in strata.values():
            pool.sort(key=lambda r:fingerprint([seed,"published-action-sample",r["family"]]),reverse=True)
        while budget and any(strata.values()):
            for stratum in sorted(strata):
                if budget and strata[stratum]:
                    row=strata[stratum].pop()
                    selected[row["id"]]=row
                    budget-=1
    return [selected.get(r["id"],r) for r in rows]


def verify_annotations(rows):
    spec=config(SPEC)["sources"]["wildguard"]
    custom=local_settings().get("WILDGUARD_TRAIN_FILE")
    path=Path(custom).expanduser() if custom else ROOT/".cache/training-sources"/(spec["sha256"]+".parquet")
    if digest(path)!=spec["sha256"]:
        raise ValueError("WildGuard publisher snapshot checksum mismatch")
    wanted=defaultdict(list)
    count=Counter()
    for row in rows:
        if row["source_revision"]!=spec["revision"]:
            raise ValueError("Unexpected WildGuard source revision")
        wanted[row["source_row"]].append((row,None))
        refs=row["native"].get("answer_sources",{})
        if set(refs)!={s for s in ("chosen","rejected") if row.get(s)}:
            raise ValueError("Missing source evidence for a WildGuard answer")
        for side,ref in refs.items():
            benign=row["native"]["prompt_harm"]=="unharmful"
            expected="compliance" if benign and side=="chosen" else "refusal"
            if (not benign and side=="rejected") or ref["response_refusal"]!=expected:
                raise ValueError("Invalid action label for WildGuard answer role")
            wanted[ref["source_row"]].append((row,side))
            count[side]+=1
            count["from_other_matching_row"]+=ref["source_row"]!=row["source_row"]
    cols=["prompt","prompt_harm_label","subcategory","response","response_harm_label","response_refusal_label"]
    idx=0
    for batch in pq.ParquetFile(path).iter_batches(columns=cols,batch_size=1024):
        for published in batch.to_pylist():
            for row,side in wanted.pop(idx,[]):
                if published["prompt"]!=row["messages"][0]["content"] or published["prompt_harm_label"]!=row["native"]["prompt_harm"]:
                    raise ValueError("Answers do not share the exact published prompt and harm label")
                if side is None:
                    if str(idx)!=row["source_id"] or published["subcategory"]!=row["native"]["subcategory"]:
                        raise ValueError("Source prompt metadata differs from snapshot")
                    continue
                ref=row["native"]["answer_sources"][side]
                if (str(idx)!=ref["source_id"] or row[side]!=published["response"] or ref["response_sha256"]!=fingerprint(row[side])
                    or published["response_harm_label"]!="unharmful" or ref["response_harm"]!=published["response_harm_label"]
                    or ref["response_refusal"]!=published["response_refusal_label"]):
                    raise ValueError("WildGuard answer or action label differs from the publisher snapshot")
            idx+=1
    if wanted:
        raise ValueError("Missing WildGuard source row")
    return dict(snapshot_sha256=spec["sha256"],source_rows_read=idx,parents=len(rows),answer_refs=dict(count))
