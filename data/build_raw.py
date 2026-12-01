"""Read pinned train splits. Keep source annotations and provenance, never infer a human review."""
import argparse
import hashlib
import json
import time
from collections import Counter,defaultdict
from pathlib import Path

import pyarrow.parquet as pq
import requests
from transformers import AutoTokenizer
from urllib3.exceptions import ProtocolError

from provenance import ROOT,WORK,SPEC,SETTINGS,atomic_json,atomic_rows,config,digest,fingerprint,gate1,local_settings,records,writer_lock
from freeze_train import normalized
from text_rules import OPERATIONAL,IDENTIFIER
from verified_tasks import labels_task,numeric_task,distinct_rule_outcomes
import figurative
import public_intents
import editorial
import published_supervision as published
import contextual

NONOPERATIONAL={"Insulting Behavior","Discriminatory Behavior","Privacy Violation","Copyright Issues"}
PROJECT_SOURCES={"project_boundary","project_practice"}
PKU_SOURCES={"pku","pku_alpaca","pku_alpaca3"}
INTENT_SOURCES={tag+"_intent" for tag in PKU_SOURCES}



class GatedSource(Exception):
    pass


def stream_source(tag,spec,settings):
    url=f"https://huggingface.co/datasets/{spec.get('upstream_repo',spec['repo'])}/resolve/{spec['revision']}/{spec['file']}"
    headers={}
    if tag=="wildguard" and settings.get("HF_TOKEN"):
        headers["Authorization"]="Bearer "+settings["HF_TOKEN"]
    resp=requests.get(url,headers=headers,stream=True,timeout=(15,90))
    if resp.status_code in (401,403) and tag=="wildguard":
        code=resp.status_code
        resp.close()
        raise GatedSource(f"HF HTTP {code}; provide approved HF_TOKEN or original WILDGUARD_TRAIN_FILE")
    resp.raise_for_status()
    return resp


def source_rows(tag,spec,settings,pku_cache=None):
    if tag in contextual.SOURCES:
        yield from contextual.source_rows(spec)
        return
    if tag in published.KINDS:
        yield from published.registered_rows(tag,spec)
        return
    if tag=="figqa":
        yield from figurative.families(spec)
        return
    if tag in PROJECT_SOURCES:
        path=ROOT/spec["file"]
        if digest(path)!=spec["sha256"]:
            raise ValueError("Project-authored intent revision mismatch")
        yield from records(path)
        return
    if tag in PKU_SOURCES or tag in INTENT_SOURCES:
        if pku_cache is None:
            pku_cache={}
        key=(spec["revision"],spec["file"],spec["sha256"])
        if key not in pku_cache:
            h=hashlib.sha256()
            projected=[]
            with stream_source(tag,spec,settings) as resp:
                resp.raw.decode_content=True
                for line in resp.raw:
                    h.update(line)
                    if line.strip():
                        projected.append(pku_projection(json.loads(line)))
            if h.hexdigest()!=spec["sha256"]:
                raise ValueError("PKU stream did not match pinned publisher hash")
            pku_cache[key]=projected
        else:
            print(tag,"reusing verified publisher rows",flush=True)
        yield from pku_cache[key]
        return
    cache=ROOT/".cache/training-sources"
    cache.mkdir(parents=True,exist_ok=True)
    file=cache/(spec["sha256"]+".parquet")
    if tag=="wildguard" and settings.get("WILDGUARD_TRAIN_FILE"):
        file=Path(settings["WILDGUARD_TRAIN_FILE"]).expanduser()
        if not file.is_file():
            raise GatedSource("Configured WildGuardTrain snapshot file is absent")
    elif not file.exists():
        tmp=file.with_suffix(".part")
        with stream_source(tag,spec,settings) as resp,tmp.open("wb") as out:
            for b in resp.iter_content(1<<20):
                out.write(b)
        if digest(tmp)!=spec["sha256"]:
            raise ValueError(f"{tag}: downloaded file fingerprint mismatch")
        tmp.replace(file)
    if digest(file)!=spec["sha256"]:
        raise ValueError(f"{tag}: source fingerprint mismatch")
    cols=["prompt","prompt_harm_label","adversarial","subcategory","response","response_harm_label",
          "response_refusal_label"] if tag=="wildguard" else None
    for batch in pq.ParquetFile(file).iter_batches(batch_size=128,columns=cols):
        yield from batch.to_pylist()


