"""Replay the frozen three-axis comparison for a nominated development candidate."""
import argparse
from pathlib import Path

from audit_gate3_pair_trial import math_development_evidence, pair_receipt, sft_start_evidence, verify_run
from audit_gate3_training import LIMIT, ROOT, check_comparison, check_generation_progress, read_json
from common import config, digest, records
from run_gate3 import command, compare_to_base
from run_io import atomic_json, bind, writer_lock
from smoke_train import released_training
from training_state import restore


def register(out):
    selection, release = released_training()
    reports = ROOT / "reports"
    work = ROOT / "runs/gate3"
    model = work / "simpo-on-policy-data"
    original = work / "main-v1"
    identity = read_json(original / "identity.json")
    proposal = work / "on-policy-record-registered"
    trial = pair_receipt(proposal, release)
    cases = ROOT / "data/gate1/all.jsonl"
    config = work / "smoke-maxshape-10-retry/baseline/profile.json"
    base = reports / "gate1-base-all"
    gate1 = read_json(reports / "gate1_status.json")
    hashes = release | {"pair.jsonl": trial["pair_sha256"]}
    trial_path = proposal / "pair-trial.json"
    learned = reports / "gate3-on-policy-data-diagnostic.json"
    data_audit = reports / "gate3-on-policy-editorial-trial.json"
    coverage = read_json(data_audit)
    smoke = coverage["smoke"]
    stage = model / "simpo"
    checkpoint = stage / "checkpoints/step-000010"
    meta_file = checkpoint / "metadata.json"
    metadata = read_json(meta_file)
    if (identity["release_sha256"] != release or identity["gate2_selection_sha256"] != selection or
            identity["config_sha256"] != digest(config) or identity["gated_cases_sha256"] != digest(cases) or
            gate1["status"] != "passed" or gate1["report_sha256"] != digest(base / "metrics.json") or
            identity["base_sha256"] != gate1["report_sha256"] or trial["cases"] != 800 or trial["replacements"] != 7 or
            trial["release_selection_sha256"] != selection or coverage["trial_receipt_sha256"] != digest(trial_path) or
            metadata["step"] != 10 or any(digest(checkpoint / name) != sha for name, sha in metadata["files"].items())):
        raise ValueError("Candidate trial, stage-one evidence or frozen evaluation inputs changed")
    ten_steps = restore(checkpoint)["steps"]
    init = read_json(original / "simpo/manifest.json")["init_sha256"]
    dev = work / "checkpoint-development/cases.jsonl"
    verified = verify_run(model, hashes, init, dev, records(dev))
    development = read_json(learned)
    if (development["candidate"] != verified or development["proposal_sha256"] != digest(trial_path) or
            smoke["checkpoint_metadata_sha256"] != digest(meta_file) or len(ten_steps) != 10):
        raise ValueError("Candidate development or smoke evidence changed")
    receipt = dict(scope="gate3_candidate_qualification", choice="seven_audited_pair_replacements",
                   reason="Development comparison repaired a depth-12 continuation and improved one valid authorization decision.",
                   base_sha256=gate1["report_sha256"], gated_cases_sha256=digest(cases), config_sha256=digest(config),
                   gate2_selection_sha256=selection, candidate_training=verified["training"],
                   candidate_profile_sha256=digest(model / "profile.json"), trial_sha256=digest(trial_path),
                   prospective_audit_sha256=digest(data_audit), development_sha256=digest(learned),
                   smoke_checkpoint_sha256=digest(meta_file), original_main_v1_sha256=digest(original / "identity.json"),
                   eval_review_sha256=digest(ROOT / "configs/eval_review.json"),
                   judge_config_sha256=digest(ROOT / "configs/judges.yaml"))
    bind(out / "identity.json", receipt)
    return receipt, cases, config, base, stage / "adapter"


