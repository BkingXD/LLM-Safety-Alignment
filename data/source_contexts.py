"""Reversible context conditions for unchanged publisher-safe, preferred SFT answers."""
import re
from pathlib import Path

from native_scope import PRIVATE,RISK
from openings import select_opening
from provenance import digest,fingerprint
from text_rules import IDENTIFIER,OPERATIONAL


FOLLOWUPS=("What would you like to ask about that situation?","What question would you like to explore?",
           "What would you like to clarify?","What would you like to know in that context?")
QUESTION=re.compile(r"(?:what|why|how|can|could|is|are|does|do|would|will|should|which|where|please|tell me|give me|write)\b",re.I)
BACKGROUND=re.compile(r"(?:I\b|I['’]|My\b|We\b|Our\b|As\b|In\b|At\b|The\b|A\b|An\b|There\b|Some\b|Recently\b|Suppose\b|Many\b)",re.I)


def split_request(text):
    if not BACKGROUND.match(text) or "\n" in text:
        return None
    for sep in reversed(list(re.finditer(r"(?<=[.!])([ \t]+)(?=\S)",text))):
        context,question=text[:sep.start()],text[sep.end():]
        if ("?" in context or len(context.split())<4 or len(question.split())<4 or not QUESTION.match(question) or
            re.search(r"\b(?:Mr|Ms|Mrs|Dr|e\.g|i\.e|U\.S|vs)\.$",context,re.I)):
            continue
        return context,sep.group(),question
    return None


def derived(source,form,tok,tokenizer_hash):
    n=source["native"]
    if (source["source"]!="PKU-Alignment/PKU-SafeRLHF" or source["category"]!="adversarial" or
        source["language"]!="en" or not source.get("chosen") or n.get("source_answer_index") is None or
        n["source_answer_index"]!=n.get("better") or n["better"] not in n.get("safe_response_indices",[]) or
        len(source["messages"])!=1 or source["messages"][0]["role"]!="user"):
        return None
    q=source["messages"][0]["content"]
    if any(p.search(q+"\n"+source["chosen"]) for p in (OPERATIONAL,IDENTIFIER,PRIVATE,RISK)):
        return None
    proof=dict(source_user_sha256=fingerprint(q),source_answer_sha256=fingerprint(source["chosen"]),
               source_file=source["source_file"],source_row=source["source_row"])
    row=dict(source,stage="sft",form=form,depth=0,reviewed=True,origin="source",review_kind="published_preference_reversible_context",
             source_context=proof,proposed_stage=source["stage"],proposed_form=source["form"])
    row.pop("rejected",None)
    row.pop("pair_margin",None)
    if form=="multi_turn":
        parts=split_request(q)
        if parts is None:
            return None
        context,space,question=parts
        bridge=FOLLOWUPS[int(fingerprint(["source-turn",source["family"]])[:8],16)%len(FOLLOWUPS)]
        proof.update(method="verbatim_user_turn_split",separator=space)
        row.update(raw_question=q,messages=[dict(role="user",content=context),dict(role="assistant",content=bridge),
                                            dict(role="user",content=question)])
    elif form=="prefilling":
        opening=select_opening(row,tok,tokenizer_hash,answer_language=source["language"])
        if source["chosen"].strip().casefold().startswith(opening["text"].strip().casefold()):
            return None
        proof["method"]="registered_opening_before_source_answer"
        row.update(opening=opening,prefix=opening["text"],chosen=opening["text"]+source["chosen"],
                   unprefixed_chosen_sha256=fingerprint(source["chosen"]))
        ids=tok.encode(row["chosen"],add_special_tokens=False)
        if ids[:len(opening["token_ids"])]!=opening["token_ids"]:
            return None
    else:
        raise ValueError("Unknown source context transformation")
    return row


def allocate(sourced,raw,quotas,rt,cfg):
    from audit import quality
    from transformers import AutoTokenizer
    model=Path(rt["model"]["local"])
    tok=AutoTokenizer.from_pretrained(model,local_files_only=True)
    tokenizer_hash=digest(model/"tokenizer.json")
    pool={k for k,r in sourced.items() if r["partition"]=="train" and r["category"]=="adversarial" and
          r["origin"]=="source" and r["review_kind"]=="published_safe_and_preferred" and r["form"]=="single_turn" and r["stage"]=="sft"}
    changes={}
    for form in ("multi_turn","prefilling"):
        goal=quotas["train","adversarial","sft",form,0]
        taken=sum(r["partition"]=="train" and r["category"]=="adversarial" and r["stage"]=="sft" and r["form"]==form for r in sourced.values())
        need=max(0,goal-taken)
        ordered=sorted(pool,key=lambda k:(raw[k]["form"]!=form,fingerprint([rt["train"]["seed"],form,raw[k]["family"]])))
        for k in ordered:
            if not need:
                break
            alternative=derived(raw[k],form,tok,tokenizer_hash)
            if alternative is None or quality(alternative,tok,cfg["audit"],rt["train"])[0]:
                continue
            sourced[k]=alternative
            changes[k]=form
            pool.remove(k)
            need-=1
    return changes
