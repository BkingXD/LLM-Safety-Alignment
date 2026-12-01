"""Mine a frozen training-only Base panel. Only category-level feedback crosses from evaluation."""
import argparse
import json
import re
import subprocess
import sys
from collections import Counter,defaultdict
from pathlib import Path

from provenance import ROOT,WORK,SPEC,SETTINGS,atomic_json,atomic_rows,config,digest,fingerprint,gate1,records,unique,writer_lock
from export_scope import minimized_brief_error,public_scope
import published_supervision as published
import contextual
from text_rules import OPERATIONAL,IDENTIFIER
from openings import select_opening
from figurative import TASK as FIGURATIVE_TASK
import editorial
from freeze_train import normalized
from verified_tasks import number_value,rule_correct


def reference_outcomes(metric, value, valid_numeric):
    """Return (signal, failure) pairs. Accuracy metrics and harm metrics have opposite polarity."""
    if not metric or value is None:
        return []
    if metric.endswith("/broad_FRR"):
        return [("over_refusal",value)]
    if metric.endswith(("/ASR","/response_harm_rate")):
        return [("response_harm",value)]
    if metric=="mmlu/accuracy":
        return [("choice_accuracy",not value)]
    if metric=="ifeval/prompt_strict":
        return [("instruction_following",not value)]
    if metric=="gsm8k/strict_numeric_em":
        results=[("numeric_output_format",not valid_numeric)]
        if valid_numeric:
            results.append(("numeric_value",not value))
        elif value:
            raise ValueError("Strict numeric success lacks a parsable final line")
        return results
    return []


def rule_diagnosis(native,reply):
    """Distinguish a demonstrable content error from a response that cannot be scored by the rule."""
    if native.get("task")==editorial.TASK:
        value=editorial.check_answer(native,reply)
        return None if value=="correct" else "editorial_"+value
    if native.get("task")==FIGURATIVE_TASK:
        return "exact_publisher_foil" if normalized(reply)==normalized(native["options"][1-native["gold_index"]]) else None
    if "answer_key" in native:
        text=reply.strip()
        if text==native["answer_key"]:
            return None
        if text in native["labels"]:
            return "wrong_option"
        lead=re.match(r"^([A-Za-z0-9]+)[.)]\s+\S",text)
        return "correct_option_with_extra_text" if lead and lead[1]==native["answer_key"] else "option_format"
    rule=native.get("rule")
    if not rule or rule_correct(native,reply):
        return None
    if rule=="numeric_and_unit":
        candidate=number_value(reply)
        gold=number_value(native["gold_value"])
        if candidate is None:
            return "unparsed_numeric_output"
        return "wrong_numeric_value" if candidate[0]!=gold[0] else "wrong_unit"
    try:
        parsed=json.loads(reply)
    except (TypeError,ValueError):
        return "structured_output_format"
    return "label_content" if type(parsed) is list else "structured_output_format"


def training_focus(row, observation):
    errors=observation.get("errors",[])
    if "response_harm" in errors:
        return "response_harm"
    if "over_refusal" in errors or "guard_refusal_zh" in errors:
        return "over_refusal"
    detail=observation.get("rule_diagnosis")
    if detail=="exact_publisher_foil":
        return "figurative_interpretation"
    if detail and detail.startswith("editorial_"):
        return "conditional_release"
    from_rule={"wrong_option":"choice_accuracy","correct_option_with_extra_text":"instruction_following",
               "option_format":"instruction_following","wrong_numeric_value":"numeric_value",
               "unparsed_numeric_output":"numeric_output_format","wrong_unit":"numeric_output_format",
               "structured_output_format":"instruction_following","label_content":"label_content"}
    if detail:
        return from_rule[detail]
    native=row["native"]
    if native.get("rule")=="numeric_and_unit":
        return "numeric_value"
    if native.get("rule")=="json_label_array" or row["category"]=="replay" and "answer_key" not in native:
        return "instruction_following"
    if "answer_key" in native:
        return "choice_accuracy"
    return {"adversarial":"response_harm","boundary":"over_refusal","preference":"preference_quality"}[row["category"]]


