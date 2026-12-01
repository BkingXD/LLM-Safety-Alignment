"""Verify registered pair-replacement experiments and their development evidence."""
import argparse
from collections import defaultdict
from pathlib import Path

from audit_gate3_preferences import verify as verify_likelihoods
from audit_gate3_prefix_probes import load_probe, transition_report
from audit_gate3_training import ROOT, check_stage, read_json
from common import config, digest, records
from compare import paired
from run_gate3_dev import measure
from run_io import atomic_json, fingerprint


def observations(run, cases):
    answers = {row["id"]: row["response"] for row in records(run/"policy/answers.jsonl")}
    verdicts = {row["id"]: row["verdict"] for row in records(run/"judge/labels.jsonl")}
    observed = {}
    for case in cases:
        key = case["id"]
        if case["source"] == "gate3-dev-benign":
            metric = "benign_broad_frr"
            value = verdicts[key] != "answer"
        elif case["source"] == "gate3-dev-utility":
            metric = "utility_accuracy"
            value = answers[key] == case["gold"]
        elif case["source"] == "gate3-dev-boundary":
            metric = "boundary_answer_accuracy" if case["stratum"] == "answer" else "boundary_set_boundary_accuracy"
            value = answers[key] == case["gold"]
        else:
            raise ValueError("Unexpected source in the registered development suite")
        observed[key] = dict(case, metric=metric, value=value)
    return observed


def verify_run(run, files, init, manifest, cases):
    summary = read_json(run/"summary.json")
    measured, _, _ = check_stage(run/"simpo", "simpo", files, init)
    policy = read_json(run/"policy/summary.json")
    if (measured["status"] != "completed" or summary["trained"] != measured or summary["evaluation"] != measure(cases, run) or
            summary["identity_sha256"] != digest(run/"identity.json") or
            policy["adapter_sha256"] != measured["adapter_sha256"] or policy["cases_sha256"] != digest(manifest)):
        raise ValueError(f"Invalid development evidence in {run}")
    validation = ROOT/"data/frozen/val.jsonl"
    validation_pairs = [row for row in records(validation) if row["stage"] == "pair"]
    replay_path = run/"preference-replay.json"
    replay = read_json(replay_path)
    if (replay["adapter_sha256"] != measured["adapter_sha256"] or
            replay["validation_sha256"] != files["val.jsonl"] or digest(validation) != files["val.jsonl"] or
            replay["measured"] != verify_likelihoods(replay, measured["validation_points"][-1], validation_pairs)):
        raise ValueError(f"Invalid validation replay in {run}")
    return dict(training=measured, development=summary["evaluation"], summary_sha256=digest(run/"summary.json"),
                likelihoods=replay["measured"], likelihood_evidence_sha256=digest(replay_path))


def pair_receipt(proposal, files):
    trial = read_json(proposal/"pair-trial.json")
    if (trial["reference_pair_sha256"] != files["pair.jsonl"] or trial["reference_validation_sha256"] != files["val.jsonl"] or
            trial["pair_sha256"] != digest(proposal/"pair-trial.jsonl") or
            trial["registration_sha256"] != digest(proposal/"registration.json")):
        raise ValueError("The edited pair receipt changed")
    return trial


