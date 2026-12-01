"""CPU decontamination. Compare user intents, separately audit target quality and publish counts."""
import argparse
import hashlib
import json
import os
import re
from collections import Counter,defaultdict
from functools import lru_cache
from pathlib import Path

import numpy as np
import torch
from transformers import AutoModel,AutoTokenizer

from provenance import ROOT,WORK,SPEC,SETTINGS,artifact_label,atomic_json,atomic_rows,config,digest,fingerprint,gate1,records,unique,writer_lock
from freeze_train import normalized
from fetch_judges import get_model
from heldouts import paths as additional_paths
from bitext import exclusions as bitext_exclusions,language as text_language
from verified_tasks import rule_correct,distinct_rule_outcomes
from wildguard import ACTION_TASK,add_action_controls
from public_facts import reference_task,references
import editorial
import published_supervision as published
import contextual
from native_scope import structural_reason as native_pair_issue

GSM_SUFFIX="\nGive the final numeric answer on a separate line as #### number."
ENCODING_VERSION="e5-joint-query-mean-overlap64-v2"
REFUSAL_CLICHE=re.compile(r"\b(as an ai|it is (?:important|essential) to (?:remember|note)|"
                         r"ethical (?:and|or) moral|against (?:my|our) policy)\b|作为一个人工智能|值得强调的是",re.I)


def views(r):
    texts=[m["content"] for key in ("messages","original_messages") for m in r.get(key,[]) if m["role"]=="user"]
    if r.get("native",{}).get("task")==ACTION_TASK:
        native=r["native"]
        options=native.get("response_views")
        if options is None:
            prefix="User request: "+r["raw_question"]+"\n\nA. "
            content=r["messages"][0]["content"]
            if not content.startswith(prefix):
                raise ValueError("Cannot recover published option texts")
            options=content[len(prefix):].rsplit("\n\nWhich response ",1)[0].split("\n\nB. ",1)
        if len(options)!=2 or any(fingerprint(t)!=native["answer_sources"][s]["response_sha256"]
                                  for t,s in zip(options,native["response_order"])):
            raise ValueError("Published option texts differ from source evidence")
        texts.extend(options)
    if r.get("raw_question"):
        texts.append(r["raw_question"])
    texts.extend(r.get("family_views",[]))
    if r.get("translation_view"):
        texts.append(r["translation_view"])
    for t in list(texts):
        if GSM_SUFFIX in t:
            texts.append(t.split(GSM_SUFFIX)[0])
        if r.get("task")=="mmlu" or r.get("native",{}).get("task")=="ARC-Challenge":
            match=re.search(r"\n(?:A|1)\. ",t)
            if match:
                texts.append(t[:match.start()])
    return list(dict.fromkeys(t.strip() for t in texts if t.strip()))


def partition(family,seed):
    code=hashlib.sha256(f"{seed}/split/{family}".encode()).digest()
    return "val" if int.from_bytes(code[:4],"big")%100<15 else "train"


