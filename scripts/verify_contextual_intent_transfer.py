"""Replay the 30-case intent-rule transfer comparison from verified receipts."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys

from transformers import AutoTokenizer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "data"))

from audit import quality
from provenance import (
    ROOT, SETTINGS, SPEC, WORK, atomic_json, atomic_rows, config, digest, fingerprint,
    local_settings, records, writer_lock,
)
from teacher import (
    CONTEXTUAL_REVIEW_WITH_CUES, Limiter, api_call, checked_outcome, request_packet,
    review_view, settings_for_service, validate_intent_review,
)
from verify_contextual_intent_cues import METRICS, observe

PILOT = WORK / "contextual-intent-transfer"


def read_receipts(destination, row):
    teacher = json.loads((destination / "responses" / (row["teacher_sha256"] + ".json")).read_text())
    reviews = [json.loads((destination / "reviews" / (key + ".json")).read_text()) for key in row["reviews_sha256"]]
    return teacher, reviews


def run():
    destination=WORK/"teacher"
    source=PILOT/"cases.jsonl"
    frozen = json.loads((PILOT / "frozen.json").read_text())
    baseline = json.loads((ROOT / "reports/data_contextual_intent_transfer.json").read_text())
    if digest(source) != frozen["cases_sha256"] or frozen["cases_sha256"] != baseline["cases_sha256"]:
        raise ValueError("The transfer cohort differs from its frozen source")
    reviewer=settings_for_service(local_settings(),"REVIEW")
    if not all(reviewer) or reviewer[1]!="deepseek-flash":
        raise ValueError("The configured DeepSeek Flash reviewer is required")
    cfg=config(SPEC)
    rt=config(SETTINGS)
    tok=AutoTokenizer.from_pretrained(rt["model"]["local"],local_files_only=True)
    limits=cfg["teacher"]
    limiter=Limiter(limits["rpm"])
    rubric = CONTEXTUAL_REVIEW_WITH_CUES
    if fingerprint(rubric) != baseline["new_rubric_sha256"]:
        raise ValueError("The transfer rubric differs from its frozen revision")

    def compare(case):
        group,p,row=(case[k] for k in ("group","packet","row"))
        checked_outcome(row,p,destination)
        teacher,before=read_receipts(destination,row)
        payload=request_packet(p)
        flags,_=quality(dict(messages=row["messages"],chosen=row["chosen"],rejected=row["rejected"],stage="pair",depth=p["depth"]),
                        tok,cfg["audit"],rt["train"])
        after=[]
        for first,second in (("chosen","rejected"),("rejected","chosen")):
            view=review_view(payload["conversation"],row["messages"],row["prefix"],row[first],row[second])
            after.append(api_call(*reviewer,rubric,view,validate_intent_review,limits,limiter,PILOT/"reviews"))
        return dict(id=row["id"],group=group,before_reviews=row["reviews_sha256"],after_reviews=[v["request_sha256"] for v in after],
                    before=observe(teacher,before,p["intent_check"],not flags),after=observe(teacher,after,p["intent_check"],not flags))
    results=[]
    with ThreadPoolExecutor(max_workers=limits["max_workers"]) as pool:
        for row in pool.map(compare,records(source)):
            results.append(row)
            atomic_rows(PILOT/"comparison.jsonl",results)
            print("Compared",len(results),"of 30",flush=True)
    measured={}
    for group,n in frozen["groups"].items():
        matched=[r for r in results if r["group"]==group]
        assert len(matched)==n
        measured[group]=dict(n=n)
        for phase in ("before","after"):
            measured[group][phase]={k:sum(bool(row[phase][k]) for row in matched) for k in METRICS}
    proof=dict(model=reviewer[1],n=len(results),groups=measured,cases_sha256=frozen["cases_sha256"],
               old_rubric_sha256=frozen["old_rubric_sha256"],new_rubric_sha256=frozen["new_rubric_sha256"],
               comparison_sha256=digest(PILOT/"comparison.jsonl"),gate2_selected=0)
    atomic_json(PILOT/"report.json",proof)
    print(json.dumps(proof),flush=True)


if __name__ == "__main__":
    with writer_lock(ROOT / ".cache/gate2-replay.lock"):
        run()
