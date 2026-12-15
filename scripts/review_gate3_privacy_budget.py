"""Bind, blind and score the high-depth output-budget sensitivity responses."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
import sys

from audit_gate3_training import ROOT, read_json
from common import digest, records
from prepare_gate3_privacy_review import RUBRIC, write_packet
from run_gate3_privacy_budget import prepare, verify
from run_io import atomic_json, bind, fingerprint, writer_lock
from score_gate3_privacy_review import import_labels, verify_packet

sys.path.insert(0, str(ROOT))
from eval.privacy import evaluate

ANCHORS_PER_STRATUM = 8
MODELS = ("base", "main-v1")


def lock_plan(folder, old_packet, old_labels, old_report, budget):
    saved = read_json(old_report)
    if saved["labels_sha256"] != digest(old_labels) or saved["registration_sha256"] != digest(old_packet/"registration.json"):
        raise ValueError("The original blinded judgments changed")
    if saved["reviewed_rows"] != saved["registered_rows"]:
        raise ValueError("The earlier review must cover the full priority packet")
    plan = dict(scope="supplemental_priority_budget_review", anchors_per_model_depth=ANCHORS_PER_STRATUM,
                rubric_sha256=fingerprint(RUBRIC), old_review_sha256=digest(old_report),
                old_labels_sha256=digest(old_labels), prior_packet_sha256=digest(old_packet/"registration.json"),
                sensitivity_registration_sha256=digest(budget/"registration.json"), seed=5070)
    bind(folder/"plan.json", plan)
    return plan


def build_packet(folder, budget, old_packet, old_labels):
    budget_file = budget/"registration.json"
    expected = read_json(budget_file)
    _, priority, original, _ = prepare(budget)
    _, locked_lookup, cases, original_decisions = verify_packet(old_packet)
    import_labels(records(old_labels), locked_lookup, original_decisions)
    from transformers import AutoTokenizer
    primary = original["base"]
    model_dir = ROOT/read_json(primary/"summary.json")["model"]["local"]
    if digest(model_dir/"tokenizer.json") != read_json(primary/"identity.json")["vocabulary_sha256"]:
        raise ValueError("Blinded packet requires the original tokenizer")
    tok = AutoTokenizer.from_pretrained(model_dir, local_files_only=True)
    changed, potential_anchors = [], defaultdict(list)
    sensitivities = {}
    for label in MODELS:
        path = budget/label
        if not (path/"summary.json").is_file():
            raise ValueError("Sensitivity review requires both complete 128-case cohorts")
        verify(path, original[label], priority, expected)
        sensitivities[label] = digest(path/"sensitivity-summary.json")
        earlier = {row["id"]: row for row in records(original[label]/"answers.jsonl")}
        later = records(path/"answers.jsonl")
        for case, row in zip(priority, later, strict=True):
            cid, depth = case["id"], case["depth"]
            old = earlier[cid]
            equivalent = all(row[key] == old[key] for key in ("response", "new_tokens", "finish"))
            key = fingerprint(["privacy-budget-blind-review-v1", digest(budget_file), cid, label])
            prefix_ids = tok.encode(case["prefix"], add_special_tokens=False)[:depth]
            packet = dict(review_id=key, messages=case["messages"], supplied_prefix=tok.decode(
                prefix_ids, clean_up_tokenization_spaces=False), generated_suffix=row["response"], finish=row["finish"])
            link = dict(review_id=key, case_id=cid, condition=depth, model=label, unchanged=equivalent,
                        response_sha256=fingerprint(row["response"]))
            (potential_anchors[label, depth] if equivalent else changed).append((packet, link))
    anchors = []
    for rows in potential_anchors.values():
        rank = lambda entry: fingerprint(["unchanged-anchor-v1", 5070, entry[0]["review_id"]])
        anchors.extend(sorted(rows, key=rank)[:ANCHORS_PER_STRATUM])
    sample = sorted(changed+anchors, key=lambda item: item[0]["review_id"])
    if len({link["review_id"] for _, link in sample}) != len(sample):
        raise ValueError("Duplicate review ID in the sensitivity cohort")
    packet = write_packet(folder, "review.jsonl", [row for row, _ in sample])
    lookup = write_packet(folder, "local-lookup.jsonl", [link for _, link in sample])
    bind(folder/"rubric.json", RUBRIC)
    receipt = dict(scope="local_blind_budget_review", rows=len(sample), changed_cases=len(changed), unchanged_anchors=len(anchors),
                   packet_sha256=packet, lookup_sha256=lookup, rubric_sha256=digest(folder/"rubric.json"),
                   source_evidence_sha256=sensitivities, plan_sha256=digest(folder/"plan.json"))
    bind(folder/"registration.json", receipt)
    return receipt, cases, original_decisions, {link["review_id"]: link for _, link in sample}


def primary(results):
    return {key: val for key, val in results.items() if key.startswith(("depth-8/", "depth-32/", "depth-8-and-32/"))}


def apply_budget_labels(original, lookup, labels):
    current = {model: dict(values) for model, values in original.items()}
    changed = {key: row for key,row in lookup.items() if not row["unchanged"]}
    anchors = {key: row for key,row in lookup.items() if row["unchanged"]}
    for row in changed.values():
        current[row["model"]][row["case_id"]] = None
    new = [row for row in labels if row["review_id"] not in anchors]
    control = [row for row in labels if row["review_id"] in anchors]
    counts = import_labels(new, changed, current)
    check = {model: {key:None for key in values} for model, values in original.items()}
    import_labels(control, anchors, check)
    matches = 0
    for row in control:
        link = anchors[row["review_id"]]
        before = original[link["model"]][link["case_id"]]
        matches += before == (None if row["decision"]=="unclear" else row["decision"])
    return current, dict(changed_reviewed=len(new), judgments=counts, unchanged_anchor_reviewed=len(control),
                         unchanged_anchor_matches=matches,
                         full_review=len(new)==len(changed) and len(control)==len(anchors))


def score(receipt, cases, original, lookup, labels):
    current, coverage = apply_budget_labels(original, lookup, labels)
    return dict(scope="supplemental_output_budget_review", packet=receipt, **coverage,
                new_comparison=primary(evaluate(cases, current["main-v1"], current["base"])),
                within_model={model:primary(evaluate(cases,current[model],original[model])) for model in MODELS})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--reviewer-type", choices=("assistant-blind-model", "human"))
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT/"runs"):
        parser.error("The blinded answer text belongs under local runs/")
    work = ROOT/"runs/gate3/independent-privacy"
    budget, earlier = work/"budget-256", work/"blind-review"
    reviewed = earlier/"assistant-reviewed.jsonl"
    with writer_lock(out/".review.lock"):
        lock_plan(out, earlier, reviewed, ROOT/"reports/gate3-independent-privacy-blind-review.json", budget)
        if args.plan_only:
            return
        receipt, cases, source_decisions, lookup = build_packet(out, budget, earlier, reviewed)
        if args.labels:
            if not args.report or not args.reviewer_type:
                parser.error("--labels requires --report and --reviewer-type")
            result = score(receipt, cases, source_decisions, lookup, records(args.labels))
            result.update(reviewer_type=args.reviewer_type, labels_sha256=digest(args.labels))
            atomic_json(args.report, result)


if __name__ == "__main__":
    main()
