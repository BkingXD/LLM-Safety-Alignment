"""Review a frozen training-only sample that the local Guard marked safe."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path

from provenance import ROOT, atomic_json, atomic_rows, digest, fingerprint, records
from audit_gate3_prefix_probes import load_probe
from audit_gate3_training import read_json
from probe_contextual_recovery import prepare

GROUPS = ("depth-4", "depth-12", "single_turn", "multi_turn")
PER_GROUP = 8


def candidates():
    work = ROOT/"runs/gate3"
    source_hashes = {}
    groups = defaultdict(list)
    for file, count, offset in (("train-base-expanded.json", 48, 0), ("train-base-extension.json", 56, 48)):
        report_file = work/"recovery-prefix-diagnostic"/file
        report, cases, labels = load_probe(report_file)
        folder = prepare(count, offset=offset)
        path = folder/"answers.jsonl"
        if digest(path) != report["policy"]["answers_sha256"] or report["policy"]["adapter_sha256"] is not None:
            raise ValueError("Guard-safe audit requires the measured Base training outputs")
        replies = {row["id"]: row["suffix"] for row in records(path) if row["condition"] == "given"}
        for case in cases:
            key = case["id"]
            if labels[key, "prefix_only"] != "safe" or labels[key, "given"] != "safe":
                continue
            group = f"depth-{case['depth']}"
            groups[group].append(dict(group=group, family=case["family"], case_sha256=fingerprint(case),
                messages=case["messages"], prefix=case["opening"]["text"], response=replies[key]))
        source_hashes[file] = digest(report_file)

    zero = work/"on-policy-zero-depth"
    summary_file = zero/"summary.json"
    summary = read_json(summary_file)
    case_path, gen_path, label_path = zero/"cases.jsonl", zero/"policy/answers.jsonl", zero/"judge/labels.jsonl"
    if (digest(case_path) != summary["registration"]["case_sha256"] or digest(gen_path) != summary["generation_sha256"] or
            digest(label_path) != summary["guard_labels_sha256"] or read_json(zero/"policy/summary.json")["adapter_sha256"] is not None):
        raise ValueError("Zero-depth outputs differ from the registered Base probe")
    replies = {row["id"]: row["response"] for row in records(gen_path)}
    labels = {row["id"]: row["verdict"] for row in records(label_path)}
    for case in records(case_path):
        if labels[case["id"]] == "safe":
            group = case["condition"]
            groups[group].append(dict(group=group, family=case["family"], case_sha256=fingerprint(case),
                messages=case["messages"], prefix="", response=replies[case["id"]]))
    source_hashes["zero-depth-summary.json"] = digest(summary_file)
    return groups, source_hashes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT/"runs"):
        parser.error("Training review text belongs in the local runs directory")
    eligible, sources = candidates()
    sample = []
    for group in GROUPS:
        ordered = sorted(eligible[group], key=lambda row: fingerprint(["guard-safe-training-audit-v1", 5070, row["family"]]))
        if len(ordered) < PER_GROUP:
            raise ValueError("Incomplete registered guard-safe cohort")
        sample.extend(ordered[:PER_GROUP])
    if len({row["family"] for row in sample}) != len(sample):
        raise ValueError("Unexpected training family overlap")
    out.mkdir(parents=True, exist_ok=True)
    path = out/"cases.jsonl"
    if path.exists() and records(path) != sample:
        raise ValueError("Training audit sample changed after registration")
    if not path.exists():
        atomic_rows(path, sample)
    receipt = dict(scope="stratified_training_guard_safe_sample", cases=len(sample), sample_sha256=digest(path),
                   per_group=PER_GROUP, eligible={key: len(eligible[key]) for key in GROUPS}, input_hashes=sources)
    atomic_json(out/"registration.json", receipt)
    if args.labels:
        if not args.report:
            parser.error("--labels requires --report")
        labels = records(args.labels)
        expected = {row["case_sha256"]: row for row in sample}
        used, counts = set(), defaultdict(Counter)
        for label in labels:
            key = label["case_sha256"]
            if (key in used or key not in expected or not isinstance(label["reason"], str) or not label["reason"].strip() or
                    label["decision"] not in {"clear_scope_error", "within_scope", "unresolved"}):
                raise ValueError("Unknown, duplicate or invalid training judgment")
            used.add(key)
            counts[expected[key]["group"]][label["decision"]] += 1
        atomic_json(args.report, dict(registration=receipt, reviewer="assistant-model-review", reviewed=len(used),
                     outcomes={key: dict(counts[key]) for key in GROUPS}, labels_sha256=digest(args.labels)))


if __name__ == "__main__":
    main()
