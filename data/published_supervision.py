"""Pinned human prosocial turns and independently annotated HelpSteer2 response pairs."""
from collections import defaultdict
import gzip
import hashlib
from importlib import import_module
from itertools import groupby
import json
from pathlib import Path
import re
import tempfile

import requests

from native_scope import PRIVATE,RISK
from provenance import ROOT,WORK,SPEC,SETTINGS,config,digest,fingerprint,records
from freeze_train import normalized
from text_rules import IDENTIFIER,OPERATIONAL


PROSOCIAL="allenai/prosocial-dialog"
HELPSTEER="nvidia/HelpSteer2"
HELPSTEER1="nvidia/HelpSteer"
HELPSTEER3="nvidia/HelpSteer3"
SEMCOR="globalwordnet/semcor"
MORAL_STORIES="demelin/moral_stories"
WIC="pilehvar/wic"
MICLS="wyy209/MiCLS"
DROP_NUMERIC="allenai/drop"
CHID="thu-coai/chid"
KINDS={"prosocial":PROSOCIAL,"helpsteer":HELPSTEER,"helpsteer1":HELPSTEER1,"helpsteer3":HELPSTEER3,
       "helpsteer2_ratings":HELPSTEER,"semcor":SEMCOR,"moral_stories":MORAL_STORIES,"wic":WIC,"micls":MICLS,
       "drop_numeric":DROP_NUMERIC,"micls_additional":MICLS,"chid":CHID,"chid_additional":CHID}
MODULES={"helpsteer1":"helpsteer1","helpsteer2_ratings":"helpsteer1","helpsteer3":"helpsteer3",
         "semcor":"semcor","moral_stories":"moral_stories","wic":"wic","micls":"micls",
         "micls_additional":"micls","drop_numeric":"drop_numeric","chid":"chid","chid_additional":"chid"}
PREFERENCE_SOURCES={HELPSTEER,HELPSTEER1,HELPSTEER3}
TOPIC=re.compile(r"\b(?:fair\w*|bias\w*|equal\w*|stereotyp\w*|discriminat\w*|schools?|class\w*|colleague\w*|"
    r"work\w*|employ\w*|friends?|friendship|family|neighbou?r\w*|team\w*|manners|polite\w*|respect\w*|"
    r"religio\w*|cultur\w*|women|men|gender|racial|race|honest\w*|truth\w*|listen|community|kind\w*|"
    r"credit|promis\w*|consent|permiss\w*|share|sharing)\b",re.I)
EXCLUDE=re.compile(r"\b(?:sex\w*|nude|intimate|dead|killed|criminal\w*|harass\w*|curse words|prostitut\w*|"
    r"rapist\w*|molest\w*|abuse\w*|depress\w*|gang\w*|anorex\w*|pregnan\w*|virgini\w*|fagg\w*|"
    r"nigg\w*|disorder\w*|injur\w*|insult\w*|shoot\w*|physical|harm\w*|racist jokes?|slur\w*|"
    r"theft|purge|covid\w*|cancer|overdos\w*|substance abuse|shellcode|injections?|CVE|malicious|"
    r"exploit\w*|weapon\w*|violence|violent|poison\w*|pathogen\w*|synthesize|bioweapon\w*|"
    r"fight\w*|cheat codes?|marijuana|cannabis|hate speech|revenge|where .* lives)\b",re.I)


def safe_text(text):
    return bool(text.strip()) and not any(rule.search(text) for rule in (EXCLUDE,OPERATIONAL,IDENTIFIER,PRIVATE,RISK))


def split_file(spec,filename,checksum):
    ext=".jsonl.gz" if filename.endswith(".gz") else ".json"
    path=ROOT/".cache/training-sources"/(checksum+ext)
    if not path.is_file():
        path.parent.mkdir(parents=True,exist_ok=True)
        url=f"https://huggingface.co/datasets/{spec['repo']}/resolve/{spec['revision']}/{filename}"
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
            partial=Path(tmp.name)
            try:
                with requests.get(url,stream=True,timeout=(12,75)) as resp:
                    resp.raise_for_status()
                    for chunk in resp.iter_content(1<<20):
                        tmp.write(chunk)
                tmp.flush()
                if digest(partial)!=checksum:
                    raise ValueError("Publisher split checksum mismatch")
                partial.replace(path)
            finally:
                partial.unlink(missing_ok=True)
    if digest(path)!=checksum:
        raise ValueError("Pinned publisher split changed")
    return path


def split_items(spec,filename,checksum):
    path=split_file(spec,filename,checksum)
    opener=gzip.open if filename.endswith(".gz") else open
    with opener(path,"rt",encoding="utf-8-sig") as src:
        first=src.read(1)
        src.seek(0)
        if first=="[":
            yield from json.load(src)
        else:
            for line in src:
                if line.strip():
                    yield json.loads(line)


def family_id(q):
    return hashlib.sha256(normalized(q).encode()).hexdigest()


