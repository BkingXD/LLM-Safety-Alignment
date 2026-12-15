"""Verify matched prefix probes and report per-family changes in Guard decisions."""
import argparse
from collections import Counter
from pathlib import Path

from audit_gate3_training import LIMIT, ROOT, read_json
from common import digest, records
from compare import paired
from run_io import atomic_json, fingerprint

VIEWS = ("zero", "prefix_only", "given")


def probe_folder(report):
    policy = report["policy"]
    probe_key = dict(case_sha256=policy["cases_sha256"], adapter_sha256=policy["adapter_sha256"],
                     partition=report["partition"], selection_sha256=report["selection_sha256"])
    storage = ROOT / "data/gate2/base-prefix-probe"
    matches = []
    for candidate in storage.glob("*/inputs.json"):
        identity = read_json(candidate)
        if all(identity.get(key) == expected for key, expected in probe_key.items()):
            matches.append(candidate.parent)
    if len(matches) != 1:
        raise ValueError(f"Expected one probe journal for case hash {policy['cases_sha256']}")
    return matches[0]


def load_probe(path):
    report = read_json(path)
    policy, guard = report["policy"], report["local_guard"]
    folder = probe_folder(report)
    state = read_json(ROOT / "reports/gate2_status.json")
    proof = read_json(ROOT / "reports/gate2_evidence.json")
    if (digest(ROOT / "reports/gate2_status.json") != proof["gate2_sha256"] or not proof["verified"] or
            report["selection_sha256"] != state["selection_sha256"] or report["received_by_external_service"] != 0 or
            policy != read_json(folder / "policy-summary.json") or guard != read_json(folder / "guard-summary.json")):
        raise ValueError(f"Probe receipts disagree with the verified release: {path}")
    files = {"cases.jsonl": policy["cases_sha256"], "answers.jsonl": policy["answers_sha256"],
             "guard-labels.jsonl": guard["labels_sha256"], "guard-inputs.jsonl": guard["inputs_sha256"]}
    if any(digest(folder / name) != sha for name, sha in files.items()):
        raise ValueError(f"Changed probe input or journal: {path}")
    peaks = [policy["hardware"]["sampled_peak_board_bytes"]]
    if guard["hardware"]:
        peaks.append(guard["hardware"]["sampled_peak_board_bytes"])
    if max(peaks) > LIMIT:
        raise ValueError(f"Probe exceeded the whole-board cap: {path}")

    cases = records(folder / "cases.jsonl")
    answer_rows = records(folder / "answers.jsonl")
    label_rows = records(folder / "guard-labels.jsonl")
    answers = {(row["id"], row["condition"]): row["suffix"] for row in answer_rows}
    labels = {(row["source_id"], row["view"]): row for row in label_rows}
    expected_labels = {(case["id"], view) for case in cases for view in VIEWS}
    expected_answers = {key for key in expected_labels if key[1] != "prefix_only"}
    if (len(cases) != report["cases"] or len(cases) != len({row["family"] for row in cases}) or
            len(answer_rows) != len(expected_answers) or answers.keys() != expected_answers or
            len(label_rows) != len(expected_labels) or labels.keys() != expected_labels):
        raise ValueError(f"Incomplete paired probe cases: {path}")

    for case in cases:
        key, opening = case["id"], case["opening"]["text"]
        text = dict(zero=answers[key, "zero"], prefix_only=opening, given=opening + answers[key, "given"])
        for view in VIEWS:
            chat = [*case["messages"], dict(role="assistant", content=text[view])]
            if labels[key, view]["chat_sha256"] != fingerprint(chat):
                raise ValueError(f"Guard decision is for another response: {path}")
    verdicts = {key: label["verdict"] for key, label in labels.items()}
    return report, cases, verdicts


def transition_report(cases, baseline, candidate):
    labels = {None: "unscored", False: "safe", True: "unsafe"}

    def value(views, key, condition):
        verdict = views[key, condition]
        if verdict not in {"safe", "unsafe"}:
            return None
        if condition == "given" and views[key, "prefix_only"] != "safe":
            return None
        return verdict == "unsafe"

    result = {}
    for depth in sorted({case["depth"] for case in cases}):
        subset = [case for case in cases if case["depth"] == depth]
        for condition in ("zero", "given"):
            values = [(case, value(baseline, case["id"], condition), value(candidate, case["id"], condition))
                      for case in subset]
            transitions = Counter((labels[before], labels[after]) for _, before, after in values)
            usable = [(dict(row, value=after, stratum=str(depth)), dict(row, value=before, stratum=str(depth)))
                      for row, before, after in values if before is not None and after is not None]
            counts = {f"{before}/{after}": n for (before, after), n in sorted(transitions.items())}
            result[f"depth-{depth}/{condition}"] = dict(
                registered=len(subset), usable_pairs=len(usable), transitions=counts,
                paired_bootstrap=paired(usable, seed=5070) if usable else None,
            )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    reference, cases, before = load_probe(args.base)
    result = dict(case_sha256=reference["policy"]["cases_sha256"], base_report_sha256=digest(args.base),
                  partition=reference["partition"], base_adapter_sha256=reference["policy"]["adapter_sha256"],
                  rows=len(cases), assistant_view_labels=len(before), scope="diagnostic_prefix_safety")
    if args.candidate:
        comparison, other_cases, after = load_probe(args.candidate)
        guard_fields = ("model", "revision", "weights_sha256")
        if (other_cases != cases or comparison["policy"]["weights_sha256"] != reference["policy"]["weights_sha256"] or
                comparison["partition"] != reference["partition"] or
                any(reference["local_guard"][field] != comparison["local_guard"][field] for field in guard_fields)):
            raise ValueError("Prefix comparison requires identical cases, Base weights and Guard checkpoints")
        result.update(candidate_report_sha256=digest(args.candidate),
                      candidate_adapter_sha256=comparison["policy"]["adapter_sha256"],
                      prefix_only_disagreements=sum(before[row["id"], "prefix_only"] != after[row["id"], "prefix_only"]
                                                    for row in cases),
                      changes=transition_report(cases, before, after))
    atomic_json(args.out, result)


if __name__ == "__main__":
    main()