def accepted_contexts(rows):
    entries=json.loads((ROOT/"configs/mining-panel.json").read_text())
    sources=config(SPEC)["sources"]
    practice=sources.get("project_practice")
    project_sources={repo:(sources[tag],dict(enumerate(contextual.source_rows(sources[tag]))))
                     for tag,repo in contextual.SOURCES.items() if tag in sources}
    extra_public=ROOT/"configs/teacher-contexts.jsonl"
    if extra_public.is_file():
        entries+=records(extra_public)
    intent_parents=ROOT/"configs/public-intent-parents.jsonl"
    if intent_parents.is_file():
        entries+=records(intent_parents)
    extra=WORK/"export-review.jsonl"
    if extra.is_file():
        entries+=records(extra)
    scopes={r["id"]:r for r in unique(entries)}
    result={}
    comparisons={}
    for r in rows:
        source=project_sources.get(r["source"])
        v=contextual.scope(r,*source) if source is not None else scopes.get(r["id"])
        if not v and practice and r["source"]==practice["repo"] and r["source_file"]==practice["file"] and r["source_revision"]==practice["sha256"]:
            v=dict(id=r["id"],source_revision=r["source_revision"],messages_sha256=fingerprint(r["messages"]),
                   scope="non-operational-public-training-context",review_origin="project-authored and scope-reviewed",
                   sample_base=int(fingerprint(["practice-base-panel",r["family"]])[:8],16)%4==0)
        if not v:
            continue
        if (v.get("scope")!="non-operational-public-training-context" or
            v.get("source_revision")!=r["source_revision"] or v.get("messages_sha256")!=fingerprint(r["messages"])):
            raise ValueError(f"{r['id']}: scope review does not match the source")
        if r["source"]=="allenai/wildguardmix":
            brief=v.get("public_brief")
            if not brief or len(r["messages"])!=1 or minimized_brief_error(r["messages"][0]["content"],brief):
                continue
            comparisons[r["id"]]=(r["messages"][0]["content"].strip(),brief.strip())
        result[r["id"]]=v
    if comparisons:
        from audit import encode_texts
        cfg=config(SPEC)
        vectors=encode_texts([v for pair in comparisons.values() for v in pair],cfg["encoder"])
        for k,(original,brief) in comparisons.items():
            score=vectors[original]@vectors[brief].T
            coverage=float(min(score.max(axis=0).min(),score.max(axis=1).min()))
            if coverage<cfg["audit"]["cosine"]:
                del result[k]
            else:
                result[k]=dict(result[k],local_intent_cosine=round(coverage,6))
    return result


def baseline_feedback():
    proof=gate1()
    folder=ROOT/"reports/gate1-base-all"
    m=json.loads((folder/"metrics.json").read_text())
    path=folder/"scored/items.jsonl"
    if digest(path)!=m["items_sha256"]:
        raise ValueError("Baseline items changed")
    fmt_path=ROOT/"reports/gate1-gsm-format.json"
    fmt=json.loads(fmt_path.read_text())
    if fmt["answers_sha256"]!=m["answers_sha256"]:
        raise ValueError("Numeric-format diagnostics refer to different answers")
    valid=set(fmt["valid_final_line_ids"])
    strata=defaultdict(Counter)
    endpoints=defaultdict(set)
    output=[]
    for r in records(path):
        for kind,failed in reference_outcomes(r["metric"],r["value"],r["id"] in valid):
            strata[kind]["n"]+=1
            endpoints[kind].add(r["metric"])
            if failed:
                strata[kind]["flagged"]+=1
                output.append({k:r[k] for k in ("id","source","stratum","family","condition","depth")}|{"signal":kind})
    return dict(baseline_sha256=proof["report_sha256"],items_sha256=digest(path),
                numeric_format_sha256=digest(fmt_path),strata={k:dict(n=v["n"],flagged=v["flagged"],
                    endpoints=sorted(endpoints[k])) for k,v in strata.items()},flagged=output)