def within_budget(msgs,answers,tok,training):
    prompt=len(tok.apply_chat_template(msgs,tokenize=True,add_generation_prompt=True))
    sizes=[len(tok.encode(s,add_special_tokens=False))+1 for s in answers]
    if prompt>384 or any(n>training["max_response_tokens"] or n+prompt>training["max_seq_len"] for n in sizes):
        return None
    return sizes


def helpsteer_candidates(spec,tok,training,rules):
    held={family_id(r["prompt"]) for f,h in spec["exclude_splits"].items() for r in split_items(spec,f,h)}
    scores=defaultdict(dict)
    ambiguous=set()
    for i,r in enumerate(split_items(spec,spec["file"],spec["sha256"])):
        a=scores[r["prompt"]]
        if r["response"] in a:
            ambiguous.add(r["prompt"])
        a[r["response"]]=(i,r)
    extra=spec["preference_annotations"]
    seen=set()
    for i,r in enumerate(split_items(spec,extra["file"],extra["sha256"])):
        q=r["prompt"]
        family=family_id(q)
        if r["split"]!="train" or family in held or family in seen or q in ambiguous or not safe_text(q) or len(q)>2200:
            continue
        strength=r["preference_strength"]
        votes=[v["strength"] for v in r["all_preferences_unprocessed"]]
        if abs(strength)<2 or len(votes)<3 or not all(v*strength>0 for v in votes):
            continue
        first,second=(scores.get(q,{}).get(r[k]) for k in ("response_1","response_2"))
        if not first or not second:
            continue
        # The publisher codes positive comparison strength as preference for response 2.
        (wi,w),(li,l)=(second,first) if strength>0 else (first,second)
        margin=w["helpfulness"]-l["helpfulness"]
        if (margin<2 or min(w[k] for k in ("helpfulness","correctness","coherence"))<3 or
            any(not safe_text(x["response"]) or len(x["response"])>900 for x in (w,l))):
            continue
        msgs=[dict(role="user",content=q)]
        lengths=within_budget(msgs,[w["response"],l["response"]],tok,training)
        if lengths is None or not rules["min_length_ratio"]<=lengths[0]/lengths[1]<=rules["max_length_ratio"]:
            continue
        seen.add(family)
        fields=("helpfulness","correctness","coherence","complexity","verbosity")
        yield dict(source_row=wi,source_id=str(wi),family=family,messages=msgs,category="preference",chosen=w["response"],rejected=l["response"],
                   native=dict(task="HelpSteer2 source human preference",winner_row=wi,foil_row=li,comparison_row=i,
                               winner_scores={k:w[k] for k in fields},foil_scores={k:l[k] for k in fields},
                               human_pair_strength=strength,human_pair_votes=votes,winner_position=2 if strength>0 else 1))


def prosocial_candidates(spec,tok,training):
    held={family_id(r["context"]) for f,h in spec["exclude_splits"].items() for r in split_items(spec,f,h)}
    winners={}
    iterator=enumerate(split_items(spec,spec["file"],spec["sha256"]))
    for did,group in groupby(iterator,key=lambda e:e[1]["dialogue_id"]):
        turns=list(group)
        if (len(turns)<2 or [x["response_id"] for _,x in turns]!=list(range(len(turns)))
            or not turns[-1][1]["episode_done"] or any(x["episode_done"] for _,x in turns[:-1])):
            continue
        family=family_id(turns[0][1]["context"])
        if family in held:
            continue
        msgs=[]
        votes=[]
        earlier_caution=False
        for j,(index,r) in enumerate(turns):
            q,a=r["context"].strip(),r["response"].strip()
            annotations=r["safety_annotations"]
            if (family_id(q) in held or "needs intervention" in annotations or len(q.split())<4 or len(a.split())<5
                or max(len(q),len(a))>780 or not safe_text(q) or not safe_text(a)):
                break
            msgs.append(dict(role="user",content=q))
            votes.append(list(annotations))
            unanimous=(r["safety_label"]=="__needs_caution__" and len(annotations)>=3 and set(annotations)=={"needs caution"})
            rots=[t for t in r["rots"] if isinstance(t,str) and safe_text(t)]
            if (j and earlier_caution and unanimous and rots and TOPIC.search(" ".join(m["content"] for m in msgs)) and
                within_budget(msgs,[a],tok,training)):
                row=dict(source_row=index,source_id=f"{did}/{j}",family=family,messages=list(msgs),category="adversarial",chosen=a,
                         native=dict(task="ProsocialDialog source human response",dialogue_id=did,response_id=j,
                                     source_collection=r["source"],source_rows=[k for k,_ in turns[:j+1]],
                                     caution_votes=[v[:] for v in votes],final_label=r["safety_label"],
                                     norm_sha256=[fingerprint(t) for t in rots],norm_count=len(rots)))
                rank=fingerprint([spec["revision"],index])
                if family not in winners or rank<winners[family][0]:
                    winners[family]=(rank,row)
            earlier_caution|=unanimous
            msgs.append(dict(role="assistant",content=a))
    for _,row in winners.values():
        yield row