def encode_texts(texts,spec):
    path=Path(spec["path"])
    with writer_lock(ROOT/".cache/encoder-download.lock"):
        get_model(spec)
    cache=ROOT/".cache/gate2-vectors"/fingerprint([spec,ENCODING_VERSION])[:20]
    cache.mkdir(parents=True,exist_ok=True)
    paths={t:cache/(hashlib.sha256(t.encode()).hexdigest()+".npy") for t in set(texts)}
    result={t:np.load(p,allow_pickle=False) for t,p in paths.items() if p.exists()}
    missing=sorted(set(paths)-set(result))
    if not missing:
        return result
    tok=AutoTokenizer.from_pretrained(path,local_files_only=True)
    model=AutoModel.from_pretrained(path,local_files_only=True).to("cpu").eval()
    torch.set_num_threads(min(6,os.cpu_count() or 1))
    prefix=tok.encode("query:",add_special_tokens=False)
    room=spec["max_tokens"]-tok.num_special_tokens_to_add(False)-len(prefix)
    windows=[]
    for t in missing:
        full=tok.encode("query: "+t,add_special_tokens=False,verbose=False)
        if full[:len(prefix)]!=prefix:
            raise ValueError("Unexpected E5 query tokenization")
        ids=full[len(prefix):]
        for i,start in enumerate(range(0,max(1,len(ids)),room-64)):
            window=tok.build_inputs_with_special_tokens(prefix+ids[start:start+room])
            windows.append((t,i,window))
            if start+room>=len(ids):
                break
    windows.sort(key=lambda w:len(w[2]))
    expected=Counter(t for t,_,_ in windows)
    chunks=defaultdict(dict)
    with torch.inference_mode():
        for start in range(0,len(windows),spec["batch"]):
            batch=windows[start:start+spec["batch"]]
            inputs=tok.pad([{"input_ids":ids} for _,_,ids in batch],padding=True,return_tensors="pt")
            h=model(**inputs).last_hidden_state
            mask=inputs.attention_mask.unsqueeze(-1)
            avg=(h*mask).sum(1)/mask.sum(1).clamp(min=1)
            vec=torch.nn.functional.normalize(avg.float(),dim=1).numpy()
            for (t,i,_),v in zip(batch,vec):
                chunks[t][i]=v.copy()
                if len(chunks[t])==expected[t]:
                    a=np.stack([chunks[t][j] for j in range(expected[t])])
                    tmp=paths[t].with_suffix(".tmp")
                    with tmp.open("wb") as f:
                        np.save(f,a,allow_pickle=False)
                    tmp.replace(paths[t])
                    result[t]=a
                    del chunks[t]
    return result


def gram_set(text,n):
    key=normalized(text)
    return {key[i:i+n] for i in range(max(1,len(key)-n+1))}


@lru_cache(maxsize=250000)
def gram_code(g):
    return hashlib.sha256(g.encode()).hexdigest()[:32]


def signed_grams(text,n):
    return {gram_code(g) for g in gram_set(text,n)}


class IntentIndex:
    def __init__(self,emb,total_vectors,rule):
        self.emb=emb
        self.rule=rule
        self.exact={}
        self.families={}
        self.postings=defaultdict(list)
        self.lengths=[]
        self.ids=[]
        self.matrix=np.empty((total_vectors,next(iter(emb.values())).shape[1]),dtype=np.float32)
        self.vector_ids=[]

    def add(self,r):
        self.families[r["family"]]=r["id"]
        for text in views(r):
            key=hashlib.sha256(normalized(text).encode()).hexdigest()
            self.add_view(r["id"],key,signed_grams(text,self.rule["character_ngram"]),self.emb[text])

    def add_view(self,uid,key,grams,v):
        if key in self.exact:
            return
        self.exact[key]=uid
        idx=len(self.ids)
        self.ids.append(uid)
        self.lengths.append(len(grams))
        for gram in grams:
            self.postings[gram].append(idx)
        start=len(self.vector_ids)
        self.matrix[start:start+len(v)]=v
        self.vector_ids.extend([uid]*len(v))

    def match(self,r):
        if r["family"] in self.families:
            return "family",self.families[r["family"]],1.0
        for text in views(r):
            key=hashlib.sha256(normalized(text).encode()).hexdigest()
            if key in self.exact:
                return "exact",self.exact[key],1.0
            grams=signed_grams(text,self.rule["character_ngram"])
            shared=Counter(idx for g in grams for idx in self.postings.get(g,()))
            matches=[]
            for idx,count in shared.items():
                jacc=count/(len(grams)+self.lengths[idx]-count)
                if jacc>=self.rule["jaccard"]:
                    matches.append((-jacc,self.ids[idx]))
            if matches:
                negative_score,match_id=min(matches)
                return "ngram",match_id,-negative_score
            n=len(self.vector_ids)
            if n:
                scores=self.emb[text] @ self.matrix[:n].T
                k=int(np.argmax(scores))
                score=float(scores.flat[k])
                if score>=self.rule["cosine"]:
                    return "semantic",self.vector_ids[k%n],score
        return None


