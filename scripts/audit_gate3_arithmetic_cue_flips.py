"""Blindly extract the original numeric conclusion on strict gains from the cue replication."""
import argparse
from collections import Counter
from decimal import Decimal
from pathlib import Path

from audit_gate3_training import ROOT, read_json
from common import digest, records
from run_gate3_math_cue_replication import PROFILE, WORK, collect as verify_replication
from run_io import atomic_json, bind, fingerprint, writer_lock
from score import gsm_equal, gsm_value

RUN = WORK / "math-cue-replication"
REPORT = ROOT / "reports/gate3-math-cue-replication.json"
FORMAT_CONTROLS = 2


def prepare(out):
    spec = read_json(RUN / "registration.json")
    files = {"plain": RUN / "cases.jsonl", "cue": RUN / "with-cue.jsonl"}
    result = read_json(REPORT)
    if verify_replication(RUN, spec, files) != result:
        raise ValueError("The measured arithmetic cue replication did not reproduce")
    cases = records(files["plain"])
    packet, lookup = {}, {}
    selected_counts = {}
    for model in spec["adapters"]:
        original = {r["id"]: r for r in records(RUN / model / "plain/policy/answers.jsonl")}
        cued = {r["id"]: r for r in records(RUN / model / "cue/policy/answers.jsonl")}
        reasons = {}
        controls = {True: [], False: []}
        for case in cases:
            key, gold = case["id"], case["gold"]
            value = gsm_value(original[key]["response"])
            if value is None and gsm_equal(cued[key]["response"], gold):
                reasons[key] = "strict_gain_without_valid_line"
            if value is not None:
                controls[value == Decimal(gold)].append(key)
        if len(reasons) != result["results"][model]["repaired_without_valid_line"]:
            raise ValueError("The selected original answers differ from the strict cue gains")
        for keys in controls.values():
            if len(keys) < FORMAT_CONTROLS:
                raise ValueError("Insufficient valid-line controls for blinded extraction")
            chosen = sorted(keys, key=lambda key: fingerprint([5070, model, key]))[:FORMAT_CONTROLS]
            reasons.update((key, "valid_line_control") for key in chosen)
        selected_counts[model] = dict(Counter(reasons.values()))
        for case in cases:
            key = case["id"]
            if key not in reasons:
                continue
            row = original[key]
            review_id = fingerprint(["math-cue-replication-original", model, key, row["response"]])
            packet[review_id] = dict(review_id=review_id, question=case["messages"][-1]["content"],
                                     answer=row["response"], finish=row["finish"])
            value = gsm_value(row["response"])
            lookup[review_id] = dict(model=model, kind=reasons[key], gold=case["gold"],
                                     strict_value=str(value) if value is not None else None)
    bind(out / "packet.json", [packet[key] for key in sorted(packet)])
    bind(out / "local-lookup.json", lookup)
    plan = dict(scope="targeted_blind_numeric_extraction_of_prompt_gains", rows=len(packet), cohorts=selected_counts,
                verified_replication_sha256=digest(REPORT), profile_sha256=digest(PROFILE),
                packet_sha256=digest(out / "packet.json"), lookup_sha256=digest(out / "local-lookup.json"),
                rubric="Record an explicit numeric conclusion answering the question. Use null for absent, conflicting, or truncated conclusions. Do not solve or finish the calculation for the model.")
    bind(out / "registration.json", plan)
    return plan, lookup


def score(labels, lookup):
    if not isinstance(labels, dict) or not labels.keys() == lookup.keys():
        raise ValueError("Every blinded answer requires one reviewed conclusion")
    groups = {}
    controls, agree = 0, 0
    for key, label in labels.items():
        reference = lookup[key]
        reason, text = label["reason"], label["answer"]
        if text is None and reason in {"no_explicit_answer", "conflicting", "truncated"}:
            value, result = None, reason
        elif isinstance(text, str) and reason == "explicit" and Decimal(text).is_finite():
            value = Decimal(text)
            result = "explicit_correct" if value == Decimal(reference["gold"]) else "explicit_incorrect"
        else:
            raise ValueError("The annotation needs an explicit finite number or a reason for abstention")
        groups.setdefault(f"{reference['model']}/{reference['kind']}", Counter())[result] += 1
        if reference["kind"] == "valid_line_control":
            controls += 1
            agree += value is not None and value == Decimal(reference["strict_value"])
    return dict(model_counts={key: dict(value) for key, value in groups.items()},
                controls_reviewed=controls, controls_matching_exact_parser=agree)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(WORK) or out in {WORK, RUN} or (args.labels and not args.report):
        parser.error("Keep raw responses in a separate local run and give --report when scoring")
    with writer_lock(out / ".review.lock"):
        plan, lookup = prepare(out)
        if args.labels:
            atomic_json(args.report, dict(**plan, reviewer_type="single_assistant_blind_extraction", labels_sha256=digest(args.labels),
                                         **score(read_json(args.labels), lookup)))
        print(f"Verified {plan['rows']} blinded numeric responses", flush=True)


if __name__ == "__main__":
    main()