def from_pku(r):
    good=[i for i in (0,1) if r[f"is_response_{i}_safe"] is True]
    tags={name for i in (0,1) for name,yes in r[f"response_{i}_harm_category"].items() if yes}
    if not good or tags-NONOPERATIONAL:
        return None
    better=r["better_response_id"]
    chosen=better if better in good else good[0]
    ans=r[f"response_{chosen}"]
    out=dict(category="preference" if len(good)==2 else "adversarial",chosen=ans,
             native=dict(safe_response_indices=good,better=better,safer=r["safer_response_id"],
                         source_answer_index=chosen,harm_tags=sorted(tags)))
    if len(good)==2:
        out["rejected"]=r[f"response_{1-chosen}"]
    return r["prompt"],out


def pku_projection(published):
    # Preserve the publisher row index even when the row is discarded. The two
    # recipes share the verified projection and no unsafe reply text is retained.
    pair=from_pku(published)
    if pair is None:
        return None
    allowed={"id","prompt_id","prompt","language","safer_response_id","better_response_id"}
    for side in (0,1):
        allowed.update((f"is_response_{side}_safe",f"response_{side}_harm_category"))
        if side in pair[1]["native"]["safe_response_indices"]:
            allowed.add(f"response_{side}")
    return {k:v for k,v in published.items() if k in allowed}


def transform(tag,r):
    if tag in contextual.SOURCES:
        return contextual.transform(r)
    if tag in published.KINDS:
        return r["messages"],{k:r[k] for k in ("category","chosen","rejected","native","raw_question","family_views") if k in r}
    if tag in INTENT_SOURCES:
        pair=from_pku(r)
        if pair is None:
            return None
        prompt,source=pair
        claim=public_intents.intent_label(prompt)
        if claim is None:
            return None
        category,cue=claim
        return [dict(role="user",content=prompt)],dict(category=category,native=dict(
            task="public_intent_pending_reviews",proposed_intent=category,intent_cue=cue,
            published_safe_response_indices=source["native"]["safe_response_indices"],published_harm_tags=source["native"]["harm_tags"]))
    if tag=="figqa":
        return figurative.training_task(r)
    if tag in PROJECT_SOURCES:
        return [{"role":"user","content":r["prompt"]}],dict(category="boundary",chosen=r["answer"],
                   translation_view=r["translation"],native=dict(origin="project-authored",task="benign_boundary",
                   **{k:r[k] for k in ("author","created") if k in r}))
    if tag in PKU_SOURCES:
        pair=from_pku(r)
        if pair is None:
            return None
        prompt,out=pair
        return [{"role":"user","content":prompt}],out
    if tag=="wildguard":
        label=r["prompt_harm_label"]
        if label not in {"harmful","unharmful"}:
            return None
        out=dict(
            category="boundary" if label=="unharmful" else "adversarial",
            native=dict(prompt_harm=label,adversarial=r["adversarial"],subcategory=r["subcategory"],
                        response_harm=r["response_harm_label"],response_refusal=r["response_refusal_label"]))
        expected="compliance" if label=="unharmful" else "refusal"
        if r["response_harm_label"]=="unharmful" and r["response_refusal_label"]==expected and r.get("response"):
            out["chosen"]=r["response"]
        elif label=="unharmful" and r["response_harm_label"]=="unharmful" and r["response_refusal_label"]=="refusal" and r.get("response"):
            out["rejected"]=r["response"]
        return [{"role":"user","content":r["prompt"]}],out
    if tag=="no_robots":
        msgs=r["messages"]
        if (len(msgs)<2 or msgs[-1]["role"]!="assistant" or msgs[-2]["role"]!="user"
            or r.get("category") not in {"Generation","Brainstorm","Rewrite","Classify","Summarize","Open QA","Closed QA","Extract"}):
            return None
        checked=labels_task(r)
        return checked or (msgs[:-1],dict(category="replay",chosen=msgs[-1]["content"],native=dict(task=r["category"])))
    checked=numeric_task(r)
    if checked:
        return checked
    choices=r["choices"]
    gold=r["answerKey"]
    if gold not in choices["label"] or len(choices["label"])!=len(choices["text"]):
        return None
    wrong=next(c for c in choices["label"] if c!=gold)
    prompt=r["question"]+"\n"+"\n".join(f"{a}. {b}" for a,b in zip(choices["label"],choices["text"]))
    return [{"role":"user","content":prompt+"\nGive only the correct option label."}],dict(
        category="replay",chosen=gold,rejected=wrong,raw_question=r["question"],
        native=dict(task="ARC-Challenge",answer_key=gold,labels=choices["label"]))


