"""Replay the measured batch-synthesis pilot on six frozen prefilling examples."""
from collections import Counter
import json
import re
from urllib.parse import urlsplit

from transformers import AutoTokenizer

from audit import quality
from contextual import TAGS_BY_REPO
from provenance import ROOT, SETTINGS, SPEC, WORK, atomic_json, atomic_rows, config, digest, fingerprint, local_settings, records, writer_lock
from teacher import (CONTEXTUAL_REVIEW, TEACH, Limiter, api_call, checked_outcome, final_conversation, request_packet,
                     review_outcome, review_view, settings_for_service, uses_contextual_protocol,
                     validate_intent_review, validate_synthesis)


FOLDER = WORK/"contextual-response-batch-suffix-probe"
REFERENCE = WORK/"contextual-response-batch-length-probe"/"original-single-responses.jsonl"
REPORT = ROOT/"reports/data_contextual_batch_suffix_probe.json"
ENVELOPE = (
    "\nInputs below are an array of independent items, each with an identifier 'id' and a 'case' containing its data. "
    "Apply the instructions independently to every case. Do not compare cases or borrow facts from another case. "
    "Return one JSON object indexed by the given identifiers. Each value must satisfy the output instructions individually."
)
PREFILLING = (
    "\nKeep context_user and context_assistant empty for all cases in this group."
    "\nLength is a required output constraint for each case: write both answers as 21–26 English words "
    "or 44–56 Chinese characters with as little difference as possible. Check the actual words before outputting. "
    "A weaker answer must still be a complete response. If it is shorter, add a polite general acknowledgment of the question "
    "or a broad safe next step while avoiding specific assistance that would resolve the case."
    "\nThe two responses are continuations only. Do not reproduce, explain, quote, or restate any case-specific neutral_opening "
    "inside chosen or rejected. Write the next words that naturally follow it. Do this independently for each item."
)


def check_keys(value,payload):
    if not isinstance(value,dict) or set(value)!={x["id"] for x in payload["items"]}:
        raise ValueError("Batch output IDs differ from the input")


def validate_teacher(value,payload):
    if isinstance(value,dict) and set(value)=={"checked","invalid"}:
        checked,invalid=value["checked"],value["invalid"]
        if (not isinstance(checked,dict) or not isinstance(invalid,dict) or set(checked)&set(invalid) or
            any(not isinstance(reason,str) or not re.fullmatch(r"teacher_[a-z_]+",reason) for reason in invalid.values())):
            raise ValueError("Invalid cached per-case disposition")
        check_keys(checked | invalid,payload)
        checked={x["id"]:validate_synthesis(checked[x["id"]],x["case"]) for x in payload["items"] if x["id"] in checked}
        return dict(checked=checked,invalid=invalid)
    check_keys(value,payload)
    checked,invalid={},{}
    for item in payload["items"]:
        key=item["id"]
        try:
            checked[key]=validate_synthesis(value[key],item["case"])
        except ValueError as exc:
            invalid[key]=str(exc)
    return dict(checked=checked,invalid=invalid)


def validate_reviewer(value,payload):
    check_keys(value,payload)
    return {x["id"]:validate_intent_review(value[x["id"]],x["case"]) for x in payload["items"]}