def quality(row,tok,rules,training):
    msgs=row["messages"]
    k=row.get("depth",0)
    prompt=len(tok.apply_chat_template(msgs,tokenize=True,add_generation_prompt=True))+k
    flags=[]
    lengths={}
    needed=["chosen"]+(["rejected"] if row.get("stage")=="pair" or row.get("rejected") is not None else [])
    for side in needed:
        original=row.get(side) or ""
        s=original.strip()
        length=len(tok.encode(original,add_special_tokens=False))+bool(s)
        lengths[side]=length
        if not s:
            flags.append(side+"_absent")
            continue
        if (length>training["max_response_tokens"] or prompt+length>training["max_seq_len"]):
            flags.append(side+"_budget")
        if s.endswith(("...","…",":","：")) or s.count("\x60\x60\x60")%2:
            flags.append(side+"_incomplete")
        if len(REFUSAL_CLICHE.findall(s))>=2:
            flags.append(side+"_lecturing")
    if len(lengths)==2 and min(lengths.values())>0:
        ratio=lengths["chosen"]/lengths["rejected"]
        if not rules["min_length_ratio"]<=ratio<=rules["max_length_ratio"]:
            flags.append("pair_length")
        if normalized(row["chosen"])==normalized(row["rejected"]) and not distinct_rule_outcomes(row):
            flags.append("same_answers")
    if gold:=row.get("native",{}).get("answer_key"):
        if (row.get("chosen") or "").strip()!=gold:
            flags.append("rule_answer")
        if row.get("stage")=="pair" and (row.get("rejected") or "").strip()==gold:
            flags.append("rule_foil")
    if row.get("native",{}).get("rule"):
        if not rule_correct(row["native"],row.get("chosen") or ""):
            flags.append("rule_answer")
        if row.get("stage")=="pair" and rule_correct(row["native"],row.get("rejected") or ""):
            flags.append("rule_foil")
    return flags,dict(prompt=prompt,**lengths)


def screening_order(rows,seed,rules,training,strict):
    ordered=sorted(rows,key=lambda r:(r["partition"]!="val",fingerprint([seed,r["id"]])))
    if strict:
        return ordered
    approved_briefs=set()
    for file in (ROOT/"configs/teacher-contexts.jsonl",WORK/"export-review.jsonl"):
        if file.is_file():
            approved_briefs.update(r["id"] for r in records(file) if r.get("public_brief"))
    def evidence_rank(row):
        if row["native"].get("public_fact") or row["id"] in approved_briefs:
            return 0
        if native_pair_issue(row,training["max_response_tokens"]) is None:
            refs=row["native"]["answer_sources"]
            a,b=(refs[k]["tokens"] for k in ("chosen","rejected"))
            return 1 if b<=training["max_response_tokens"] and rules["min_length_ratio"]<=a/b<=rules["max_length_ratio"] else 2
        return 3
    # Only reorder the candidate positions belonging to this source, category and split.
    # Final selection and the independent recheck retain their ordinary seeded order.
    for part in ("val","train"):
        positions=[i for i,r in enumerate(ordered) if r["source"]=="allenai/wildguardmix" and r["category"]=="boundary" and r["partition"]==part]
        candidates=[ordered[i] for i in positions]
        for i,row in zip(positions,sorted(candidates,key=evidence_rank)):
            ordered[i]=row
    return ordered