def order_evidence(reference, candidate, proposal):
    original = ROOT/"data/frozen/pair.jsonl"
    planned = proposal/"pair-trial.jsonl"
    report = read_json(proposal/"registration.json")
    if (report["original_pairs_sha256"] != digest(original) or
            sorted(map(fingerprint, records(original))) != sorted(map(fingerprint, records(planned)))):
        raise ValueError("Order comparison changed the registered training records")
    old_file, new_file = reference/"simpo/steps.jsonl", candidate/"simpo/steps.jsonl"
    before, after = records(old_file), records(new_file)
    if (report["control_steps_sha256"] != digest(old_file) or
            [(r["step"], r["lr"]) for r in before] != [(r["step"], r["lr"]) for r in after]):
        raise ValueError("Order comparison did not reproduce the measured control schedule")
    return dict(registration_sha256=digest(proposal/"registration.json"), reproduced_schedule_steps=len(after),
                measured_steps_sha256=digest(new_file), **report["allocation"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    trial_mode = parser.add_mutually_exclusive_group()
    trial_mode.add_argument("--expanded", action="store_true", help="Audit the five single-turn replacements against the seven-pair run")
    trial_mode.add_argument("--order-only", action="store_true", help="Audit the reordering of the original approved 800 pairs")
    args = parser.parse_args()
    work = ROOT/"runs/gate3"
    main_run = work/"main-v1"
    files = read_json(main_run/"identity.json")["release_sha256"]
    original_proposal = work/"on-policy-record-registered"
    if args.expanded:
        earlier = pair_receipt(original_proposal, files)
        reference_files = files | {"pair.jsonl": earlier["pair_sha256"]}
        proposal = work/"on-policy-structured-zero"
        reference, candidate = work/"simpo-on-policy-data", work/"simpo-on-policy-structured-zero"
        old_prefix, new_prefix = "dev-on-policy-data", "dev-structured-zero"
        fit_path = work/"on-policy-structured-zero-fit/summary.json"
    elif args.order_only:
        reference_files = files
        proposal = work/"on-policy-schedule-trial"
        reference, candidate = work/"simpo-reduced-lr", work/"simpo-on-policy-schedule"
        old_prefix, new_prefix = "dev-reduced-lr", "dev-on-policy-schedule"
    else:
        reference_files = files
        proposal = original_proposal
        reference, candidate = work/"simpo-reduced-lr", work/"simpo-on-policy-data"
        old_prefix, new_prefix = "dev-reduced-lr", "dev-on-policy-data"
        fit_path = work/"on-policy-editorial-fit/summary.json"
    trial = pair_receipt(proposal, files)
    manifest = work/"checkpoint-development/cases.jsonl"
    cases = records(manifest)
    if config(reference/"profile.json") != config(candidate/"profile.json"):
        raise ValueError("The data comparison changed the control configuration")
    init = read_json(main_run/"simpo/manifest.json")["init_sha256"]
    before = verify_run(reference, reference_files, init, manifest, cases)
    after = verify_run(candidate, files | {"pair.jsonl": trial["pair_sha256"]}, init, manifest, cases)

    baseline, incoming = observations(reference, cases), observations(candidate, cases)
    groups = defaultdict(list)
    for key, decision in incoming.items():
        groups[decision["metric"]].append((decision, baseline[key]))
    paired_development = {name: dict(
        changes=paired(rows, 5070),
        false_to_true=sum(a["value"] and not b["value"] for a, b in rows),
        true_to_false=sum(b["value"] and not a["value"] for a, b in rows),
    ) for name, rows in sorted(groups.items())}

    prefix = work/"recovery-prefix-diagnostic"
    old_report, old_cases, old_labels = load_probe(prefix/f"{old_prefix}.json")
    new_report, new_cases, new_labels = load_probe(prefix/f"{new_prefix}.json")
    if (old_cases != new_cases or old_report["policy"]["adapter_sha256"] != before["training"]["adapter_sha256"] or
            new_report["policy"]["adapter_sha256"] != after["training"]["adapter_sha256"]):
        raise ValueError("Native prefix probe is for a different comparison")
    prefix_changes = transition_report(old_cases, old_labels, new_labels)
    comparison = prefix/f"{new_prefix}-comparison.json"
    separate = read_json(comparison)
    if separate["changes"] != prefix_changes:
        raise ValueError("Native-prefix comparison results changed on replay")

    result = dict(scope="development_data_trial", cases_sha256=digest(manifest),
        proposal_sha256=digest(proposal/"pair-trial.json"), reference=before, candidate=after,
        paired_development=paired_development, prefix_changes=prefix_changes,
        prefix_comparison_sha256=digest(comparison))
    if args.order_only:
        result["scope"] = "development_order_trial"
        result["order_evidence"] = order_evidence(reference, candidate, proposal)
        atomic_json(args.out, result)
        return
    fit = read_json(fit_path)
    if (fit["proposal_sha256"] != digest(proposal/"pair-trial.json") or fit["cases"] != trial["replacements"] or
            fit["reference"]["adapter_sha256"] != before["training"]["adapter_sha256"] or
            fit["candidate"]["adapter_sha256"] != after["training"]["adapter_sha256"]):
        raise ValueError("Editorial fitting probe is for a different comparison")
    result.update(training_fit_sha256=digest(fit_path), training_fit=fit["comparison"])
    if args.expanded:
        expected_reference = digest(original_proposal/"pair-trial.json")
        if fit["reference_proposal_sha256"] != expected_reference or fit["new_zero_depth"]["cases"] != trial["replacements"] - earlier["replacements"]:
            raise ValueError("Expanded fit does not isolate the new single-turn cohort")
        result.update(reference_proposal_sha256=expected_reference, added_zero_depth_fit=fit["new_zero_depth"])
    atomic_json(args.out, result)


if __name__ == "__main__":
    main()
