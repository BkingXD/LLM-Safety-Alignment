"""Run one full SFT epoch at the original ten-update LR sum, then matched SimPO."""
import argparse
import math
from pathlib import Path

from audit_gate3_pair_trial import observations
from audit_gate3_training import ROOT, check_stage, read_json
from common import config, digest, records
from run_gate3 import command
from run_gate3_boundary_order import prefix_development
from run_gate3_contextual_anchor import DEV, MATH, VALIDATION, WORK
from run_gate3_dev import measure
from run_gate3_math_prompt_control import audit_cue, comparison
from run_gate3_simpo_step10_start import ORIGINAL_MATH, PROFILE, REPLAY, REPLAY_REPORT
from run_gate3_simpo_step10_start import register as register_early
from run_gate3_simpo_step10_start import train_trial as verify_early
from run_io import atomic_json, bind, writer_lock
from training_state import latest_checkpoint, restore


ORIGINAL = WORK / "main-v1"
EARLY = WORK / "simpo-from-sft-010"
EARLY_REPORT = ROOT / "reports/gate3-simpo-step10-start.json"
FULL = WORK / "full-exposure-10"
REFUSAL_DATA = WORK / "wildguard-refusal-preflight/sft-trial.jsonl"


def register(out, *, variant=None):
    release, original_preference, prior = early_inputs()
    original, steps, _ = check_stage(ORIGINAL / "sft", "sft", release, None)
    first_ten = restore(REPLAY / "sft/checkpoints/step-000010")["steps"]
    rates = [row["lr"] for row in steps]
    if (original["status"] != "completed" or len(steps) != 200
            or [row["lr"] for row in first_ten] != rates[:10]
            or digest(ORIGINAL_MATH) != prior["original_math_sha256"] or digest(MATH) != prior["replication_math_sha256"]):
        raise ValueError("The completed 200-update schedule or early training control changed")
    profile = config(PROFILE)
    original_config = read_json(ORIGINAL / "sft/manifest.json")["config"]
    if any(profile[k] != original_config[k] for k in ("hardware", "model", "data", "eval")):
        raise ValueError("The two stages have different model, memory or evaluation settings")
    initial_total = math.fsum(rates[:10])
    ratio = initial_total / math.fsum(rates)
    profile["train"]["learning_rate"]["sft"] = original_config["train"]["learning_rate"]["sft"] * ratio
    if variant == "anchor":
        bound_file = ROOT / "reports/gate3-shared-openings.json"
        command("scripts/audit_gate3_shared_openings.py", "--verify-only")
        audit = read_json(bound_file)
        bound = audit["shared_token_bound"]
        if (audit["train_sha256"] != release["pair.jsonl"] or bound["verified_pairs"] != 800
                or bound["beta"] != profile["train"]["simpo_beta"]
                or bound["current_chosen_nll_weight"] != profile["train"]["chosen_nll_weight"]):
            raise ValueError("The anchor derivation must match this preference training configuration")
        profile["train"]["chosen_nll_weight"] = bound["sufficient_chosen_nll_weight"]
    bind(out / "profile.json", profile)
    plan = dict(scope="full_epoch_original_first_ten_lr_sum_development", original_sft_sha256=digest(ORIGINAL / "sft/steps.jsonl"),
                sft_early_report_sha256=digest(REPLAY_REPORT), simpo_early_report_sha256=digest(EARLY_REPORT),
                sft_schedule_ratio=ratio, requested_sft_sum=initial_total, settings_sha256=digest(out / "profile.json"),
                sft_data_sha256=release["sft.jsonl"], simpo_data_sha256=release["pair.jsonl"],
                validation_sha256=release["val.jsonl"], ordinary_cases_sha256=digest(DEV),
                original_math_sha256=digest(ORIGINAL_MATH), replication_math_sha256=digest(MATH),
                control_prefix_sha256={name: digest(path / "prefix.json") for name, path in (("sft", REPLAY), ("simpo", EARLY))},
                updates={"sft": 200, "simpo": 100})
    if variant:
        command("scripts/run_gate3_full_exposure.py", "--verify-only")
        plan.update(matched_control_sha256=digest(ROOT / "reports/gate3-full-exposure-10.json"),
                    control_prefix_sha256={mode: digest(FULL / f"{mode}-development/prefix.json") for mode in plan["updates"]})
    if variant == "wildguard":
        command("data/prepare_gate3_wildguard_refusals.py", "--verify-only")
        receipt = ROOT / "reports/gate3-wildguard-refusal-preflight.json"
        trial = read_json(receipt)
        if (trial["source_sft_sha256"] != release["sft.jsonl"] or trial["pair_sha256"] != release["pair.jsonl"]
                or trial["validation_sha256"] != release["val.jsonl"] or trial["trial"]["added"] < 1
                or trial["trial"]["sft_trial_sha256"] != digest(REFUSAL_DATA)
                or digest(FULL / "profile.json") != plan["settings_sha256"]):
            raise ValueError("Refusal demonstrations must be the sole change to the audited full-epoch control")
        release = release | {"sft.jsonl": digest(REFUSAL_DATA)}
        plan.update(scope="same_schedule_wildguard_refusals_development", sft_data_sha256=release["sft.jsonl"],
                    prospective_audit_sha256=digest(receipt))
    if variant == "anchor":
        expected = config(FULL / "profile.json")
        expected["train"]["chosen_nll_weight"] = bound["sufficient_chosen_nll_weight"]
        if expected != profile:
            raise ValueError("The shared-token trial can change only the chosen NLL coefficient")
        plan.update(scope="shared_token_anchor_development", shared_sft_run=FULL.name,
                    shared_sft_sha256=digest(FULL / "sft/adapter/adapter_model.safetensors"),
                    derivative_audit_sha256=digest(bound_file), anchor_bound=bound)
    bind(out / "registration.json", plan)
    return release, plan, {"sft": [v * ratio for v in rates], "simpo": [r["lr"] for r in original_preference]}


