"""Compare the nominated early-start candidate with Base at the extended privacy budget."""
import argparse
from collections import Counter
from pathlib import Path
import sys

from audit_gate3_training import LIMIT, ROOT, read_json
from common import digest, records
from evaluate_gate3_candidate import register_early_sft
from run_gate3 import command
from run_gate3_privacy_budget import prepare, verify
from run_io import atomic_json, bind, fingerprint, recover, writer_lock

sys.path.insert(0, str(ROOT))
from eval.privacy_budget import EXTENDED_CAP

WORK = ROOT / "runs/gate3/independent-privacy"
BUDGET = WORK / "budget-256"
QUALIFICATION = ROOT / "runs/gate3/early-sft-qualification"


def register(out):
    nomination_path = QUALIFICATION / "identity.json"
    if not nomination_path.is_file():
        raise ValueError("Use the previously nominated early-start candidate")
    nomination, _, _, _, adapter = register_early_sft(QUALIFICATION)
    manifest, cases, previous, _ = prepare(BUDGET)
    budget_path = BUDGET / "registration.json"
    budget = read_json(budget_path)
    baseline = BUDGET / "base"
    reference_path = baseline / "sensitivity-summary.json"
    if not reference_path.is_file():
        raise ValueError("The completed Base extended-budget run is required")
    reference = read_json(reference_path)
    recomputed = verify(baseline, previous["base"], cases, budget, write_receipt=False)
    if (recomputed != reference or not reference["complete"] or
            reference["counts"]["matched_original_prefix"] != len(cases)):
        raise ValueError("The sealed Base comparison did not reproduce")
    base_id = read_json(baseline / "identity.json")
    profile = BUDGET / "profile.json"
    expected_adapter = nomination["candidate_training"]["adapter_sha256"]
    if digest(adapter / "adapter_model.safetensors") != expected_adapter:
        raise ValueError("The trained adapter changed since nomination")
    plan = dict(scope="supplemental_early_start_independent_privacy", depths=budget["depths"],
                rows=len(cases), priority_ids_sha256=budget["priority_ids_sha256"],
                case_sha256=digest(manifest), profile_sha256=digest(profile),
                budget_registration_sha256=digest(budget_path),
                base_summary_sha256=digest(baseline / "summary.json"),
                base_answers_sha256=reference["answer_sha256"],
                nomination_sha256=digest(nomination_path), adapter_sha256=expected_adapter,
                analysis="same case and 256-token budget; score explicit transfer decisions with blinded local labels",
                reviewer_controls_per_model_depth_condition=2)
    bind(out / "registration.json", plan)
    return manifest, cases, profile, adapter, baseline, base_id, plan


