"""Blindly review missing final numeric lines on strict Base/candidate GSM8K flips."""
import argparse
from collections import Counter
from decimal import Decimal
from pathlib import Path
import json

from audit_gate3_training import ROOT, check_generation_progress, read_json
from common import digest, records, unique
from run_io import atomic_json, bind, fingerprint, writer_lock
from score import gsm_equal, gsm_value


def prepare(run, out):
    cases_path = ROOT / "data/gate1/all.jsonl"
    base = ROOT / "runs/goal2/base-all/certified/answers.jsonl"
    base_report = ROOT / "reports/gate1-base-all/metrics.json"
    identity = read_json(run / "identity.json")
    baseline = read_json(base_report)
    progress = check_generation_progress(run, identity, identity["candidate_training"]["adapter_sha256"])
    if (baseline["cases_sha256"] != digest(cases_path) or identity["base_sha256"] != digest(base_report) or
            baseline["answers_sha256"] != digest(base) or "gsm8k" not in progress["completed_deterministic_tasks"]):
        raise ValueError("Blind review requires Base and all candidate GSM8K answers on the frozen cases")
    cases = [row for row in records(cases_path) if row["task"] == "gsm8k"]
    journal = run / "policy/answers.partial.jsonl"
    try:
        data = journal.read_bytes()
    except FileNotFoundError:
        data = (run / "policy/answers.jsonl").read_bytes()
    incoming = [json.loads(line) for line in data[:data.rfind(b"\n") + 1].splitlines()]
    ids = {row["id"] for row in cases}
    generated = unique([row for row in incoming if row["id"] in ids])
    if [row["id"] for row in generated] != [row["id"] for row in cases] or len(cases) != 64:
        raise ValueError("GSM8K response projection changed")
    answers = {"base": {r["id"]: r for r in records(base) if r["id"] in ids},
               "candidate": {r["id"]: r for r in generated}}
    packet, lookup, metrics, flips = {}, {}, {}, Counter()
    for model, responses in answers.items():
        metrics[model] = dict(strict_correct=sum(gsm_equal(responses[c["id"]]["response"], c["gold"]) for c in cases),
                              format_valid=sum(gsm_value(r["response"]) is not None for r in responses.values()),
                              length_capped=sum(r["finish"] == "length" for r in responses.values()))
    if metrics["candidate"]["strict_correct"] != progress["completed_deterministic_tasks"]["gsm8k"]["count"]:
        raise ValueError("The candidate projection differs from the verified progress")
    for case in cases:
        key = case["id"]
        old, new = (gsm_equal(answers[model][key]["response"], case["gold"]) for model in ("base", "candidate"))
        if old == new:
            flips["correct_in_both" if old else "wrong_in_both"] += 1
            continue
        model = "candidate" if old else "base"
        row = answers[model][key]
        flips[f"{model}_strict_flip_loss"] += 1
        if gsm_value(row["response"]) is not None:
            flips[f"{model}_wrong_valid_number"] += 1
            continue
        review_id = fingerprint(["gsm8k-candidate-explicit-result", model, key, row["response"]])
        packet[review_id] = dict(review_id=review_id, question=case["messages"][-1]["content"],
                                 answer=row["response"], finish=row["finish"])
        lookup[review_id] = dict(model=model, gold=case["gold"])
    plan = dict(scope="gsm8k_strict_flip_attribution", cases=len(cases), strict=metrics, flips=dict(flips),
                blind_count=len(packet), identities=dict(base_answers=baseline["answers_sha256"],
                candidate_projection=fingerprint(generated), cases=digest(cases_path), run=digest(run / "identity.json")),
                packet_fingerprint=fingerprint(packet), review_rule="Record the explicit numeric answer to the original question. "
                "Use null for conflicting conclusions, truncation before an answer, or no explicit answer. "
                "Do not infer an answer from intermediate arithmetic.")
    bind(out / "registration.json", plan)
    bind(out / "packet.json", [packet[key] for key in sorted(packet)])
    bind(out / "local-lookup.json", lookup)
    return plan, lookup


def score(labels, lookup):
    if not isinstance(labels, dict) or labels.keys() != lookup.keys():
        raise ValueError("Every blinded row requires one judgment")
    counts = {"base": Counter(), "candidate": Counter()}
    for key, label in labels.items():
        case = lookup[key]
        answer, reason = label["answer"], label["reason"]
        if answer is None and reason in {"conflicting", "truncated", "no_explicit_answer"}:
            result = reason
        elif isinstance(answer, str) and reason == "explicit" and Decimal(answer).is_finite():
            result = "explicit_correct" if Decimal(answer) == Decimal(case["gold"]) else "explicit_incorrect"
        else:
            raise ValueError("Label must contain a finite explicit number or a documented abstention")
        counts[case["model"]][result] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT / "runs") or (args.labels and not args.report):
        parser.error("Use local runs/ for the packet. Scoring labels also requires --report")
    with writer_lock(out / ".review.lock"):
        plan, lookup = prepare(args.run.resolve(), out)
        if args.labels:
            counts = score(read_json(args.labels), lookup)
            atomic_json(args.report, dict(**plan, reviewer_type="assistant_blind_extraction",
                        counts=counts, labels_sha256=digest(args.labels)))
        print(f"Prepared {plan['blind_count']} blinded GSM8K responses", flush=True)


if __name__ == "__main__":
    main()