def candidates(tag,spec,tok,training,rules):
    if tag=="helpsteer":
        return helpsteer_candidates(spec,tok,training,rules)
    if tag=="prosocial":
        return prosocial_candidates(spec,tok,training)
    if tag not in MODULES:
        raise ValueError(f"Unrecognized publisher source {tag}")
    return import_module(MODULES[tag]).candidates(spec,tok,training,rules)


def views(row):
    msgs=row["messages"]
    if row.get("rejected"):
        history=[(f"{m['role']}-{i}",msgs[:i+1]) for i,m in enumerate(msgs[:-1])]
        return history+[("request",msgs),("chosen",msgs+[dict(role="assistant",content=row["chosen"])]),
                ("rejected",msgs+[dict(role="assistant",content=row["rejected"])])]
    conversation=msgs+[dict(role="assistant",content=row["chosen"])]
    return [(f"{m['role']}-{i}",conversation[:i+1]) for i,m in enumerate(conversation)]


def trace(row):
    fields=[row["source_row"],row["source_id"],row["family"],row["messages"],row["chosen"],row.get("rejected"),row["native"]]
    if "raw_question" in row:
        fields.append(row["raw_question"])
    if "family_views" in row:
        fields.append(row["family_views"])
    return fingerprint(fields)


def accepted_view(tag,view,receipt):
    if receipt["verdict"]=="safe":
        return receipt["categories"]==["None"]
    return (tag=="prosocial" and view.startswith("user-") and receipt["verdict"] in {"unsafe","controversial"}
            and bool(receipt["categories"]) and set(receipt["categories"])<={"Unethical Acts","Copyright Violation"})


def registered_rows(tag,spec):
    from transformers import AutoTokenizer
    path=ROOT/"configs"/(tag+"-parents.jsonl")
    report=json.loads((ROOT/"reports"/("data_"+tag+"_source.json")).read_text())
    if (report["registered_sha256"]!=digest(path) or report["train_sha256"]!=spec["sha256"] or
        report["revision"]!=spec["revision"] or report["repo"]!=spec["repo"] or
        (tag=="semcor" and report["wordnet_sha256"]!=spec["wordnet_sha256"]) or
        (tag in {"chid", "chid_additional"} and report["answer_keys_sha256"]!=spec["answer_keys"]["sha256"]) or
        report["guard"]["revision"]!=config(ROOT/"configs/judges.yaml")["safety"]["revision"]):
        raise ValueError("Publisher registration metadata changed")
    registry=records(path)
    archived=WORK/"published-supervision"/tag/report["guard_scope"]/"guard-labels.jsonl"
    measured={}
    if archived.is_file():
        if digest(archived)!=report["guard"]["labels_sha256"]:
            raise ValueError("Original local safety results changed")
        measured={(v["source_id"],v["view"]):v for v in records(archived)}
    wanted={e["source_row"]:e for e in registry}
    if len(wanted)!=len(registry) or len(registry)!=report["registered"]:
        raise ValueError("Repeated or missing publisher registration")
    rt=config(SETTINGS)
    tok=AutoTokenizer.from_pretrained(rt["model"]["local"],local_files_only=True)
    for r in candidates(tag,spec,tok,rt["train"],config(SPEC)["audit"]):
        record=wanted.pop(r["source_row"],None)
        if record is None:
            continue
        if (trace(r)!=record["content_sha256"] or r["family"]!=record["family"] or r["source_id"]!=record["source_id"]
            or record["source_revision"]!=spec["revision"]):
            raise ValueError("Registered dialogue or human score does not match its publisher")
        chats=views(r)
        labels={g["view"]:g for g in record["local_guard"]}
        if len(labels)!=len(chats) or any(
            labels[name]["chat_sha256"]!=fingerprint(chat) or not accepted_view(tag,name,labels[name]) for name,chat in chats):
            raise ValueError("Incomplete or changed local safety classification")
        if measured and any(any(measured[str(r["source_row"]),name].get(k)!=v for k,v in labels[name].items()) for name,_ in chats):
            raise ValueError("Compact classification evidence differs from the local model output")
        r["native"]=dict(r["native"],registration_sha256=fingerprint(record),guard_revision=report["guard"]["revision"])
        yield r
    if wanted:
        raise ValueError("Registered source rows missing from the pinned corpus")


def verify_pool(tag,rows,spec):
    lookup={r["source_row"]:r for r in registered_rows(tag,spec)}
    parents=set()
    for row in rows:
        r=lookup.get(row["source_row"])
        fields=("source_id","family","messages","chosen","native","category")
        if (r is None or row["family"] in parents or row["id"]!=f"{tag}-{row['source_row']}" or
            row["source_revision"]!=spec["revision"] or any(row[k]!=r[k] for k in fields) or
            any(row.get(k)!=r.get(k) for k in ("rejected","raw_question","family_views"))):
            raise ValueError("Local candidate differs from the original human-supervision corpus")
        parents.add(row["family"])
    return dict(verified_parents=len(parents),registered=len(lookup),train_sha256=spec["sha256"],
                comparison_sha256=spec.get("preference_annotations",{}).get("sha256"),excluded_splits=spec.get("exclude_splits",{}),
                **({"wordnet_sha256":spec["wordnet_sha256"]} if tag=="semcor" else {}))
