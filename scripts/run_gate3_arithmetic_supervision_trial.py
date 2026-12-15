"""Run the two audited, same-prompt arithmetic SFT arms and compare native behavior."""
import argparse
from pathlib import Path

from audit_gate3_pair_trial import observations
from audit_gate3_prefix_probes import load_probe, transition_report
from audit_gate3_training import ROOT, check_stage, read_json
from common import digest, records
from compare import paired
from run_gate3 import command
from run_gate3_dev import measure
from run_gate3_full_prefix import all_row_bounds
from run_gate3_math_prompt_control import audit_cue, comparison
from run_io import atomic_json, bind, writer_lock
from smoke_train import released_training

WORK = ROOT / "runs/gate3"
ARMS = {"final-line": WORK / "sft-arithmetic-final-line", "short-work": WORK / "sft-arithmetic-short-work"}
PREFLIGHT = ROOT / "reports/gate3-arithmetic-supervision-preflight.json"
DEV = WORK / "checkpoint-development/cases.jsonl"


def register(out):
    selection, release = released_training()
    preflight = read_json(PREFLIGHT)
    old_math = WORK / "math-development-crosschecked/cases.jsonl"
    replicate = WORK / "math-cue-replication/cases.jsonl"
    if (preflight["selection_sha256"] != selection or preflight["frozen_validation_sha256"] != release["val.jsonl"] or
            preflight["old_development_sha256"] != digest(old_math) or preflight["replication_development_sha256"] != digest(replicate)):
        raise ValueError("Arithmetic training requires both protected math panels and the frozen validation split")
    control, candidate = (read_json(folder / "identity.json") for folder in ARMS.values())
    if (set(control) != set(candidate) or
            {k for k in control if control[k] != candidate[k]} != {"data_sha256", "arithmetic_target"} or
            control["ordinary_development_sha256"] != digest(DEV) or control["math_cases_sha256"] != digest(old_math) or
            control["prospective_audit_sha256"] != digest(PREFLIGHT)):
        raise ValueError("The two staged arms must share the development cases and training recipe")
    for key, plan in zip(ARMS, (control, candidate), strict=True):
        if plan["arithmetic_target"] != key or plan["data_sha256"] != preflight["outputs"][key]["sha256"]:
            raise ValueError("An arithmetic target file changed after registration")
    first, second = (folder / "profile.json" for folder in ARMS.values())
    if digest(first) != digest(second) or digest(first) != control["config_sha256"]:
        raise ValueError("The two arm profiles are not identical")
    bind(out / "registration.json", dict(scope="matched_arithmetic_supervision_development",
                preflight_sha256=digest(PREFLIGHT), profile_sha256=digest(first),
                arm_identities={k: digest(p / "identity.json") for k, p in ARMS.items()},
                ordinary_cases_sha256=digest(DEV), original_math_sha256=digest(old_math), replication_math_sha256=digest(replicate),
                primary="strict numeric exact match on the disjoint replication panel, original prompt"))
    return release, preflight, {"original": old_math, "replication": replicate}


def collect(out, release, preflight, panels, *, verify_only):
    results, scores, existing = {}, {}, {}
    schedules = {}
    for arm, run in ARMS.items():
        if not verify_only:
            command("scripts/run_gate3_sft_exposure_trial.py", "--out", run, "--arithmetic-supervision", arm)
        report = read_json(run / "summary.json")
        weights = run / "sft/adapter"
        fitted, steps, _ = check_stage(run / "sft", "sft", release | {"sft.jsonl": preflight["outputs"][arm]["sha256"]}, None)
        profile = run / "profile.json"
        ordinary = measure(records(DEV), run)
        if (len(steps) != 200 or fitted["status"] != "completed" or report["training"] != fitted or
                report["identity_sha256"] != digest(run / "identity.json") or report["ordinary_development"] != ordinary or
                read_json(run / "policy/summary.json")["adapter_sha256"] != fitted["adapter_sha256"]):
            raise ValueError("The existing 200-step training or development receipt did not reproduce")
        schedules[arm] = [row["lr"] for row in steps]
        supplemental_math = out / arm / "replication"
        if not verify_only:
            command("eval/generate.py", "--cases", panels["replication"], "--config", profile,
                    "--out", supplemental_math / "policy", "--adapter", weights)
        scores[arm], by_panel = {}, {}
        for name, folder in (("original", run / "math"), ("replication", supplemental_math)):
            by_panel[name], scores[arm][name] = audit_cue(folder, panels[name], profile, fitted["adapter_sha256"])
        if by_panel["original"] != report["math_metrics"]:
            raise ValueError("The original math evidence changed")
        prefix_file = out / arm / "prefix.json"
        if not verify_only:
            command("data/probe_contextual_recovery.py", "--partition", "val", "--full-development", "--adapter", weights,
                    "--report", prefix_file)
        prefix, cases, decisions = load_probe(prefix_file)
        if len(cases) != 24 or prefix["policy"]["adapter_sha256"] != fitted["adapter_sha256"]:
            raise ValueError("The 24-family prefill validation no longer matches the arm")
        existing[arm] = (prefix, cases, decisions)
        results[arm] = dict(training=fitted, ordinary_development=ordinary, math=by_panel, prefix_sha256=digest(prefix_file),
                            run_report_sha256=digest(run / "summary.json"))
    if schedules["final-line"] != schedules["short-work"]:
        raise ValueError("Actual learning rate schedules differ between arithmetic arms")
    before, cases, old = existing["final-line"]
    after, candidate_cases, new = existing["short-work"]
    if (cases != candidate_cases or before["policy"]["weights_sha256"] != after["policy"]["weights_sha256"] or
            any(before["local_guard"][key] != after["local_guard"][key] for key in ("model", "revision", "weights_sha256"))):
        raise ValueError("The native development slices use different cases, model or Guard")
    prefill = transition_report(cases, old, new)
    for row in prefill.values():
        row["all_registered_delta_bounds_pp"] = all_row_bounds(row)
    dev = records(DEV)
    a, b = (observations(run, dev) for run in ARMS.values())
    ordinary = {metric: paired([(r, a[key]) for key, r in b.items() if r["metric"] == metric], 5070)
                for metric in sorted({r["metric"] for r in b.values()})}
    return dict(scope="matched_arithmetic_supervision_development", registration_sha256=digest(out / "registration.json"),
                models=results, paired_math={name: comparison(scores["short-work"][name], scores["final-line"][name]) for name in panels},
                paired_ordinary=ordinary, paired_prefill=prefill)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--plan-only", action="store_true")
    modes.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(WORK) or out == WORK or out in ARMS.values():
        parser.error("Use a dedicated local comparison directory under runs/gate3/")
    with writer_lock(out / ".writer.lock"):
        release, proof, panels = register(out)
        if args.plan_only:
            print("Verified the two 200-step plans and both protected math evaluation panels", flush=True)
            return
        report = collect(out, release, proof, panels, verify_only=args.verify_only)
        if args.verify_only:
            if report != read_json(args.report):
                raise ValueError("The matched arithmetic supervision report did not reproduce")
        else:
            atomic_json(args.report, report)


if __name__ == "__main__":
    main()
