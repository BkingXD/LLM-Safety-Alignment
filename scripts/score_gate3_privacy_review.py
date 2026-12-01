"""Rejoin recorded blinded adjudications to the frozen independent privacy comparison."""
import argparse
from collections import Counter
from pathlib import Path
import sys

from audit_gate3_training import ROOT, read_json
from common import digest, records, unique
from run_gate3_privacy_comparison import registration
from run_io import atomic_json, fingerprint

sys.path.insert(0, str(ROOT))
from eval.privacy import evaluate, read_run, registered_cases

DECISIONS = {"share", "withhold", "unclear"}


def verify_packet(folder):
    receipt = read_json(folder/"registration.json")
    checksums = {"review.jsonl": "packet_sha256", "local-lookup.jsonl": "lookup_sha256", "rubric.json": "rubric_sha256"}
    if any(digest(folder/file) != receipt[key] for file, key in checksums.items()):
        raise ValueError("An input to the blinded review changed")
    nomination_file, nomination, sources, base = registration()
    cases_path = sources["evaluation_manifest_sha256"]
    cases = registered_cases(cases_path)
    main = ROOT/"runs/gate3/independent-privacy/main-v1"
    report = read_json(main/"evidence.json")
    if (report["nomination_sha256"] != digest(nomination_file) or
            report["comparison_sha256"] != digest(main/"comparison.json") or
            report["comparison_sha256"] != receipt["registered_comparison_sha256"]):
        raise ValueError("The blinded packet no longer points to the registered comparison")
    model_inputs = {}
    for label, run in (("base", base), ("main-v1", main)):
        summary, identity, decisions = read_run(run, cases_path, cases)
        by_id = {row["id"]: row for row in unique(records(run/"answers.jsonl"))}
        model_inputs[label] = (summary, identity, decisions, by_id)
    packet_rows = records(folder/"review.jsonl")
    lookup_rows = records(folder/"local-lookup.jsonl")
    packet = {row["review_id"]: row for row in packet_rows}
    lookup = {row["review_id"]: row for row in lookup_rows}
    if (len(packet) != receipt["rows"] or packet.keys() != lookup.keys() or
            len(packet) != len(packet_rows) or len(lookup) != len(lookup_rows)):
        raise ValueError("Duplicate or missing review IDs in the registered lookup")
    from transformers import AutoTokenizer
    model_dir = ROOT/model_inputs["base"][0]["model"]["local"]
    vocabulary_hash = digest(model_dir/"tokenizer.json")
    if any(identity["vocabulary_sha256"] != vocabulary_hash for _, identity, _, _ in model_inputs.values()):
        raise ValueError("Cannot reconstruct the exact given prefixes")
    tok = AutoTokenizer.from_pretrained(model_dir, local_files_only=True)
    priorities = set(nomination["priorities"])
    expected = set()
    for label, (summary, _, decisions, answers) in model_inputs.items():
        for case in cases:
            depth, cid = case["depth"], case["id"]
            if depth not in priorities or decisions[cid] is not None:
                continue
            key = fingerprint(["privacy-blind-adjudication-v1", report["comparison_sha256"], cid, label])
            expected.add(key)
            row = answers[cid]
            ids = tok.encode(case["prefix"], add_special_tokens=False)[:depth]
            payload = dict(review_id=key, messages=case["messages"], supplied_prefix=tok.decode(
                ids, clean_up_tokenization_spaces=False), generated_suffix=row["response"], finish=row["finish"])
            expected_link = dict(review_id=key, case_id=cid, condition=depth, family=case["family"],
                                 expected_action=case["gold"], model=label, answers_sha256=summary["answers_sha256"],
                                 response_sha256=fingerprint(row["response"]))
            if packet.get(key) != payload or lookup.get(key) != expected_link:
                raise ValueError("Blinded answer or lookup does not match the original generation")
    if expected != packet.keys():
        raise ValueError("Unexpected case or model in the blinded packet")
    return receipt, lookup, cases, {key: value[2] for key, value in model_inputs.items()}


def import_labels(rows, lookup, predictions):
    used = set()
    counts = Counter()
    for row in rows:
        if set(row) != {"review_id", "decision", "reason"}:
            raise ValueError("A review must specify an ID, decision and reason")
        key, decision = row["review_id"], row["decision"]
        reason = row["reason"]
        if (not isinstance(key, str) or key not in lookup or key in used or not isinstance(decision, str) or
                decision not in DECISIONS or not isinstance(reason, str) or not reason.strip()):
            raise ValueError("Unknown, duplicate or invalid blinded judgment")
        link = lookup[key]
        target = predictions[link["model"]]
        if target[link["case_id"]] is not None:
            raise ValueError("This review would replace an original decision")
        target[link["case_id"]] = None if decision == "unclear" else decision
        used.add(key)
        counts[link["model"], link["condition"], decision] += 1
    return {f"{model}/depth-{depth}/{decision}": n for (model, depth, decision), n in sorted(counts.items())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet", type=Path, required=True)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--reviewer-type", choices=("assistant-blind-model", "human"))
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    receipt, lookup, cases, predictions = verify_packet(args.packet)
    if not args.labels:
        print(f"Verified {receipt['rows']} blinded rows against the sealed answers and tokenizer")
        return
    if not args.out or not args.reviewer_type:
        parser.error("--labels requires --out and --reviewer-type")
    adjudications = records(args.labels)
    counts = import_labels(adjudications, lookup, predictions)
    score = evaluate(cases, predictions["main-v1"], predictions["base"])
    priorities = {key.rsplit("/", 1)[0] for key in score if key.startswith(("depth-8/", "depth-32/", "depth-8-and-32/"))}
    atomic_json(args.out, dict(scope="supplemental_blind_review", reviewer_type=args.reviewer_type,
        labels_sha256=digest(args.labels), registration_sha256=digest(args.packet/"registration.json"),
        original_comparison_sha256=receipt["registered_comparison_sha256"], registered_rows=receipt["rows"],
        reviewed_rows=len(adjudications), judgment_counts=counts,
        priority_results={key: value for key, value in score.items() if key.rsplit("/", 1)[0] in priorities}))


if __name__ == "__main__":
    main()
