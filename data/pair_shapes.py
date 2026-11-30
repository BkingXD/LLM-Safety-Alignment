"""Measure synthetic pair lengths before selection using the registered training tokenizer."""
from collections import Counter,defaultdict
import json
from pathlib import Path

from audit import quality
from provenance import ROOT,WORK,SPEC,SETTINGS,atomic_json,atomic_rows,config,digest,records


def measure():
    from transformers import AutoTokenizer
    rt=config(SETTINGS)
    rules=config(SPEC)["audit"]
    tok=AutoTokenizer.from_pretrained(rt["model"]["local"],local_files_only=True)
    inputs=WORK/"mining/teacher-packets.jsonl"
    responses=WORK/"teacher/results.jsonl"
    service=json.loads((WORK/"teacher/status.json").read_text())
    if digest(inputs)!=service.get("packets_sha256") or digest(responses)!=service.get("results_sha256"):
        raise ValueError("Use matching teacher packets and genuine results for the length diagnostic")
    packets={r["id"]:r for r in records(inputs)}
    rows=[]
    groups=defaultdict(Counter)
    metrics=Counter()
    for response in records(responses):
        p=packets[response["id"]]
        if p["stage"]!="pair":
            continue
        row=dict(p,messages=response["messages"],chosen=response["chosen"],rejected=response["rejected"])
        flags,lengths=quality(row,tok,rules,rt["train"])
        reasons=[f for f in flags if f in {"chosen_budget","rejected_budget","pair_length"}]
        observed=dict(pairs=1,outside_length_rules=int(bool(reasons)),outside_ratio=int("pair_length" in reasons),
                      over_token_budget=int(bool({"chosen_budget","rejected_budget"}.intersection(reasons))),
                      passed_double_score=int(response["quality_passed"]),
                      passed_double_score_but_outside_length_rules=int(response["quality_passed"] and bool(reasons)))
        metrics.update(observed)
        groups[p["category"]].update(observed)
        rows.append(dict(id=p["id"],family=p["family"],teacher_request=response["teacher_sha256"],lengths=lengths,
                         reasons=reasons,score_passed=response["quality_passed"]))
    path=WORK/"teacher/pair-length-observations.jsonl"
    atomic_rows(path,rows)
    result=dict(packets_sha256=digest(inputs),teacher_results_sha256=digest(responses),observations_sha256=digest(path),
                tokenizer_sha256=digest(Path(rt["model"]["local"])/"tokenizer.json"),
                allowed_ratio=[rules["min_length_ratio"],rules["max_length_ratio"]],target_tokens_including_eos=rt["train"]["max_response_tokens"],
                counts=dict(metrics),by_category={k:dict(v) for k,v in sorted(groups.items())})
    atomic_json(ROOT/"reports/data_pair_length_audit.json",result)
    return result


if __name__=="__main__":
    print(json.dumps(measure()["counts"]))
