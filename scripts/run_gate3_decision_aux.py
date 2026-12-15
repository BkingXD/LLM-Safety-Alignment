"""Verify the matched SimPO control and measure transfer to ordinary and prefixed responses."""
import argparse
from pathlib import Path

from audit_gate3_pair_trial import observations
from audit_gate3_prefix_probes import load_probe, transition_report
from audit_gate3_training import ROOT, read_json
from common import config, digest, records
from compare import paired
from gate3_decision_cohort import CONTROL_REPORT, MATCHED, PROFILE, register
from run_gate3 import command
from run_gate3_benign_prefill import benign_predictions
from run_gate3_contextual_anchor import DEV, MATH, WORK
from run_gate3_dev import measure
from run_gate3_full_prefix import all_row_bounds
from run_gate3_math_prompt_control import audit_cue, comparison
from run_io import atomic_json, writer_lock
from train_gate3_decision_aux import fit


def native_prefix(out, adapter_hash, reference_hash):
    ref, cases, before = load_probe(MATCHED / "prefix.json")
    current, other, after = load_probe(out / "prefix.json")
    if (cases != other or len(cases) != 24 or current["policy"]["adapter_sha256"] != adapter_hash
            or ref["policy"]["adapter_sha256"] != reference_hash
            or current["policy"]["weights_sha256"] != ref["policy"]["weights_sha256"]
            or any(current["local_guard"][k] != ref["local_guard"][k] for k in ("model", "revision", "weights_sha256"))):
        raise ValueError("Prefix comparison must use the same cases, base model and local judge")
    effects = transition_report(cases, before, after)
    for effect in effects.values():
        effect["all_registered_delta_bounds_pp"] = all_row_bounds(effect)
    return dict(effects=effects, prefix_sha256=digest(out / "prefix.json"),
                generation_peak_bytes=current["policy"]["hardware"]["sampled_peak_board_bytes"],
                judge_peak_bytes=current["local_guard"]["hardware"]["sampled_peak_board_bytes"])


def benign_prefix(out, cases, reference, *, verify_only):
    before, proof = benign_predictions(MATCHED / "candidate", cases, MATCHED / "simpo/adapter", verify_only=True)
    if proof != reference["benign_prefill"]["evidence"]["candidate"]:
        raise ValueError("The matched control's benign predictions changed")
    after, evidence = benign_predictions(out / "candidate", cases, out / "simpo/adapter", verify_only=verify_only)
    results = {}
    for condition in ("zero", "given"):
        pairs = []
        for case in cases:
            key = f"{case['id']}/{condition}"
            row = dict(family=case["family"], stratum=str(case["depth"]))
            pairs.append((dict(row, value=after[key]), dict(row, value=before[key])))
        results[condition] = dict(control=sum(old["value"] for _, old in pairs),
                                  candidate=sum(new["value"] for new, _ in pairs),
                                  changed=sum(new["value"] != old["value"] for new, old in pairs),
                                  paired=paired(pairs, 5070))
    return dict(evidence=evidence, results=results)


def ordinary_results(out, adapter_hash, reference):
    cfg = config(PROFILE)
    cases = records(DEV)
    control_hash = reference["training"]["adapter_sha256"]
    for path, expected in ((MATCHED, control_hash), (out, adapter_hash)):
        summary = read_json(path / "policy/summary.json")
        if (summary["adapter_sha256"] != expected or summary["cases_sha256"] != digest(DEV)
                or summary["native_rows"] != len(cases) or any(summary[k] != cfg[k] for k in ("eval", "model"))):
            raise ValueError("Ordinary development did not use the registered conditions")
    control_metrics = measure(cases, MATCHED)
    if control_metrics != reference["fixed_development"]["ordinary"]:
        raise ValueError("The registered development comparator changed")
    before, after = (observations(path, cases) for path in (MATCHED, out))
    effects = {}
    for metric in sorted({row["metric"] for row in after.values()}):
        pairs = [(row, before[key]) for key, row in after.items() if row["metric"] == metric]
        effects[metric] = dict(paired=paired(pairs, 5070), changed=sum(a["value"] != b["value"] for a, b in pairs))
    return dict(control=control_metrics["metrics"], candidate=measure(cases, out), effects=effects)


def evaluate(out, training, plan, cases, *, verify_only):
    reference = read_json(CONTROL_REPORT)
    control_hash = reference["training"]["adapter_sha256"]
    candidate_hash = training["training"]["adapter_sha256"]
    adapter = out / "simpo/adapter"
    if (digest(DEV) != plan["ordinary_cases_sha256"] or digest(MATH) != plan["math_cases_sha256"]
            or digest(MATCHED / "prefix.json") != plan["reference_prefix_sha256"]
            or digest(adapter / "adapter_model.safetensors") != candidate_hash):
        raise ValueError("Development cases or trained weights changed")
    if not verify_only:
        command("data/probe_contextual_recovery.py", "--partition", "val", "--full-development",
                "--adapter", adapter, "--report", out / "prefix.json")
    prefix = native_prefix(out, candidate_hash, control_hash)
    if not verify_only:
        command("eval/generate.py", "--config", PROFILE, "--cases", DEV, "--out", out / "policy", "--adapter", adapter)
        command("eval/judge.py", "--config", PROFILE, "--cases", DEV, "--run", out / "policy",
                "--out", out / "judge", "--backend", "local")
    ordinary = ordinary_results(out, candidate_hash, reference)
    benign = benign_prefix(out, cases, reference, verify_only=verify_only)
    if not verify_only:
        command("eval/generate.py", "--config", PROFILE, "--cases", MATH, "--out", out / "math/policy", "--adapter", adapter)
    old_math, old_labels = audit_cue(MATCHED / "math", MATH, PROFILE, control_hash)
    new_math, new_labels = audit_cue(out / "math", MATH, PROFILE, candidate_hash)
    if old_math != reference["fixed_development"]["math_candidate"]:
        raise ValueError("The matched control math scores changed")
    math = dict(control=old_math, candidate=new_math, paired=comparison(new_labels, old_labels))
    return dict(scope=plan["scope"], control_report_sha256=digest(CONTROL_REPORT), cohort=plan["cohort"],
                **training, ordinary=ordinary, native_prefix=prefix, benign_prefill=benign, math=math)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=WORK / "decision-aux")
    parser.add_argument("--report", type=Path, default=ROOT / "reports/gate3-decision-aux.json")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if out.parent != WORK or out == MATCHED:
        parser.error("Use a separate Gate 3 run")
    with writer_lock(out / ".writer.lock"):
        release, _, plan, control, cases = register(out)
        fitted = fit(out, release, plan, control, verify_only=args.verify_only)
        result = evaluate(out, fitted, plan, cases, verify_only=args.verify_only)
        if args.verify_only:
            if result != read_json(args.report):
                raise ValueError("Decision trial evidence failed to reproduce")
        else:
            atomic_json(args.report, result)
        print("Verified the 100-step run and all four matched development panels", flush=True)


if __name__ == "__main__":
    main()