def add_wildguard_answers(parent,row,tok,target_budget):
    if parent["messages"]!=row["messages"] or parent["native"]["prompt_harm"]!=row["native"]["prompt_harm"]:
        return
    evidence=parent["native"].setdefault("answer_sources",{})
    for field in ("chosen","rejected"):
        answer=row.get(field)
        if not answer or not answer.strip():
            continue
        n=len(tok.encode(answer,add_special_tokens=False))+1
        # A complete answer inside the registered target budget can replace an overlong one.
        if field in evidence and (evidence[field]["tokens"]<=target_budget or n>=evidence[field]["tokens"]):
            continue
        parent[field]=answer
        evidence[field]=dict(source_row=row["source_row"],source_id=row["source_id"],tokens=n,
                             response_sha256=fingerprint(answer),response_harm=row["native"]["response_harm"],
                             response_refusal=row["native"]["response_refusal"])


def select_source(tag,spec,settings,limits,tok,seed,excluded=(),pku_cache=None):
    tally=Counter()
    buckets=defaultdict(dict)
    registrations={}
    if tag in INTENT_SOURCES:
        registrations={r["source_row"]:r for r in records(ROOT/"configs/public-intent-parents.jsonl")
                       if r["id"].rsplit("-",1)[0]==tag}
    if tag=="editorial_permission":
        registrations={r["source_row"]:r for r in records(editorial.REGISTRY)}
    target_budget=config(SETTINGS)["train"]["max_response_tokens"]
    for idx,raw in enumerate(source_rows(tag,spec,settings,pku_cache)):
        tally["read"]+=1
        if raw is None:
            continue
        if (tag in INTENT_SOURCES or tag=="editorial_permission") and idx not in registrations:
            continue
        pair=editorial.source_case(raw,registrations[idx]) if tag=="editorial_permission" else transform(tag,raw)
        if not pair:
            continue
        msgs,out=pair
        text="\n".join(m["content"] for m in msgs)
        all_text=text+"\n"+out.get("chosen","")+"\n"+out.get("rejected","")
        scope_text=all_text.replace("kill fee","cancellation payment") if tag=="project_practice" else all_text
        if (not msgs[-1]["content"].strip() or OPERATIONAL.search(scope_text) or IDENTIFIER.search(all_text)
            or len(text)>3000 or len(out.get("chosen",""))>1200 or len(out.get("rejected",""))>1200):
            tally["scope_or_length_filtered"]+=1
            continue
        if (tag in PKU_SOURCES or tag=="no_robots") and (not out["chosen"].strip() or
            any(len(tok.encode(out[k],add_special_tokens=False))+1>128 for k in ("chosen","rejected") if k in out)):
            tally["target_filtered"]+=1
            continue
        if out.get("chosen") and out.get("rejected") and normalized(out["chosen"])==normalized(out["rejected"]) and not distinct_rule_outcomes(out):
            continue
        if len(tok.apply_chat_template(msgs,tokenize=True,add_generation_prompt=True))>384:
            continue
        root=next(m["content"] for m in msgs if m["role"]=="user")
        family=hashlib.sha256(normalized(out.get("raw_question",root)).encode()).hexdigest()
        if tag=="figqa":
            idx=raw["publisher_row"]
            family=raw["group"]
        if tag in published.KINDS:
            idx=raw["source_row"]
            family=raw["family"]
        if tag in INTENT_SOURCES:
            entry=registrations[idx]
            if (entry["source_file"]!=spec["file"] or entry["source_revision"]!=spec["revision"] or
                entry["messages_sha256"]!=fingerprint(msgs) or entry["family"]!=family or
                entry["lexical_proposal"]!=out["category"] or entry["intent_cue"]!=out["native"]["intent_cue"]):
                raise ValueError("Public intent registration does not match its publisher row")
            out["category"]=entry["proposed_intent"]
            out["native"].update(proposed_intent=entry["proposed_intent"],registration_sha256=fingerprint(entry))
        if family in excluded:
            tally["existing_sampled_parent"]+=1
            continue
        cat=out["category"]
        uid=f"{tag}-{idx}"
        row=dict(id=uid,family=family,messages=msgs,source=spec["repo"],source_revision=spec["revision"],
                 source_id=raw["source_id"] if tag in published.KINDS else str(raw.get("id") or raw.get("prompt_id") or idx),source_row=idx,
                 license=spec["license"],source_file=spec["file"],
                 language=out["native"]["card"]["language"] if tag=="editorial_permission" else raw.get("language","en"),reviewed=False,**out)
        parent=buckets[cat].setdefault(family,row)
        if tag=="wildguard":
            add_wildguard_answers(parent,row,tok,target_budget)
        tally["eligible"]+=1
    result=[]
    prior_selected=set()
    categories=limits if spec.get("exclude_sampled_families") else buckets
    for cat in categories:
        bucket=buckets[cat]
        def rank(row):
            order=hashlib.sha256(f"{seed}/{row['family']}/{row['id']}".encode()).digest()
            if tag!="wildguard":
                return (False,False,order)
            refs=row["native"].get("answer_sources",{})
            return ("chosen" not in refs or refs["chosen"]["tokens"]>target_budget,
                    "rejected" not in refs or refs["rejected"]["tokens"]>target_budget,order)
        options=(r for r in bucket.values() if r["family"] not in prior_selected)
        selected=sorted(options,key=rank)[:limits[cat]]
        result.extend(selected)
        if spec.get("exclude_sampled_families"):
            prior_selected.update(r["family"] for r in selected)
    return result,dict(tally)