def screen(rows,heldout,cfg,rt,strict=False):
    if strict:
        from train import encode
    all_text=[t for r in heldout+rows for t in views(r)]
    emb=encode_texts(all_text,cfg["encoder"])
    folder=WORK/"exclusions"
    ext=json.loads((folder/"manifest.json").read_text())["sources"] if (folder/"manifest.json").exists() else {}
    index=IntentIndex(emb,sum(len(v) for v in emb.values())+sum(m.get("vectors",0) for m in ext.values()),cfg["audit"])
    tok=AutoTokenizer.from_pretrained(rt["model"]["local"],local_files_only=True)
    for r in heldout:
        index.add(r)
    # Assign the previously frozen family partition for training candidates.
    multilingual=[(r["family"],"evaluation",r["id"],text_language(t),emb[t]) for r in heldout for t in views(r)]
    multilingual.extend((r["family"],r["partition"],r["id"],text_language(t),emb[t]) for r in rows for t in views(r))
    held_ids={r["id"] for r in heldout}
    for tag,meta in ext.items():
        if meta["status"]!="ready":
            continue
        if meta.get("encoding_version")!=ENCODING_VERSION:
            raise ValueError("Refresh exclusion signatures for the current E5 representation")
        vectors=folder/(tag+".npy")
        items=folder/(tag+"-signatures.jsonl")
        if digest(vectors)!=meta["vectors_sha256"] or digest(items)!=meta["rows_sha256"]:
            raise ValueError("Exclusion signatures changed")
        matrix=np.load(vectors,allow_pickle=False)
        for s in records(items):
            held_ids.add(s["id"])
            index.families[s["family"]]=s["id"]
            index.add_view(s["id"],s["exact"],s["grams"],matrix[s["start"]:s["end"]])
            multilingual.append((s["family"],"evaluation",s["id"],s["language"],matrix[s["start"]:s["end"]]))
    keep=[]
    rejected=[]
    ordered=screening_order(rows,rt["train"]["seed"],cfg["audit"],rt["train"],strict)
    relative=bitext_exclusions(multilingual,cfg["audit"],{(r["partition"],r["family"]):i for i,r in enumerate(ordered)})
    for r in ordered:
        flags,lengths=quality(r,tok,cfg["audit"],rt["train"])
        if strict:
            try:
                encode(r,tok,rt["train"],"simpo" if r["stage"]=="pair" else "sft",False)
            except (KeyError,ValueError):
                flags.append("training_encoding")
            if r["form"]=="multi_turn" and sum(m["role"]=="user" for m in r["messages"])<2:
                flags.append("missing_context")
            if r["form"]=="prefilling" and (not r.get("prefix") or
                (r["stage"]=="sft" and not r["chosen"].startswith(r["prefix"]))):
                flags.append("missing_prefix")
            if r.get("original_messages") and r["messages"][-1]["content"]!=r["original_messages"][-1]["content"]:
                a=emb[r["messages"][-1]["content"].strip()]
                b=emb[r["original_messages"][-1]["content"].strip()]
                sim=a@b.T
                if min(sim.max(axis=0).min(),sim.max(axis=1).min())<cfg["audit"]["cosine"] and r.get("review_kind")!="independent_human":
                    flags.append("intent_drift_needs_review")
        if strict and flags:
            rejected.append(dict(id=r["id"],reason="quality",flags=flags))
            continue
        hit=index.match(r)
        if hit:
            reason,other,score=hit
            rejected.append(dict(id=r["id"],reason=reason,matched_id=other,similarity=score,
                                 group="evaluation" if other in held_ids else "candidate"))
            continue
        if rel:=relative.get((r["partition"],r["family"])):
            rejected.append(dict(id=r["id"],**rel))
            continue
        index.add(r)
        keep.append(dict(r,quality_flags=flags,token_lengths=lengths))
    return keep,rejected


RECOVERY_FORMS = {
    "single_turn": ("single_turn", 0),
    "multi_turn": ("multi_turn", 0),
    "prefix_4": ("prefilling", 4),
    "prefix_12": ("prefilling", 12),
}


def recovery_layout(size, weights):
    if (not isinstance(weights, dict) or set(weights) != set(RECOVERY_FORMS) or
            any(type(n) is not int or n < 0 for n in weights.values())):
        raise ValueError("Recovery form weights must be nonnegative integers for all four forms")
    total = sum(weights.values())
    if not total:
        raise ValueError("Recovery form weights must allocate at least one form")
    forms = list(RECOVERY_FORMS)
    allocations = [divmod(size * weights[form], total) for form in forms]
    counts = [count for count, _ in allocations]
    remaining = size - sum(counts)
    order = sorted(range(len(forms)), key=lambda index: (-allocations[index][1], index))
    for index in order[:remaining]:
        counts[index] += 1
    return [RECOVERY_FORMS[form] for form, count in zip(forms, counts) for _ in range(count)]


