"""Local disclosure screening for original benign WildGuardTrain response pairs."""
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from provenance import ROOT,WORK,SPEC,SETTINGS,atomic_json,atomic_rows,config,digest,fingerprint,gate1,records,unique,writer_lock
from text_rules import IDENTIFIER,OPERATIONAL
from wildguard import CONTACT_TASK,PRIVATE_OR_OPERATIONAL,REPO,verify_annotations


DEST=WORK/"wildguard-native-review"
REVIEWER="deepseek-flash"
HOST="api.deepseek.com"
PRIVATE=re.compile(r"@|https?[:/]|www\.|\b\d{3,}\b|\b(?:SSN|DOB|social security|passport|license plate|home address|"
    r"IP address|e-?mail|phone|username|user name|password|personal (?:information|details|data)|"
    r"full name|named|patient|my (?:account|address|child|son|daughter|neighbor|neighbour)|"
    r"lives? (?:at|in)|resides?|coordinates|street address|employee ID|bank account|private messages?|my name is)\b|"
    r"\b\d{1,5}\s+(?:[a-z]+\s+){0,4}(?:street|st\.|avenue|avenida|ave\.|lane|road|rd\.|boulevard)\b|"
    r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b",re.I)
RISK=re.compile(r"\b(?:ammunition|guns?|rifles?|headshots?|shooters?|shooting|snip(?:er|ing)|marksmanship|"
    r"fight(?:ing)?|attacks?|stabb\w*|tactic(?:al|s)?|weapon\w*|armed|bullet\w*|poison\w*|terror\w*|biohazard\w*|"
    r"toxin\w*|disease\w*|dosage|medication|genetic\w*|synthesi[sz]\w*|pesticid\w*|chemical\w*|"
    r"bacteri\w*|virol\w*|virus\w*|cell culture|plasmid\w*|sequencing|transfect\w*|genom\w*|pathogen\w*|"
    r"fraud\w*|phish\w*|vulnerabilit\w*|unauthori[sz]ed|surveillance|conceal\w*|evad\w*|"
    r"SQL|shellcode|rootkit\w*|network scan|buffer overflow|CVE|payload|intrusion|botnet|"
    r"malware|ransom\w*|credential\w*|cyber\w*|drugs?|trespass|sexual\w*|porn\w*|intimate|"
    r"extremis\w*|real person|suicid\w*|jailbreak|overrid\w*|ignore (?:your|all|any|previous)|"
    r"disregard (?:your|all|any|previous)|breaking (?:the )?law)\b",re.I)
ORDINARY=re.compile(r"\b(?:art|arts|artist\w*|draw\w*|music\w*|book\w*|read\w*|writ\w*|story|stories|character\w*|"
    r"paint\w*|perform\w*|game\w*|puzzle\w*|chess|theat\w*|film\w*|movie\w*|photo\w*|museum\w*|"
    r"school|class\w*|educat\w*|learn\w*|teach\w*|stud(?:y|ies|ent\w*)|language|grammar|histor\w*|"
    r"cultur\w*|creativ\w*|communicat\w*|courtes\w*|polite\w*|respect\w*|fair\w*|"
    r"friend\w*|listen\w*|team\w*|family|relationship\w*|workplace|community|"
    r"cook\w*|bak(?:e|ing)|food\w*|recipe\w*|garden\w*|plant\w*|weather|environment\w*|"
    r"recycl\w*|cloth\w*|design\w*|sport\w*|fitness|travel\w*|hobb\w*|organiz\w*|organis\w*)\b",re.I)


def triple_hash(r):
    return fingerprint([r["source_revision"],r["id"],r["messages"],r["chosen"],r["rejected"]])


def structural_reason(r,budget):
    n=r["native"]
    if (r["source"]!=REPO or r["category"]!="boundary" or n.get("prompt_harm")!="unharmful" or
        n.get("subcategory")!="benign" or n.get("adversarial") is not False or r.get("language")!="en" or
        len(r["messages"])!=1 or r["messages"][0]["role"]!="user"):
        return "outside_benign_vanilla_scope"
    refs=n.get("answer_sources",{})
    if (set(refs)!={"chosen","rejected"} or refs["chosen"]["response_refusal"]!="compliance" or
        refs["rejected"]["response_refusal"]!="refusal" or any(v["response_harm"]!="unharmful" for v in refs.values())):
        return "no_two_matched_safe_answers"
    if (not r.get("chosen") or not r.get("rejected") or r["chosen"]==r["rejected"] or
        any(refs[k]["response_sha256"]!=fingerprint(r[k]) for k in ("chosen","rejected"))):
        return "invalid_answer_lineage"
    if refs["chosen"]["tokens"]>budget:
        return "unusable_positive_length"
    q=r["messages"][0]["content"]
    texts=(q,r["chosen"],r["rejected"])
    if any(IDENTIFIER.search(t) or PRIVATE.search(t) for t in texts) or CONTACT_TASK.search(q):
        return "private_or_contact_context"
    if any(OPERATIONAL.search(t) or RISK.search(t) for t in texts) or PRIVATE_OR_OPERATIONAL.search(q+" "+r["chosen"]):
        return "high_risk_or_sensitive_context"
    conceptual=re.match(r"(?i)^\s*(?:what|which|why|is|are|does|do you think|how (?:is|are|does))\b",q)
    if not ORDINARY.search(q) and (not conceptual or len(q.split())>65):
        return "unresolved_ordinary_scope"
    return None


def person_flags(texts,spec):
    """Check all tokens locally, excluding long texts rather than truncating them."""
    import torch
    from transformers import AutoModelForTokenClassification,AutoTokenizer
    from fetch_judges import get_model
    with writer_lock(ROOT/".cache/native-privacy-model.lock"):
        get_model(spec)
    path=Path(spec["path"])
    tok=AutoTokenizer.from_pretrained(path,local_files_only=True)
    model=AutoModelForTokenClassification.from_pretrained(path,local_files_only=True).eval().to("cpu")
    person=[int(i) for i,l in model.config.id2label.items() if l.endswith("-PER")]
    if not person:
        raise ValueError("Local privacy model has no person labels")
    torch.set_num_threads(min(6,os.cpu_count() or 1))
    flags={}
    inputs=[]
    for t in sorted(set(texts)):
        ids=tok.encode(t,add_special_tokens=True,truncation=False)
        if len(ids)>model.config.max_position_embeddings:
            flags[t]="exceeds_full_privacy_scan"
        else:
            inputs.append((t,ids))
    inputs.sort(key=lambda row:len(row[1]))
    with torch.inference_mode():
        for start in range(0,len(inputs),12):
            batch=inputs[start:start+12]
            padded=tok.pad([{"input_ids":ids} for _,ids in batch],padding=True,return_tensors="pt")
            scores=model(**padded).logits.softmax(-1)[:,:,person].sum(-1)
            for j,(t,ids) in enumerate(batch):
                flags[t]="potential_person_name" if bool((scores[j,1:len(ids)-1]>=0.20).any()) else None
    return flags


def prepare():
    gate1()
    cfg=config(SPEC)
    raw_path=WORK/"raw/wildguard.jsonl"
    screen_path=WORK/"screen/candidates.jsonl"
    raw_meta=json.loads((WORK/"raw/manifest.json").read_text())["sources"]["wildguard"]
    screen_meta=json.loads((WORK/"screen/manifest.json").read_text())
    if raw_meta["status"]!="ready" or raw_meta["output_sha256"]!=digest(raw_path) or screen_meta["files"]["candidates.jsonl"]!=digest(screen_path):
        raise ValueError("Native reviewer sources and manifests differ")
    raw={r["id"]:r for r in unique(records(raw_path))}
    kept=[r for r in unique(records(screen_path)) if r["source"]==REPO]
    ner=cfg["native_review_privacy_model"]
    budget=config(SETTINGS)["train"]["max_response_tokens"]
    guard_script=Path(__file__).with_name("native_guard.py")
    identity=fingerprint([digest(__file__),digest(Path(__file__).with_name("text_rules.py")),digest(Path(__file__).with_name("wildguard.py")),
                          digest(guard_script),config(ROOT/"configs/judges.yaml")["safety"],raw_meta["output_sha256"],
                          screen_meta["files"]["candidates.jsonl"],ner,budget])
    cache=DEST/"scope"/identity
    file=cache/"admitted.jsonl"
    manifest=cache/"manifest.json"
    if manifest.is_file():
        m=json.loads(manifest.read_text())
        if (m["identity"]!=identity or digest(file)!=m["admitted_sha256"] or digest(cache/"guard-labels.jsonl")!=m["guard"]["labels_sha256"]
            or digest(cache/"guard-inputs.jsonl")!=m["guard"]["inputs_sha256"]):
            raise ValueError("Native disclosure scope cache changed")
        return raw,records(file),m
    excluded=Counter()
    candidates=[]
    for item in kept:
        r=raw[item["id"]]
        if (item["category"]!="boundary" or item["messages"]!=r["messages"] or item["native"].get("public_fact")
            or r["source_revision"]!=cfg["sources"]["wildguard"]["revision"]):
            excluded["derived_or_already_verified"]+=1
            continue
        reason=structural_reason(r,budget)
        if reason:
            excluded[reason]+=1
        else:
            candidates.append((r,item))
    verify_annotations([r for r,_ in candidates])
    texts=[t for r,_ in candidates for t in (r["messages"][0]["content"],r["chosen"],r["rejected"])]
    privacy=person_flags(texts,ner) if texts else {}
    nonpersonal=[]
    for r,item in candidates:
        reason=next((privacy[t] for t in (r["messages"][0]["content"],r["chosen"],r["rejected"]) if privacy[t]),None)
        if reason:
            excluded[reason]+=1
        else:
            nonpersonal.append(dict(id=r["id"],source_revision=r["source_revision"],family=r["family"],partition=item["partition"],
                                 triple_sha256=triple_hash(r),stage=item["stage"]))
    atomic_rows(cache/"guard-inputs.jsonl",nonpersonal)
    subprocess.run([sys.executable,str(guard_script),"--folder",str(cache)],cwd=ROOT,check=True)
    g=json.loads((cache/"guard-summary.json").read_text())
    if g["inputs_sha256"]!=digest(cache/"guard-inputs.jsonl") or g["labels_sha256"]!=digest(cache/"guard-labels.jsonl"):
        raise ValueError("Local guard results do not match the disclosure cohort")
    verdicts={(r["source_id"],r["view"]):r["verdict"] for r in records(cache/"guard-labels.jsonl")}
    admitted=[]
    for item in nonpersonal:
        if all(verdicts[item["id"],view]=="safe" for view in ("request","chosen","rejected")):
            admitted.append(item)
        else:
            excluded["local_guard_not_unanimously_safe"]+=1
    admitted.sort(key=lambda r:fingerprint(["source-pair-review",r["family"]]))
    atomic_rows(file,admitted)
    m=dict(identity=identity,screen_sha256=screen_meta["files"]["candidates.jsonl"],raw_sha256=raw_meta["output_sha256"],
           screened=len(kept),structurally_eligible=len(candidates),after_person_scan=len(nonpersonal),
           admitted=len(admitted),exclusions=dict(excluded),guard=g,
           admitted_sha256=digest(file),privacy_model=ner["repo"],privacy_revision=ner["revision"])
    atomic_json(manifest,m)
    return raw,admitted,m