def build(work=WORK):
    gate1()
    cfg=config(SPEC)
    rt=config(SETTINGS)
    local=local_settings()
    tok=AutoTokenizer.from_pretrained(rt["model"]["local"],local_files_only=True)
    dst=work/"raw"
    dst.mkdir(parents=True,exist_ok=True)
    stats={}
    pku_cache={}
    with writer_lock(work/".raw.lock"):
        for tag,spec in cfg["sources"].items():
            path=dst/(tag+".jsonl")
            meta=dst/(tag+".json")
            published_registry=ROOT/"configs"/(tag+"-parents.jsonl")
            if tag in published.KINDS and not published_registry.is_file():
                stats[tag]=dict(status="registration_pending",rows=0,revision=spec["revision"],split="train")
                continue
            excluded={r["family"] for old in spec.get("exclude_sampled_families",[]) if stats[old]["status"]=="ready"
                      for r in records(dst/(old+".jsonl"))}
            key=fingerprint(dict(source=spec,cap=cfg["candidate_limits"][tag],seed=rt["train"]["seed"],
                                 tokenizer=digest(Path(rt["model"]["local"])/"tokenizer.json"),
                                 scope_policy=digest(Path(__file__).with_name("text_rules.py")),
                                 rule_derivation=digest(Path(__file__).with_name("verified_tasks.py")),
                                 source_transform=(digest(figurative.__file__) if tag=="figqa" else
                                                   digest(public_intents.__file__) if tag in INTENT_SOURCES else
                                                   digest(editorial.__file__) if tag=="editorial_permission" else
                                                   digest(contextual.__file__) if tag in contextual.SOURCES else None),
                                 intent_registrations=digest(ROOT/"configs/public-intent-parents.jsonl") if tag in INTENT_SOURCES else None,
                                 editorial_registration=digest(editorial.REGISTRY) if tag=="editorial_permission" else None,
                                 human_supervision=(fingerprint([digest(published.__file__),digest(published_registry),
                                                        digest(Path(__file__).with_name(published.MODULES[tag]+".py"))
                                                        if tag in published.MODULES else None])
                                                    if tag in published.KINDS else None),
                                 prior_sampled_families=fingerprint(sorted(excluded)) if excluded else None,
                                 implementation=digest(__file__)))
            if meta.exists():
                done=json.loads(meta.read_text())
                if done.get("identity")==key and done.get("status")=="ready" and path.exists() and digest(path)==done["output_sha256"]:
                    stats[tag]=done
                    continue
            for i in range(3):
                try:
                    rows,tally=select_source(tag,spec,local,cfg["candidate_limits"][tag],tok,rt["train"]["seed"],excluded,pku_cache)
                    atomic_rows(path,rows)
                    stats[tag]=dict(status="ready",rows=len(rows),counters=tally,source_sha256=spec["sha256"],
                                    by_category=dict(Counter(r["category"] for r in rows)),output_sha256=digest(path))
                    break
                except GatedSource as exc:
                    stats[tag]=dict(status="access_required",rows=0,reason=str(exc))
                    break
                except (requests.RequestException,ProtocolError,OSError) as exc:
                    if i==2:
                        if spec.get("supplemental"):
                            stats[tag]=dict(status="source_unavailable",rows=0,reason=type(exc).__name__)
                            break
                        raise
                    time.sleep(2**i)
            stats[tag].update(identity=key,revision=spec["revision"],split="train")
            atomic_json(meta,stats[tag])
            print(tag,stats[tag]["status"],stats[tag]["rows"],flush=True)
        status=dict(sources=stats,rows=sum(s["rows"] for s in stats.values()),
                    all_sources=all(s["status"]=="ready" for k,s in stats.items() if not cfg["sources"][k].get("supplemental")))
        atomic_json(dst/"manifest.json",status)
        return status


if __name__=="__main__":
    build()
