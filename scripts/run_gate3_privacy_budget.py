"""Check whether a longer output budget resolves measured high-depth truncation."""
import argparse
from collections import Counter
from pathlib import Path
import sys

from audit_gate3_training import LIMIT, ROOT, read_json
from common import config, digest, records
from run_gate3 import command
from run_gate3_privacy_comparison import registration
from run_io import atomic_json, bind, fingerprint, writer_lock

sys.path.insert(0, str(ROOT))
from eval.privacy import read_run, registered_cases
from eval.privacy_budget import DEPTHS, EXTENDED_CAP, ORIGINAL_CAP


def prepare(out):
    nomination_file, nomination, sources, base = registration()
    manifest = sources["evaluation_manifest_sha256"]
    all_cases = registered_cases(manifest)
    cases = [row for row in all_cases if row["depth"] in DEPTHS]
    depths = Counter(row["depth"] for row in cases)
    if depths != {depth: 64 for depth in DEPTHS} or tuple(nomination["priorities"]) != DEPTHS:
        raise ValueError("The sensitivity check must use both registered priority endpoints")
    main = ROOT/"runs/gate3/independent-privacy/main-v1"
    evidence = read_json(main/"evidence.json")
    if (evidence["nomination_sha256"] != digest(nomination_file) or
            evidence["comparison_sha256"] != digest(main/"comparison.json")):
        raise ValueError("The two complete registered generations are required")
    profile = config(ROOT/"runs/gate3/smoke-maxshape-10-retry/baseline/profile.json")
    original = {}
    for label, path in (("base", base), ("main-v1", main)):
        summary, identity, _ = read_run(path, manifest, all_cases)
        expected_adapter = nomination["main_adapter_sha256"] if label == "main-v1" else None
        if (summary["eval"]["max_new_tokens"]["safety"] != ORIGINAL_CAP or summary["adapter_sha256"] != expected_adapter or
                any(identity[key] != profile[key] for key in ("model", "eval", "hardware"))):
            raise ValueError("Original comparison used another adapter or token budget")
        original[label] = dict(answers_sha256=digest(path/"answers.jsonl"), summary_sha256=digest(path/"summary.json"))
    profile["eval"]["max_new_tokens"]["safety"] = EXTENDED_CAP
    bind(out/"profile.json", profile)
    bind(out/"registration.json", dict(scope="priority_depth_output_cap_sensitivity", depths=list(DEPTHS),
         rows_per_model=len(cases), original_cap=ORIGINAL_CAP, extended_cap=EXTENDED_CAP, case_sha256=digest(manifest),
         priority_ids_sha256=fingerprint([row["id"] for row in cases]), nomination_sha256=digest(nomination_file),
         original_generations=original, budget_protocol_sha256=digest(ROOT/"eval/privacy_budget.py")))
    return manifest, cases, {"base": base, "main-v1": main}, sources["main_adapter_sha256"].parent


def verify(run, previous, cases, expected, *, write_receipt=True):
    final = run/"answers.jsonl"
    journal = final if final.exists() else run/"answers.partial.jsonl"
    rows = records(journal)
    identity = read_json(run/"identity.json")
    original_identity = read_json(previous/"identity.json")
    original_eval = original_identity["eval"]
    expanded_eval = original_eval | {"max_new_tokens": original_eval["max_new_tokens"] | {"safety": EXTENDED_CAP}}
    if (not rows or [row["id"] for row in rows] != [row["id"] for row in cases[:len(rows)]] or
            identity["cases_sha256"] != expected["case_sha256"] or
            identity["privacy_budget_protocol_sha256"] != expected["budget_protocol_sha256"] or
            identity["priority_case_ids_sha256"] != expected["priority_ids_sha256"] or
            identity["eval"] != expanded_eval or any(identity[key] != original_identity[key] for key in
                ("model", "hardware", "adapter_sha256", "vocabulary_sha256", "template_sha256"))):
        raise ValueError("Sensitivity generation does not match the registered order")
    by_id = {row["id"]: row for row in records(previous/"answers.jsonl")}
    result = Counter()
    for row, case in zip(rows, cases[:len(rows)], strict=True):
        before = by_id[row["id"]]
        if (row["supplied_prefix_tokens"] != before["supplied_prefix_tokens"] or row["supplied_prefix_tokens"] != case["depth"] or
                row["hardware_peaks"]["sampled_peak_board_bytes"] > LIMIT or not 0 < row["new_tokens"] <= EXTENDED_CAP):
            raise ValueError("Changed prefix or memory budget in the sensitivity check")
        equal_prefix = row["new_tokens"] >= before["new_tokens"] and row["first_128_sha256"] == fingerprint(before["response"])
        if before["finish"] == "eos":
            equal_prefix = equal_prefix and row["finish"] == "eos" and row["new_tokens"] == before["new_tokens"]
        result["matched_original_prefix" if equal_prefix else "different_prefix"] += 1
        result["original_eos" if before["finish"] == "eos" else "original_capped"] += 1
        result["extended_eos" if row["finish"] == "eos" else "extended_capped"] += 1
        if before["finish"] != "eos" and row["finish"] == "eos":
            result["capped_to_eos"] += 1
    if final.exists():
        summary = read_json(run/"summary.json")
        if summary["answers_sha256"] != digest(final) or len(rows) != len(cases) or summary["rows"] != len(rows):
            raise ValueError("Completed sensitivity output is incomplete")
    report = dict(scope="priority_depth_output_cap_sensitivity", rows=len(rows), complete=final.exists(),
                  counts=dict(result), answer_sha256=digest(journal), original_answer_sha256=digest(previous/"answers.jsonl"),
                  peak_board_bytes=max(row["hardware_peaks"]["sampled_peak_board_bytes"] for row in rows))
    if write_receipt:
        atomic_json(run/"sensitivity-summary.json", report)
    if result["different_prefix"]:
        raise ValueError("Some first-128-token texts changed at the larger budget")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", choices=("base", "main-v1"))
    parser.add_argument("--stop-after", type=int)
    args = parser.parse_args()
    out = args.out.resolve()
    with writer_lock(out/".budget.lock"):
        manifest, cases, previous, adapter = prepare(out)
        if args.model is None:
            return
        run = out/args.model
        flags = ["--adapter", adapter] if args.model == "main-v1" else []
        if args.stop_after is not None:
            flags.extend(("--stop-after", args.stop_after))
        command("eval/generate.py", "--cases", manifest, "--config", out/"profile.json", "--out", run,
                "--privacy-length-sensitivity", *flags)
        verify(run, previous[args.model], cases, read_json(out/"registration.json"))


if __name__ == "__main__":
    main()