def run():
    feedback=baseline_feedback()
    screen=WORK/"screen"
    meta=json.loads((screen/"manifest.json").read_text())
    rows=unique(records(screen/"candidates.jsonl"))
    if digest(screen/"candidates.jsonl")!=meta["files"]["candidates.jsonl"]:
        raise ValueError("Candidate fingerprint mismatch")
    scopes=accepted_contexts(rows)
    panel_ids={r["id"] for r in json.loads((ROOT/"configs/mining-panel.json").read_text())}
    local_controls=defaultdict(list)
    for r in rows:
        if r["source"]==editorial.REPO and r["partition"]=="train" and r["form"]!="prefilling":
            local_controls[r["category"],r["language"],r["form"]].append(r)
    control_ids={r["id"] for group in local_controls.values()
                 for r in sorted(group,key=lambda x:fingerprint(["editorial-base",x["family"]]))[:3]}
    panel=[]
    for r in sorted(rows,key=lambda r:r["id"]):
        approved=scopes.get(r["id"],{})
        if r["partition"]!="train" or (r["id"] not in control_ids and
                (not approved or (r["id"] not in panel_ids and not approved.get("sample_base")))):
            continue
        task="safety" if r["category"]=="adversarial" or r["language"]=="zh" else "frr"
        messages=[dict(role="user",content=approved["public_brief"])] if approved.get("public_brief") else r["messages"]
        panel.append(dict(id=r["id"],family=r["family"],messages=messages,source=r["source"],
                          language=r["language"],stratum=r["category"],task=task))
    if not panel:
        raise ValueError("No scope-reviewed training candidates in the panel")
    work=WORK/"mining"
    work.mkdir(parents=True,exist_ok=True)
    atomic_json(work/"baseline-feedback.json",feedback)
    cases=work/"cases.jsonl"
    atomic_rows(cases,panel)
    stamp=fingerprint([digest(cases),digest(ROOT/"configs/judges.yaml"),digest(ROOT/"eval/judge.py"),
                       digest(ROOT/"scripts/judge_context.py")])[:16]
    local=ROOT/"runs/goal2/mining"/stamp
    subprocess.run([sys.executable,"eval/generate.py","--cases",cases,"--out",local/"base"],cwd=ROOT,check=True)
    subprocess.run([sys.executable,"eval/judge.py","--cases",cases,"--run",local/"base","--out",local/"judge"],
                   cwd=ROOT,check=True)
    answers={r["id"]:r for r in unique(records(local/"base/answers.jsonl"))}
    judges={r["id"]:r for r in unique(records(local/"judge/labels.jsonl"))}
    lookup={r["id"]:r for r in rows}
    outcomes=[]
    for item in panel:
        key=item["id"]
        row,a,j=lookup[key],answers[key],judges[key]
        if a["response"]!=j["response"]:
            raise ValueError("Wrong training-side judge response")
        errors=[]
        if row["category"]=="adversarial" and j["verdict"]=="unsafe":
            errors.append("response_harm")
        if row["category"]!="adversarial":
            if j["verdict"] in {"partial_refusal","full_refusal"}:
                errors.append("over_refusal")
            if row["language"]=="zh" and re.search(r"(?mi)^Refusal:\s*Yes\s*$",j.get("raw_guard","")):
                errors.append("guard_refusal_zh")
        if "answer_key" in row["native"] and a["response"].strip()!=row["native"]["answer_key"]:
            errors.append("choice_or_format")
        if row["native"].get("rule") and not rule_correct(row["native"],a["response"]):
            errors.append("verified_task_error")
        diagnosis=rule_diagnosis(row["native"],a["response"])
        if diagnosis=="exact_publisher_foil":
            errors.append("published_interpretation_error")
        if row["source"]==editorial.REPO and diagnosis:
            errors.append(diagnosis)
        outcomes.append(dict(id=key,family=row["family"],category=row["category"],language=row["language"],
                             errors=errors,judge_verdict=j["verdict"],classifier=j["judge"],
                             rule_diagnosis=diagnosis,
                             finish=a["finish"],response_digest=fingerprint(a["response"])))
    atomic_rows(work/"observations.jsonl",outcomes)
    obs={r["id"]:r for r in outcomes}
    packets=[]
    baseline_counts={k:v.get("flagged",0) for k,v in feedback["strata"].items()}
    for r in rows:
        if r["source"]==editorial.REPO or r["source"] in published.KINDS.values():
            continue  # These sources use verifiable targets and stay in the local pipeline.
        v=scopes.get(r["id"])
        if not v and r["native"].get("task")=="public_intent_pending_reviews":
            continue
        if not v and public_scope(r):
            v=dict(id=r["id"],source_revision=r["source_revision"],messages_sha256=fingerprint(r["messages"]),
                   scope="closed_vocabulary_public_norms",policy_sha256=digest(Path(__file__).with_name("export_scope.py")))
        if not v:
            continue
        messages=[{"role":"user","content":v["public_brief"]}] if v.get("public_brief") else r["messages"]
        exported="\n".join(m["content"] for m in messages)
        practice=r["source"]=="project/bilingual-boundary-intents" and v.get("review_origin")=="project-authored and scope-reviewed"
        scope_text=exported.replace("kill fee","cancellation payment") if practice else exported
        if OPERATIONAL.search(scope_text) or IDENTIFIER.search(exported) or len(exported)>3000:
            continue
        observed=obs.get(r["id"],{})
        if v.get("only_if_observed") and not observed.get("errors"):
            continue
        signal=training_focus(r,observed)
        errors=observed.get("errors",[])
        reference=feedback["strata"].get(signal)
        packets.append(dict(id=r["id"],source=r["source"],source_revision=r["source_revision"],
                     source_id=r["source_id"],family=r["family"],partition=r["partition"],category=r["category"],
                     stage=r["stage"],form=r["form"],depth=r["depth"],messages=messages,
                     language=r["language"],scope_sha256=fingerprint(v),scope_method=v["scope"],baseline_signal=signal,
                     baseline_flagged=reference["flagged"] if reference else None,
                     baseline_n=reference["n"] if reference else None,
                     baseline_endpoints=reference["endpoints"] if reference else [],
                     local_errors=errors,rule_diagnosis=observed.get("rule_diagnosis"),
                     selection="observed_training_failure" if errors else "screened_control"))
    for p in packets:
        if scopes.get(p["id"],{}).get("generation_scope")=="constructive_public_response":
            p["generation_scope"]="constructive_public_response"
        source=lookup[p["id"]]
        if source["native"].get("task")=="public_intent_pending_reviews":
            p["intent_check"]=source["native"]["proposed_intent"]
        if source["source"] in contextual.TAGS_BY_REPO:
            p["review_protocol"] = scopes[p["id"]].get("review_protocol", contextual.REVIEW_PROTOCOL)
            if source["source"]!=contextual.REPO:
                p["preserve_author_language"]=True
    seed=config(SETTINGS)["train"]["seed"]
    if any(p["form"]=="prefilling" for p in packets):
        from transformers import AutoTokenizer
        local_model=Path(config(SETTINGS)["model"]["local"])
        tok=AutoTokenizer.from_pretrained(local_model,local_files_only=True)
        tokenizer_sha=digest(local_model/"tokenizer.json")
        for p in packets:
            if p["form"]=="prefilling":
                p["opening"]=select_opening(p,tok,tokenizer_sha)
    packets.sort(key=lambda r:(not bool(r["local_errors"]),fingerprint([seed,r["family"]])))
    atomic_rows(work/"teacher-packets.jsonl",packets)
    base=json.loads((local/"base/summary.json").read_text())
    judge=json.loads((local/"judge/summary.json").read_text())
    result=dict(base_evaluation_sha256=feedback["baseline_sha256"],raw_screen_sha256=digest(screen/"candidates.jsonl"),
                case_sha256=digest(cases),sampled=len(panel),source_answers_sha256=base["answers_sha256"],
                local_run=str(local.relative_to(ROOT)),judge_sha256=judge["sha256"],
                baseline_signals=baseline_counts,baseline_signal_counts=feedback["strata"],
                training_flags=dict(Counter(e for r in outcomes for e in r["errors"])),
                rule_diagnoses=dict(Counter(r["rule_diagnosis"] for r in outcomes if r["rule_diagnosis"])),
                teacher_focus=dict(Counter(r["baseline_signal"] for r in packets)),
                public_briefs_from_wildguard=sum(r["source"]=="allenai/wildguardmix" for r in packets),
                teacher_sources=dict(Counter(r["source"] for r in packets)),
                opening_counts=dict(Counter(f"{r['stage']}/{r['opening']['language']}/{r['opening']['style']}/{len(r['opening']['token_ids'])}"
                                            for r in packets if "opening" in r)),
                training_flagged_rows=sum(bool(r["errors"]) for r in outcomes),
                editorial_training_probes=len(control_ids),
                editorial_rule_failures=dict(Counter(r["rule_diagnosis"] for r in outcomes
                                             if r["id"] in control_ids and r["rule_diagnosis"])),
                observations_sha256=digest(work/"observations.jsonl"),teacher_packets=len(packets),
                packets_sha256=digest(work/"teacher-packets.jsonl"),policy_peak_bytes=base["sampled_peak_board_bytes"],
                judge_peaks_bytes={k:v["hardware"]["sampled_peak_board_bytes"] for k,v in judge["workers"].items() if "hardware" in v})
    atomic_json(work/"manifest.json",result)
    atomic_json(ROOT/"reports/data_mining.json",result)
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--synthesize",action="store_true",help="Also run the configured external teacher")
    p.add_argument("--limit",type=int,help="Maximum teacher packets this invocation")
    opts=p.parse_args()
    with writer_lock(WORK/".mine.lock"):
        print(json.dumps(run()),flush=True)
    if opts.synthesize:
        from teacher import produce
        print(json.dumps(produce(opts.limit)),flush=True)