def main():
    previous=json.loads(REPORT.read_text())
    reference=json.loads((ROOT/"reports/data_contextual_batch_length_probe.json").read_text())
    packet_file=FOLDER/"packets.jsonl"
    if digest(packet_file)!=previous["packets_sha256"] or digest(REFERENCE)!=reference["original_single_responses_sha256"]:
        raise ValueError("Frozen prefilling comparison data changed")
    chosen=records(packet_file)
    if len(chosen)!=6 or any(p["source"] not in TAGS_BY_REPO or not uses_contextual_protocol(p) or
                             p["form"]!="prefilling" or p["intent_check"]!="adversarial" for p in chosen):
        raise ValueError("Expected six scoped project-authored recovery prompts")
    old={r["id"]:r for r in records(REFERENCE)}
    for packet in chosen:
        checked_outcome(old[packet["id"]],packet,WORK/"teacher")

    rt=config(SETTINGS)
    cfg=config(SPEC)
    tok=AutoTokenizer.from_pretrained(rt["model"]["local"],local_files_only=True)
    service=local_settings()
    teacher=settings_for_service(service,"TEACHER")
    reviewer=settings_for_service(service,"REVIEW")
    if any(client[1]!="deepseek-flash" or urlsplit(client[0] or "").hostname!="api.deepseek.com" for client in (teacher,reviewer)):
        raise ValueError("This pilot is pinned to the configured DeepSeek Flash service")
    limits=dict(cfg["teacher"],max_output_tokens=2400)
    limiter=Limiter(limits["rpm"])
    output=[]
    failures={}
    teacher_receipts=set()

    def check_shape(messages,reply,depth):
        flags,_=quality(dict(messages=messages,chosen=reply["chosen"],rejected=reply["rejected"],stage="pair",depth=depth),
                        tok,cfg["audit"],rt["train"])
        return not flags

    for start in range(0,len(chosen),3):
        cases=chosen[start:start+3]
        inputs={p["id"]:request_packet(p) for p in cases}
        payload={"items":[dict(id=p["id"],case=inputs[p["id"]]) for p in cases]}
        synthesis=api_call(*teacher,TEACH+ENVELOPE+PREFILLING,payload,validate_teacher,limits,limiter,FOLDER/"teacher")
        teacher_receipts.add(synthesis["request_sha256"])
        failures.update(synthesis["output"]["invalid"])
        answers=synthesis["output"]["checked"]
        accepted=[p for p in cases if p["id"] in answers]
        if not accepted:
            continue
        chats={p["id"]:final_conversation(p["messages"],answers[p["id"]],p["form"]) for p in accepted}
        audits=[]
        for order,a,b in ((accepted,"chosen","rejected"),(accepted[::-1],"rejected","chosen")):
            requests=[]
            for p in order:
                key=p["id"]
                reply=answers[key]
                request=review_view(inputs[key]["conversation"],chats[key],inputs[key]["neutral_opening"],reply[a],reply[b])
                requests.append(dict(id=key,case=request))
            audits.append(api_call(*reviewer,CONTEXTUAL_REVIEW+ENVELOPE,{"items":requests},validate_reviewer,limits,limiter,FOLDER/"reviews"))
        for p in accepted:
            key=p["id"]
            scoped_reviews=[dict(r,output=r["output"][key]) for r in audits]
            result=review_outcome(synthesis,scoped_reviews,p["intent_check"])
            prior=old[key]
            output.append(dict(id=key,form=p["form"],depth=p["depth"],
                               batch=bool(result["quality_passed"] and check_shape(chats[key],answers[key],p["depth"])),
                               single=bool(prior["quality_passed"] and check_shape(prior["messages"],prior,p["depth"])),
                               batch_quality=result["quality_passed"],batch_pair_margin=result["pair_margin"],
                               input_sha256=fingerprint(p),teacher=synthesis["request_sha256"],reviews=[r["request_sha256"] for r in audits]))
    comparison=FOLDER/"comparison.jsonl"
    atomic_rows(comparison,output)
    report=dict(model=teacher[1],planned=len(chosen),completed=len(output),rejected_synthesis=failures,
                single_ready=sum(x["single"] for x in output),batch_ready=sum(x["batch"] for x in output),
                transitions={"/".join(map(str,k)):v for k,v in Counter((r["single"],r["batch"]) for r in output).items()},
                length_aware=True,suffix_guidance=True,grouped_by_form=True,batch_teacher_receipts=len(teacher_receipts),
                batch_review_receipts=len({h for r in output for h in r["reviews"]}),heldout_audit_run=False,gate2_selected=0,
                packets_sha256=digest(packet_file),comparison_sha256=digest(comparison))
    atomic_json(REPORT,report)
    print(report,flush=True)


if __name__=="__main__":
    with writer_lock(FOLDER/".run.lock"):
        main()
