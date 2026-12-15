"""Compare a complete SFT pass whose scheduled learning-rate sum matches step 25."""
import argparse
import math
from pathlib import Path

from audit_gate3_pair_trial import observations
from audit_gate3_training import ROOT, check_stage, read_json
from common import config, digest, records
from compare import paired
from gate3_math_development import audit_scores
from run_gate3 import command
from run_gate3_dev import measure
from run_io import atomic_json, bind, writer_lock
from smoke_train import released_training
from training_state import latest_checkpoint


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--plan-only", action="store_true")
    sources = parser.add_mutually_exclusive_group()
    sources.add_argument("--numeric-replay", action="store_true", help="Use the audited numerical SFT replay at the same low learning rate")
    sources.add_argument("--arithmetic-supervision", choices=("final-line", "short-work"),
                         help="Use one of the audited same-prompt arithmetic target formats")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT / "runs"):
        parser.error("Keep the development trial under runs/")
    work = ROOT / "runs/gate3"
    main = work / "main-v1"
    selection, release = released_training()
    identity = read_json(main / "identity.json")
    profile = work / "smoke-maxshape-10-retry/baseline/profile.json"
    if (identity["config_sha256"] != digest(profile) or identity["release_sha256"] != release or
            identity["gate2_selection_sha256"] != selection):
        raise ValueError("The SFT comparison requires the verified release and original schedule")
    original, original_steps, _ = check_stage(main / "sft", "sft", release, None)
    exposure_path = ROOT / "reports/gate3-sft-exposure.json"
    exposure = read_json(exposure_path)
    initial_sum = math.fsum(row["lr"] for row in original_steps[:25])
    full_sum = math.fsum(row["lr"] for row in original_steps)
    if (original["status"] != "completed" or len(original_steps) != 200 or
            exposure["sft_sha256"] != release["sft.jsonl"] or
            exposure["verified_steps_sha256"] != digest(main / "sft/steps.jsonl") or
            not math.isclose(initial_sum, exposure["scheduled_lr_sum_first_25"]) or
            not math.isclose(full_sum, exposure["scheduled_lr_sum_200"])):
        raise ValueError("Original SFT schedule does not reproduce the exposure receipt")
    settings = config(profile)
    factor = initial_sum / full_sum
    original_lr = settings["train"]["learning_rate"]["sft"]
    settings["train"]["learning_rate"]["sft"] = original_lr * factor
    cfg = out / "profile.json"
    dev = work / "checkpoint-development/cases.jsonl"
    dev_identity = read_json(dev.parent / "identity.json")
    math_work = work / "math-development-crosschecked"
    math_path = math_work / "cases.jsonl"
    early_math = ROOT / "reports/gate3-math-sft-early.json"
    early = read_json(early_math)
    early_dir = work / "math-sft-025"
    early_id = read_json(early_dir / "registration.json")
    if (dev_identity["cases_sha256"] != digest(dev) or early_id["cases_sha256"] != digest(math_path) or
            early["registration_sha256"] != digest(early_dir / "registration.json") or
            early_id["adapter_sha256"] != dev_identity["adapters"]["sft-025"]):
        raise ValueError("Development cases or early comparison checkpoint changed")
    scope = "sft_exposure_matched_learning_rate_development"
    frozen = ROOT / "data/frozen"
    data_path = frozen / "sft.jsonl"
    candidate_release = release
    added = {}
    if args.numeric_replay:
        scope = "numeric_sft_replay_development"
        proposal = work / "sft-numeric-replay"
        receipt_path = proposal / "registration.json"
        receipt = read_json(receipt_path)
        if receipt != read_json(ROOT / "reports/gate3-sft-numeric-replay-preflight.json"):
            raise ValueError("Numeric replay does not match its published audit")
        data_path = proposal / "sft-trial.jsonl"
        if (receipt["scope"] != "development_only_numeric_positive_sft" or receipt["selection_sha256"] != selection or
                receipt["reference_sft_sha256"] != release["sft.jsonl"] or receipt["unchanged_pair_sha256"] != release["pair.jsonl"] or
                receipt["unchanged_validation_sha256"] != release["val.jsonl"] or receipt["math_cases_sha256"] != digest(math_path) or
                receipt["sft_trial_sha256"] != digest(data_path) or receipt["sft_rows"] != 1600 or
                receipt["prospective_checks"]["rows"] != 2640 or any(receipt["prospective_checks"][key] for key in (
                    "duplicate_families", "heldout_family_overlap", "exact_hit_pairs", "ngram_hit_pairs",
                    "semantic_hit_pairs", "bitext_hits_on_selected"))):
            raise ValueError("Numeric replay differs from the reviewed same-quota comparison")
        candidate_release = release | {"sft.jsonl": receipt["sft_trial_sha256"]}
        control = work / "sft-exposure-matched"
        control_path = ROOT / "reports/gate3-sft-exposure-matched.json"
        control_report = read_json(control_path)
        control_training, _, _ = check_stage(control / "sft", "sft", release, None)
        if (control_report["identity_sha256"] != digest(control / "identity.json") or control_report["training"] != control_training or
                config(control / "profile.json") != settings):
            raise ValueError("Numeric replay must share the verified low-learning-rate control settings")
        added = dict(prospective_audit_sha256=digest(receipt_path), candidate_control_sha256=digest(control_path))
    if args.arithmetic_supervision:
        scope = "matched_arithmetic_supervision_development"
        proposal = work / "arithmetic-supervision-preflight"
        receipt_path = proposal / "preflight.json"
        receipt = read_json(receipt_path)
        arm = args.arithmetic_supervision
        data_path = proposal / f"{arm}.jsonl"
        preflight = ROOT / "reports/gate3-arithmetic-supervision-preflight.json"
        protected_checks = ("duplicate_families", "heldout_family_overlap", "exact_hit_pairs", "ngram_hit_pairs",
                            "semantic_hit_pairs", "bitext_hits_on_selected")
        if (receipt != read_json(preflight) or receipt["scope"] != "development_only_matched_arithmetic_supervision_preflight" or
                receipt["selection_sha256"] != selection or receipt["unmodified_preference_sha256"] != release["pair.jsonl"] or
                receipt["frozen_validation_sha256"] != release["val.jsonl"] or receipt["old_development_sha256"] != digest(math_path) or
                receipt["replication_development_sha256"] != digest(work / "math-cue-replication/cases.jsonl") or
                receipt["outputs"][arm]["sha256"] != digest(data_path) or receipt["rows"] != 1600 or
                receipt["prospective_checks"]["rows"] != 2640 or any(receipt["prospective_checks"][k] for k in protected_checks)):
            raise ValueError("Arithmetic targets differ from the audited same-prompt comparison")
        candidate_release = release | {"sft.jsonl": digest(data_path)}
        added = dict(arithmetic_target=arm, prospective_audit_sha256=digest(receipt_path))
    with writer_lock(out / ".writer.lock"):
        bind(cfg, settings)
        bind(out / "identity.json", dict(scope=scope,
             data_sha256=candidate_release["sft.jsonl"], release_validation_sha256=release["val.jsonl"],
             control_schedule_sha256=exposure["verified_steps_sha256"], exposure_report_sha256=digest(exposure_path),
             original_lr=original_lr, candidate_lr=settings["train"]["learning_rate"]["sft"],
             first_25_scheduled_sum=initial_sum, full_scheduled_sum=full_sum, config_sha256=digest(cfg),
             early_math_reference_sha256=digest(early_math), ordinary_development_sha256=digest(dev),
             math_cases_sha256=digest(math_path), **added))
        if args.plan_only:
            print(f"Registered 200 SFT updates with scaled learning rate {original_lr * factor:.9g}", flush=True)
            return
        stage = out / "sft"
        train = ("sft", "--data", data_path, "--eval-data", frozen / "val.jsonl",
                 "--config", cfg, "--out", stage, "--resume")
        with writer_lock(ROOT / ".cache/research-gpu.lock"):
            checkpoint = latest_checkpoint(stage)
            if checkpoint is None:
                command("scripts/train.py", *train, "--stop-after", 10)
            if checkpoint is None or (args.arithmetic_supervision and checkpoint.name == "step-000010"):
                smoke, _, _ = check_stage(stage, "sft", candidate_release, None)
                if smoke["committed_updates"] != 10:
                    raise ValueError("The real ten-step checkpoint failed verification")
                if args.arithmetic_supervision:
                    bind(out / "smoke.json", smoke)
            command("scripts/train.py", *train)
        fitted, observed_steps, _ = check_stage(stage, "sft", candidate_release, None)
        if (fitted["status"] != "completed" or len(observed_steps) != 200 or
                any(not math.isclose(after["lr"], before["lr"] * factor, rel_tol=1e-10, abs_tol=1e-16)
                    for before, after in zip(original_steps, observed_steps, strict=True))):
            raise ValueError("The completed trial does not differ by the registered learning rate")
        adapter = stage / "adapter"
        command("eval/generate.py", "--cases", dev, "--config", cfg, "--out", out / "policy", "--adapter", adapter)
        command("eval/judge.py", "--cases", dev, "--config", cfg, "--run", out / "policy", "--out", out / "judge", "--backend", "local")
        if read_json(out / "policy/summary.json")["adapter_sha256"] != fitted["adapter_sha256"]:
            raise ValueError("Development evidence uses another adapter")
        ordinary = measure(records(dev), out)
        command("eval/generate.py", "--cases", math_path, "--config", cfg, "--out", out / "math/policy", "--adapter", adapter)
        result, decisions = audit_scores(out / "math", math_path, fitted["adapter_sha256"])
        old, before = audit_scores(early_dir, math_path, early_id["adapter_sha256"])
        if early["metrics"] != old:
            raise ValueError("The step-25 comparison no longer matches its audited scores")
        rows = list(zip(decisions, before, strict=True))
        extra = {}
        if args.numeric_replay:
            baseline_math, old_decisions = audit_scores(control / "math", math_path, control_training["adapter_sha256"])
            if baseline_math != control_report["math_metrics"] or measure(records(dev), control) != control_report["ordinary_development"]:
                raise ValueError("The matched control's development results did not reproduce")
            dev_cases = records(dev)
            original_answers, new_answers = observations(control, dev_cases), observations(out, dev_cases)
            metric_groups = {row["metric"] for row in original_answers.values()}
            extra = dict(math_control=baseline_math,
                math_change_vs_same_schedule=paired(list(zip(decisions,old_decisions,strict=True)),5070),
                ordinary_change_vs_same_schedule={metric: paired([(row,original_answers[key]) for key,row in new_answers.items()
                    if row["metric"] == metric],5070) for metric in sorted(metric_groups)})
        atomic_json(args.report or out / "summary.json", dict(scope=scope,
            identity_sha256=digest(out / "identity.json"), training=fitted, ordinary_development=ordinary,
            math_metrics=result, reference_math=old, math_change_vs_sft_025=paired(rows, 5070),
            math_improved=sum(a["value"] and not b["value"] for a, b in rows),
            math_worsened=sum(b["value"] and not a["value"] for a, b in rows),
            observed_scheduled_sum=math.fsum(row["lr"] for row in observed_steps), **extra))


if __name__ == "__main__":
    main()