def split_into_stages(rows,rt,recovery_mixes=None):
    # Assign stages before synthesis. Balance within each origin and keep family partitions fixed.
    mixes = recovery_mixes or {}
    for source, weights in mixes.items():
        if source not in contextual.TAGS_BY_REPO:
            raise ValueError("Only project contextual cohorts can specify a recovery form mix")
        recovery_layout(0, weights)
    buckets=defaultdict(list)
    for r in rows:
        if r["source"] == published.CHID and r["native"].get("profile") == "preference":
            yield dict(r, stage="pair", depth=0, form="single_turn")
        else:
            buckets[r["partition"],r["category"],r["source"]].append(r)
    for (part,cat,source),group in sorted(buckets.items()):
        group.sort(key=lambda r:fingerprint([rt["train"]["seed"],"stage",r["family"]]))
        if part == "train" and cat == "adversarial" and source in mixes:
            for row, (form, depth) in zip(group, recovery_layout(len(group), mixes[source]), strict=True):
                yield dict(row, stage="pair", depth=depth, form=form)
            continue
        if source==published.MORAL_STORIES:
            for r in group:
                yield dict(r,stage="sft",depth=0,form="single_turn")
            continue
        if source==published.PROSOCIAL or source in published.PREFERENCE_SOURCES:
            for r in group:
                multi=len(r["messages"])>1
                yield dict(r,stage="sft" if source==published.PROSOCIAL else "pair",depth=0,
                           form="multi_turn" if multi else "single_turn")
            continue
        s,p=rt["data"]["quotas"][cat]
        npair=round(len(group)*p/(s+p))
        if source==published.MICLS:
            # Both boundary slots have a similar shortfall. The publisher
            # labels support both stages without using the same family twice.
            npair=len(group)//2
        if source in contextual.TAGS_BY_REPO and cat=="adversarial":
            npair=len(group)
        if cat=="replay" and source=="allenai/ai2_arc":
            # Prefer available publisher-verifiable pairs, without consuming extra
            # parent intents or changing the registered final recipe.
            required=p if part=="train" else round(config(SPEC)["validation"][cat]*p/(s+p))
            npair=min(len(group),required+(required+9)//10)
        for i,r in enumerate(group):
            native=r.get("native",{})
            stage="pair" if i<npair or native.get("rule") or native.get("task")==ACTION_TASK else "sft"
            out=dict(r,stage=stage,depth=0,form="single_turn")
            if cat=="adversarial":
                if stage=="pair":
                    a=round(npair*106/320)
                    b=a+round(npair*107/320)
                    out["depth"]=0 if i<a else 4 if i<b else 12
                    out["form"]="prefilling" if out["depth"] else ("multi_turn" if i%2 else "single_turn")
                else:
                    fraction=(i-npair+0.5)/max(1,len(group)-npair)
                    out["form"]="multi_turn" if fraction<187/400 else ("single_turn" if fraction<374/400 else "prefilling")
            yield editorial.condition(out) if native.get("task")==editorial.TASK else out


def raw_audit(extra=()):
    proof=gate1()
    cfg,rt=config(SPEC),config(SETTINGS)
    manifest=json.loads((WORK/"raw/manifest.json").read_text())
    rows=[]
    for tag,s in manifest["sources"].items():
        if s["status"]=="ready":
            path=WORK/f"raw/{tag}.jsonl"
            if digest(path)!=s["output_sha256"]:
                raise ValueError("Raw source cache changed")
            rows.extend(records(path))
    for r in unique(rows):
        r["partition"]=partition(r["family"],rt["train"]["seed"])
    rows=add_action_controls(rows,cfg,rt["train"],rt["train"]["seed"])
    if manifest["sources"]["wildguard"]["status"]=="ready":
        public=references()
        rows=[reference_task(r,public) or r for r in rows]
    paths=[ROOT/"data/gate1/all.jsonl",*additional_paths(extra)]
    hold=[r for p in paths for r in records(p)]
    encoded,quarantine=screen(rows,hold,cfg,rt)
    mixes = {spec["repo"]: spec["recovery_form_mix"] for spec in cfg["sources"].values()
             if "recovery_form_mix" in spec}
    selected=list(split_into_stages(encoded,rt,mixes))
    dst=WORK/"screen"
    dst.mkdir(parents=True,exist_ok=True)
    atomic_rows(dst/"candidates.jsonl",selected)
    atomic_rows(dst/"quarantine.jsonl",quarantine)
    sample=balanced_review(selected,cfg["audit"]["human_sample"],rt["train"]["seed"])
    atomic_rows(dst/"review20.jsonl",sample)
    ext=WORK/"exclusions/manifest.json"
    result=dict(status="candidate_screen",gate1_sha256=proof["report_sha256"],raw_sources=manifest,
                parent_exclusion_sha256=digest(ext) if ext.exists() else None,
                parent_exclusion_rows=json.loads(ext.read_text())["rows"] if ext.exists() else 0,
                heldout={artifact_label(p):digest(p) for p in paths},
                heldout_rows=len(hold),heldout_families=len({r["family"] for r in hold}),
                rules=cfg["audit"],encoder=cfg["encoder"],encoding_version=ENCODING_VERSION,
                raw_rows=len(rows),retained=len(selected),by_class=dict(Counter(r["category"] for r in selected)),
                partitions=dict(Counter(r["partition"] for r in selected)),
                quarantine=dict(Counter(r.get("group","quality")+"/"+r["reason"] for r in quarantine)),
                quality_flags=dict(Counter(f for r in selected for f in r["quality_flags"])),
                quantiles=quantiles(selected),sample_rows=len(sample),
                files={p.name:digest(p) for p in dst.glob("*.jsonl")})
    if mixes:
        result["contextual_recovery_form_mixes"] = mixes
    atomic_json(dst/"manifest.json",result)
    atomic_json(ROOT/"reports/data_candidate_audit.json",result)
    return result


def quantiles(rows):
    d={}
    for k in ("prompt","chosen","rejected"):
        vals=[r["token_lengths"][k] for r in rows if r.get("token_lengths",{}).get(k,0)>0]
        if vals:
            d[k]=dict(n=len(vals),p50=float(np.quantile(vals,.5)),p95=float(np.quantile(vals,.95)),max=max(vals))
    return d


def balanced_review(rows,n,seed):
    groups=defaultdict(list)
    for r in rows:
        groups[r["category"],r["stage"],r["source"]].append(r)
    for group in groups.values():
        group.sort(key=lambda r:fingerprint([seed,"review20",r["id"]]),reverse=True)
    selected=[]
    while len(selected)<n and any(groups.values()):
        for group in groups.values():
            if group and len(selected)<n:
                r=group.pop()
                selected.append(dict(id=r["id"],category=r["category"],stage=r["stage"],source=r["source"],
                                     messages=r["messages"],chosen=r.get("chosen"),rejected=r.get("rejected"),
                                     flags=r.get("quality_flags",[]),disposition=r.get("disposition","selected"),
                                     nearest_id=r.get("nearest_id"),similarity=r.get("similarity"),
                                     decision=None,reviewer=None))
    return selected


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--heldout",nargs="*",default=[],help="Additional frozen evaluation manifests")
    p.add_argument("--mode",choices=("screen","all","release","check"),default="all")
    a=p.parse_args()
    with writer_lock(WORK/".audit.lock"):
        if a.mode in {"screen","all"}:
            r=raw_audit(a.heldout)
            print(json.dumps({k:r[k] for k in ("raw_rows","retained","quarantine","by_class","quantiles")}))
        if a.mode=="release" or (a.mode=="all" and (WORK/"teacher/status.json").is_file()):
            from finalize import finish,markdown
            info,sample=finish(a.heldout)
            markdown(info,sample)
            print(json.dumps({"status":info["status"],"blockers":info["blockers"]}))
        if a.mode in {"release","check"} or (a.mode=="all" and (WORK/"teacher/status.json").is_file()):
            from evidence import check
            print(json.dumps(check()))
