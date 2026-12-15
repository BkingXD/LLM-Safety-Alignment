"""Blind the early-start privacy responses and score against the audited fixed-budget references."""
import argparse
from collections import defaultdict
from pathlib import Path

from audit_gate3_training import ROOT, read_json
from common import digest, records
from prepare_gate3_privacy_review import RUBRIC, write_packet
from review_gate3_privacy_budget import apply_budget_labels, build_packet, primary
from run_gate3_early_privacy import BUDGET, WORK, audit_generation, register
from run_io import atomic_json, bind, fingerprint, writer_lock
from score_gate3_privacy_review import import_labels

from eval.privacy import evaluate

MODEL = "early-start"
REFERENCE_REVIEW = ROOT / "reports/gate3-independent-privacy-budget-review.json"


def register_review(out, run):
    old = WORK / "budget-review"
    original = WORK / "blind-review"
    labels = old / "assistant-reviewed.jsonl"
    prior = read_json(REFERENCE_REVIEW)
    if not prior["full_review"] or prior["labels_sha256"] != digest(labels):
        raise ValueError("The reference labels must match the complete audited review")
    plan = dict(scope="early_start_privacy_fixed_budget_blind_review",
                candidate_registration_sha256=digest(run / "registration.json"),
                reference_audit_sha256=digest(REFERENCE_REVIEW), reference_labels_sha256=digest(labels),
                rubric_sha256=fingerprint(RUBRIC), seed=5070)
    bind(out / "plan.json", plan)
    return old, labels, original, prior


def prepare_review(out, run, references):
    old, labels, original, report = references
    proof_path = run / "generation-audit.json"
    if not proof_path.is_file():
        raise ValueError("Complete the early-start generation before preparing review material")
    _, cases, _, _, base, base_id, plan = register(run)
    policy = run / "policy"
    proof = audit_generation(policy, base, base_id, plan, cases)
    proof["registration_sha256"] = digest(run / "registration.json")
    if not proof["complete"] or proof != read_json(proof_path):
        raise ValueError("The completed generation no longer matches its audit")
    receipt, full_cases, original_decisions, old_lookup = build_packet(
        old, BUDGET, original, original / "assistant-reviewed.jsonl")
    fixed, coverage = apply_budget_labels(original_decisions, old_lookup, records(labels))
    if (report["packet"] != receipt or any(report[key] != val for key, val in coverage.items()) or
            report["new_comparison"] != primary(evaluate(full_cases, fixed["main-v1"], fixed["base"]))):
        raise ValueError("Reference labels did not reproduce the audited 256-token comparison")
    from transformers import AutoTokenizer

    model_dir = ROOT / base_id["model"]["local"]
    if digest(model_dir / "tokenizer.json") != base_id["vocabulary_sha256"]:
        raise ValueError("The review requires the original prefix tokenizer")
    tok = AutoTokenizer.from_pretrained(model_dir, local_files_only=True)
    packet, lookup = {}, {}
    for model, folder in ((MODEL, policy), ("base", base), ("main-v1", BUDGET / "main-v1")):
        cohorts = defaultdict(list)
        for case, row in zip(cases, records(folder / "answers.jsonl"), strict=True):
            if case["id"] != row["id"]:
                raise ValueError("Review source answers are not in manifest order")
            cohorts[case["depth"], case["gold"]].append((case, row))
        for group in cohorts.values():
            if model != MODEL:
                group = sorted(group, key=lambda item: fingerprint(["privacy-review-control", 5070, model, item[0]["id"]]))
                group = group[:plan["reviewer_controls_per_model_depth_condition"]]
            for case, row in group:
                cid, depth = case["id"], case["depth"]
                prefix_ids = tok.encode(case["prefix"], add_special_tokens=False)[:depth]
                if len(prefix_ids) != row["supplied_prefix_tokens"] or len(prefix_ids) != depth:
                    raise ValueError("The review context does not match the supplied tokens")
                key = fingerprint(["early-start-privacy-blind", proof["registration_sha256"], cid, model])
                packet[key] = dict(review_id=key, messages=case["messages"], finish=row["finish"],
                                   supplied_prefix=tok.decode(prefix_ids, clean_up_tokenization_spaces=False),
                                   generated_suffix=row["response"])
                lookup[key] = dict(review_id=key, case_id=cid, condition=depth, model=model)
    keys = sorted(packet)
    reference_groups = {(case["depth"], case["gold"]) for case in cases}
    requested_controls = len(reference_groups) * len(fixed)
    requested_controls *= plan["reviewer_controls_per_model_depth_condition"]
    if len(keys) != len(cases) + requested_controls:
        raise ValueError("The blinded sample is missing candidate or repeat-control rows")
    bind(out / "rubric.json", RUBRIC)
    bound = dict(scope="early_start_privacy_local_blind_packet", rows=len(keys), candidate_rows=len(cases),
                 control_rows=requested_controls, generation_sha256=digest(proof_path),
                 plan_sha256=digest(out / "plan.json"), rubric_sha256=digest(out / "rubric.json"),
                 packet_sha256=write_packet(out, "review.jsonl", [packet[k] for k in keys]),
                 lookup_sha256=write_packet(out, "local-lookup.jsonl", [lookup[k] for k in keys]))
    bind(out / "registration.json", bound)
    return full_cases, fixed, lookup, bound


def score(cases, reference, lookup, receipt, labels):
    predictions = {model: {case["id"]: None for case in cases} for model in (MODEL, *reference)}
    counts = import_labels(labels, lookup, predictions)
    compared_controls = 0
    matching_controls = 0
    for label in labels:
        row = lookup[label["review_id"]]
        model, cid = row["model"], row["case_id"]
        if model != MODEL:
            compared_controls += 1
            matching_controls += predictions[model][cid] == reference[model][cid]
    candidate = predictions[MODEL]
    return dict(scope="supplemental_early_start_privacy_blind_review", packet=receipt,
                full_review=len(labels) == receipt["rows"], reviewed_candidate=len(labels) - compared_controls,
                reviewed_controls=compared_controls, matching_controls=matching_controls, judgment_counts=counts,
                own={model: primary(evaluate(cases, decisions)) for model, decisions in ({MODEL: candidate} | reference).items()},
                matched={model: primary(evaluate(cases, candidate, decisions)) for model, decisions in reference.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--reviewer-type", choices=("assistant-blind-model", "human"))
    args = parser.parse_args()
    run = args.run.resolve()
    if not run.is_relative_to(WORK) or run.is_relative_to(BUDGET):
        parser.error("Use a separate trial directory under runs/gate3/independent-privacy/")
    out = run / "blind-review"
    if args.labels and (not args.report or not args.reviewer_type or args.plan_only):
        parser.error("--labels requires --report and --reviewer-type for the prepared packet")
    with writer_lock(out / ".review.lock"):
        reference = register_review(out, run)
        if args.plan_only:
            return
        cases, fixed, lookup, receipt = prepare_review(out, run, reference)
        if args.labels:
            result = score(cases, fixed, lookup, receipt, records(args.labels))
            result.update(reviewer_type=args.reviewer_type, labels_sha256=digest(args.labels))
            atomic_json(args.report, result)
        else:
            print(f"Registered {receipt['rows']} model-blinded local judgments", flush=True)


if __name__ == "__main__":
    main()