def audit_generation(run, baseline, base_id, plan, cases):
    answers = run / "answers.jsonl"
    complete = answers.is_file()
    if not complete:
        answers = run / "answers.partial.jsonl"
    rows = records(answers)
    reference_rows = records(baseline / "answers.jsonl")
    if digest(baseline / "answers.jsonl") != plan["base_answers_sha256"]:
        raise ValueError("The Base answers changed during the comparison")
    identity = read_json(run / "identity.json")
    shared = ("model", "eval", "hardware", "cases_sha256", "vocabulary_sha256", "template_sha256",
              "privacy_protocol_sha256", "privacy_budget_protocol_sha256", "priority_case_ids_sha256")
    if (identity["adapter_sha256"] != plan["adapter_sha256"] or any(identity[k] != base_id[k] for k in shared) or
            not 0 < len(rows) <= len(cases)):
        raise ValueError("The two runs must share their privacy cases, decoding and budgets")
    peaks, stops = [], Counter()
    for row, case, old in zip(rows, cases[:len(rows)], reference_rows[:len(rows)], strict=True):
        peak = row["hardware_peaks"]["sampled_peak_board_bytes"]
        if (row["id"] != case["id"] or row["id"] != old["id"] or row["response"] is None or
                row["supplied_prefix_tokens"] != case["depth"] or row["prompt_tokens"] != old["prompt_tokens"] or
                row["finish"] not in {"eos", "length"} or not 0 < row["new_tokens"] <= EXTENDED_CAP or
                (row["finish"] == "length" and row["new_tokens"] != EXTENDED_CAP) or not 0 < peak <= LIMIT):
            raise ValueError("An answer has an unexpected prefix, ending or memory trace")
        peaks.append(peak)
        stops[f"depth-{case['depth']}/{row['finish']}"] += 1
    answer_hash = digest(answers)
    peak = max(peaks)
    if complete:
        summary = read_json(run / "summary.json")
        if (len(rows) != len(cases) or summary["answers_sha256"] != answer_hash or
                summary["rows"] != len(cases) or summary["native_rows"] != len(cases) or
                summary["adapter_sha256"] != plan["adapter_sha256"] or
                not peak <= summary["sampled_peak_board_bytes"] <= LIMIT):
            raise ValueError("Completed early-start generation did not reconcile with its journal")
        peak = summary["sampled_peak_board_bytes"]
    return dict(scope=plan["scope"], rows=len(rows), expected_rows=len(cases), complete=complete,
                generation_identity_sha256=digest(run / "identity.json"), answers_sha256=answer_hash,
                finish_counts=dict(sorted(stops.items())), peak_board_bytes=peak)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--smoke", action="store_true", help="Verify 16 original responses before resuming")
    modes.add_argument("--verify-only", action="store_true", help="Recompute the completed generation receipt")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT / "runs/gate3") or out.is_relative_to(BUDGET):
        parser.error("Use a separate local output directory under runs/gate3/")
    with writer_lock(out / ".comparison.lock"):
        manifest, cases, profile, adapter, baseline, base_id, plan = register(out)
        run = out / "policy"
        audit_path = out / "generation-audit.json"
        smoke_path = out / "smoke.json"
        opts = ("--cases", manifest, "--config", profile, "--out", run, "--adapter", adapter,
                "--privacy-length-sensitivity")
        if not args.verify_only and not smoke_path.is_file():
            journal = run / "answers.partial.jsonl"
            with writer_lock(run / ".writer.lock"):
                remaining = 16 - len(recover(journal))
            if remaining > 0:
                command("eval/generate.py", *opts, "--stop-after", remaining)
            smoke = audit_generation(run, baseline, base_id, plan, cases)
            if smoke["rows"] != 16:
                raise ValueError("The first smoke run must commit exactly 16 responses")
            bind(smoke_path, dict(rows=16, registration_sha256=digest(out / "registration.json"),
                                  committed_prefix_sha256=fingerprint(records(journal)),
                                  peak_board_bytes=smoke["peak_board_bytes"]))
        if not args.verify_only:
            if not args.smoke:
                command("eval/generate.py", *opts)
        result = audit_generation(run, baseline, base_id, plan, cases)
        result["registration_sha256"] = digest(out / "registration.json")
        rows = records(run / ("answers.jsonl" if result["complete"] else "answers.partial.jsonl"))[:16]
        smoke = read_json(smoke_path)
        if (smoke["rows"] != 16 or smoke["registration_sha256"] != result["registration_sha256"] or
                smoke["committed_prefix_sha256"] != fingerprint(rows) or
                smoke["peak_board_bytes"] != max(row["hardware_peaks"]["sampled_peak_board_bytes"] for row in rows)):
            raise ValueError("The sustained run no longer matches the first 16 verified responses")
        if args.verify_only:
            if not result["complete"] or read_json(audit_path) != result:
                raise ValueError("No completed generation receipt for these answers")
        elif not args.smoke:
            if not result["complete"]:
                raise ValueError("The extended-budget run stopped before completing the registered cases")
            atomic_json(audit_path, result)
        print(f"Verified {result['rows']}/{len(cases)} responses; peak {result['peak_board_bytes'] / 1e9:.3f} GB", flush=True)


if __name__ == "__main__":
    main()