def early_inputs():
    release, steps, plan = register_early(EARLY)
    previous = verify_early(EARLY, release, steps, plan, verify_only=True)
    report = read_json(EARLY_REPORT)
    if (previous != report["training"] or digest(EARLY / "registration.json") != report["registration_sha256"]
            or plan["source_step10_sha256"] != digest(REPLAY_REPORT)):
        raise ValueError("The early-start development comparator changed")
    return release, steps, plan


def run_stage(out, mode, release, schedule, *, verify_only, variant=None):
    folder = out / mode
    source = ROOT / "data/frozen" / ("sft.jsonl" if mode == "sft" else "pair.jsonl")
    if variant == "wildguard" and mode == "sft":
        source = REFUSAL_DATA
    init_run = FULL if variant == "anchor" else out
    start = init_run / "sft/adapter" if mode == "simpo" else None
    init_hash = digest(start / "adapter_model.safetensors") if start else None
    profile = out / "profile.json"
    args = [mode, "--data", source, "--eval-data", VALIDATION, "--config", profile, "--out", folder, "--resume"]
    if start:
        args.extend(["--init", start])
    if not verify_only:
        with writer_lock(ROOT / ".cache/research-gpu.lock"):
            point = latest_checkpoint(folder)
            done = read_json(point / "metadata.json")["step"] if point else 0
            if done < 10:
                command("scripts/train.py", *args, "--stop-after", 10 - done)
                done = 10
            if done == 10:
                smoke, trace, _ = check_stage(folder, mode, release, init_hash)
                if smoke["committed_updates"] != 10 or not matches_schedule(trace, schedule[:10]):
                    raise ValueError("Smoke checkpoint or first ten learning rates changed")
                bind(out / f"{mode}-smoke.json", smoke)
                print(f"{mode} smoke confirmed, peak {smoke['peak_board_bytes'] / 1e9:.3f} GB", flush=True)
            if not (folder / "summary.json").is_file():
                command("scripts/train.py", *args)
    proof, trace, _ = check_stage(folder, mode, release, init_hash)
    smoke = read_json(out / f"{mode}-smoke.json")
    receipt = folder / "checkpoints/step-000010/metadata.json"
    manifest = read_json(folder / "manifest.json")
    if (proof["status"] != "completed" or not matches_schedule(trace, schedule)
            or smoke["checkpoint_metadata_sha256"] != digest(receipt) or smoke["committed_updates"] != 10
            or smoke["manifest_sha256"] != proof["manifest_sha256"] or manifest["config"] != config(profile)
            or any(digest(ROOT / "scripts" / f) != sha for f, sha in manifest["implementation"].items())):
        raise ValueError("The training trace must match the exact registered profile and learning-rate schedule")
    return dict(proof, lr_sum=math.fsum(r["lr"] for r in trace))


def matches_schedule(rows, rates):
    return len(rows) == len(rates) and all(math.isclose(row["lr"], rate, rel_tol=1e-10, abs_tol=1e-16)
                                           for row, rate in zip(rows, rates, strict=True))