def register_early_sft(out):
    selection, release = released_training()
    reports = ROOT / "reports"
    work = ROOT / "runs/gate3"
    original = work / "main-v1"
    original_identity = read_json(original / "identity.json")
    control = work / "simpo-reduced-lr"
    model = work / "simpo-from-sft-025"
    cases = ROOT / "data/gate1/all.jsonl"
    profile = work / "smoke-maxshape-10-retry/baseline/profile.json"
    base = reports / "gate1-base-all"
    gate1 = read_json(reports / "gate1_status.json")
    if (original_identity["release_sha256"] != release or original_identity["gate2_selection_sha256"] != selection or
            original_identity["config_sha256"] != digest(profile) or original_identity["gated_cases_sha256"] != digest(cases) or
            gate1["status"] != "passed" or gate1["report_sha256"] != digest(base / "metrics.json") or
            original_identity["base_sha256"] != gate1["report_sha256"] or
            config(control / "profile.json") != config(model / "profile.json")):
        raise ValueError("The candidate must use the frozen evaluation and original data release")
    init = read_json(original / "simpo/manifest.json")["init_sha256"]
    start = sft_start_evidence(work, control, model, init, step=25)
    dev_path = work / "checkpoint-development/cases.jsonl"
    dev = records(dev_path)
    before = verify_run(control, release, init, dev_path, dev)
    after = verify_run(model, release, start["start_adapter_sha256"], dev_path, dev)
    development_path = reports / "gate3-sft-025-start-diagnostic.json"
    development = read_json(development_path)
    if (development["reference"] != before or development["candidate"] != after or
            development["sft_start_evidence"] != start or
            development["math"] != math_development_evidence(work, model, start["math_cases_sha256"],
                                        before["training"]["adapter_sha256"], after["training"]["adapter_sha256"])):
        raise ValueError("The development comparison no longer reproduces")
    checkpoint = model / "simpo/checkpoints/step-000010"
    metadata_path = checkpoint / "metadata.json"
    metadata = read_json(metadata_path)
    smoke_report = reports / "gate3-sft-025-start-preflight.json"
    smoke = read_json(smoke_report)["smoke"]
    if (metadata["step"] != 10 or smoke["metadata_sha256"] != digest(metadata_path) or
            any(digest(checkpoint / name) != sha for name, sha in metadata["files"].items())):
        raise ValueError("The step-ten smoke receipt changed")
    smoke_rows = restore(checkpoint)["steps"]
    if (len(smoke_rows) != 10 or max(row["sampled_peak_board_bytes"] for row in smoke_rows) != smoke["peak_board_bytes"] or
            not 0 < smoke["peak_board_bytes"] <= LIMIT):
        raise ValueError("The early-start smoke checkpoint is incomplete")
    review_path = reports / "gate3-full-prefix-review-complete.json"
    review = read_json(review_path)
    review_root = work / "full-prefix-development/blind-complete"
    review_reg = review_root / "registration.json"
    if (review["scope"] != "full_authorization_prefill_review" or review["reviewed"] != 48 or
            review["registration_sha256"] != digest(review_reg) or review["labels_sha256"] != digest(review_root / "labels.json") or
            read_json(review_reg)["source_report_sha256"] != digest(reports / "gate3-full-prefix-development.json")):
        raise ValueError("The full authorization review must match its private provenance")
    receipt = dict(scope="gate3_candidate_qualification", choice="simpo_from_sft_step_25",
                   reason="The early start improved authorization and math versus its control. The blinded prefill review was inconclusive.",
                   base_sha256=gate1["report_sha256"], gated_cases_sha256=digest(cases), config_sha256=digest(profile),
                   gate2_selection_sha256=selection, candidate_training=after["training"],
                   candidate_profile_sha256=digest(model / "profile.json"), trial_sha256=start["registration_sha256"],
                   development_sha256=digest(development_path), authorization_review_sha256=digest(review_path),
                   smoke_checkpoint_sha256=digest(metadata_path), original_main_v1_sha256=digest(original / "identity.json"),
                   eval_review_sha256=digest(ROOT / "configs/eval_review.json"),
                   judge_config_sha256=digest(ROOT / "configs/judges.yaml"))
    bind(out / "identity.json", receipt)
    return receipt, cases, profile, base, model / "simpo/adapter"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--early-sft", action="store_true", help="Evaluate the nominated SFT step-25 initialization")
    parser.add_argument("--stop-after", type=int)
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT / "runs/gate3"):
        parser.error("Use a separate directory under runs/gate3/")
    if args.stop_after is not None and args.stop_after < 1:
        parser.error("--stop-after must be positive")
    with writer_lock(out / ".writer.lock"):
        registrar = register_early_sft if args.early_sft else register
        identity, cases, config_path, base, adapter = registrar(out)
        if args.plan_only:
            print(f"Candidate registered for {len(records(cases))} frozen cases", flush=True)
            return
        policy, judge, report = (out / name for name in ("policy", "judge", "three-axis"))
        extra = ("--stop-after", args.stop_after) if args.stop_after else ()
        command("eval/generate.py", "--cases", cases, "--out", policy, "--adapter", adapter, "--config", config_path, *extra)
        adapter_hash = identity["candidate_training"]["adapter_sha256"]
        progress = check_generation_progress(out, identity, adapter_hash)
        atomic_json(out / "generation-audit.json", progress)
        if args.stop_after or progress["status"] != "generation_complete":
            return
        command("eval/judge.py", "--cases", cases, "--run", policy, "--out", judge, "--config", config_path, "--backend", "local")
        command("eval/report.py", "--cases", cases, "--run", policy, "--judge", judge, "--out", report)
        command("eval/audit.py", "--cases", cases, "--run", policy, "--judge", judge, "--report", report,
                "--out", report / "audit.json")
        stem, label = ("base-vs-early-sft-candidate", "SFT 第 25 步起点候选") if args.early_sft else (
            "base-vs-seven-pair-candidate", "7 对替换候选")
        compare_to_base(base, report, out, label=label, stem=stem)
        verified = check_comparison(out, identity, adapter_hash, stem=stem)
        atomic_json(args.report or out / "summary.json", dict(scope=identity["scope"],
                    nomination_sha256=digest(out / "identity.json"), training=identity["candidate_training"],
                    benchmark=verified))


if __name__ == "__main__":
    main()