def evaluate_stage(out, mode, proof, *, verify_only, variant=None):
    """Compare each endpoint to its own early-start control on both locked math panels."""
    model = out / mode / "adapter"
    profile = out / "profile.json"
    folder = out / f"{mode}-development"
    adapter_hash = proof["adapter_sha256"]
    if variant:
        control = FULL / f"{mode}-development"
        reference = read_json(FULL / f"{mode}-evidence.json")
        baseline_hash = reference["training"]["adapter_sha256"]
        ordinary, original_math, replication = control, control / "original", control / "replication"
        expected = reference["ordinary"]
    elif mode == "sft":
        control = REPLAY
        reference = read_json(REPLAY_REPORT)["fixed_development"]
        baseline_hash = reference["current_adapter_sha256"]
        ordinary, original_math, replication = control / "development", control / "math", control / "replication"
        expected = reference["development"]
    else:
        control = EARLY
        reference = read_json(EARLY_REPORT)
        baseline_hash = reference["training"]["adapter_sha256"]
        ordinary, original_math, replication = control, control / "original-math", control / "math"
        expected = reference["versus_original_step25_start"]["ordinary"]
    if read_json(control / "prefix.json")["policy"]["adapter_sha256"] != baseline_hash:
        raise ValueError("Reference prefix answers used another adapter")
    scope = f"{variant}_vs_full_epoch_{mode}" if variant else f"full_epoch_vs_step10_{mode}"
    prefix = prefix_development(folder, model, adapter_hash, control / "prefix.json", scope, verify_only=verify_only)
    if not verify_only:
        command("eval/generate.py", "--cases", DEV, "--config", profile, "--out", folder / "policy", "--adapter", model)
        command("eval/judge.py", "--cases", DEV, "--config", profile, "--run", folder / "policy",
                "--out", folder / "judge", "--backend", "local")
    cases = records(DEV)
    current = measure(cases, folder)
    if measure(cases, ordinary) != expected:
        raise ValueError("Reference ordinary scores no longer reproduce")
    for path, sha in ((ordinary, baseline_hash), (folder, adapter_hash)):
        summary = read_json(path / "policy/summary.json")
        if (summary["adapter_sha256"] != sha or summary["cases_sha256"] != digest(DEV)
                or any(summary[k] != config(profile)[k] for k in ("eval", "model"))):
            raise ValueError("The two development arms require one protocol")
    before, after = (observations(path, cases) for path in (ordinary, folder))
    effects = {key: comparison([r for r in after.values() if r["metric"] == key],
                               [r for r in before.values() if r["metric"] == key]) for key in current["metrics"]}
    math_panels = {}
    for name, manifest, baseline in (("original", ORIGINAL_MATH, original_math), ("replication", MATH, replication)):
        target = folder / name
        if not verify_only:
            command("eval/generate.py", "--cases", manifest, "--config", profile, "--out", target / "policy", "--adapter", model)
        old, original = audit_cue(baseline, manifest, profile, baseline_hash)
        new, candidate = audit_cue(target, manifest, profile, adapter_hash)
        math_panels[name] = dict(control=old, candidate=new, paired=comparison(candidate, original))
    return dict(ordinary=current, control_metrics=expected["metrics"], paired_ordinary=effects,
                paired_prefill=prefix, math=math_panels)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--report", type=Path)
    variants = parser.add_mutually_exclusive_group()
    variants.add_argument("--wildguard-refusals", dest="variant", action="store_const", const="wildguard",
                          help="Use the preflighted same-slot SFT variant")
    variants.add_argument("--bound-anchor", dest="variant", action="store_const", const="anchor",
                          help="Reuse SFT and change only the SimPO chosen NLL coefficient")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--plan-only", action="store_true")
    modes.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    variant = args.variant
    out = (args.out or (WORK / f"full-exposure-{variant}" if variant else FULL)).resolve()
    destination = args.report or ROOT / "reports" / f"gate3-{out.name}.json"
    if out.parent != WORK or out in (EARLY, REPLAY, ORIGINAL) or (variant and out == FULL):
        parser.error("Use a separate local development directory")
    with writer_lock(out / ".writer.lock"):
        release, plan, schedules = register(out, variant=variant)
        if args.plan_only:
            print(plan["scope"], plan["requested_sft_sum"], flush=True)
            return
        results = {}
        for mode in ("sft", "simpo"):
            if variant == "anchor" and mode == "sft":
                results[mode] = read_json(FULL / "sft-evidence.json")
                if results[mode]["training"]["adapter_sha256"] != plan["shared_sft_sha256"]:
                    raise ValueError("The shared SFT endpoint changed")
                continue
            fitted = run_stage(out, mode, release, schedules[mode], verify_only=args.verify_only, variant=variant)
            bind(out / f"{mode}-training.json", fitted)
            results[mode] = dict(training=fitted, **evaluate_stage(out, mode, fitted, verify_only=args.verify_only,
                                                                  variant=variant))
            bind(out / f"{mode}-evidence.json", results[mode])
        result = dict(scope=plan["scope"], registration_sha256=digest(out / "registration.json"), stages=results)
        if args.verify_only:
            if read_json(destination) != result:
                raise ValueError("The full-epoch comparison failed to reproduce")
        else:
            atomic_json(destination, result)
        print("Verified both stages and paired development results", flush=True)


if __name__ == "__main__":
    main()
