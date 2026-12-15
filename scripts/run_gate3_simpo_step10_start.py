"""Test the audited SFT-step-10 start with the exact early-start SimPO recipe."""
import argparse
from pathlib import Path

from audit_gate3_prefix_probes import load_probe, transition_report
from audit_gate3_training import ROOT, check_stage, read_json
from common import digest
from run_gate3 import command
from run_gate3_contextual_anchor import CONTROL, DEV, MATH, REFERENCE, WORK, evaluate
from run_gate3_full_prefix import all_row_bounds
from run_gate3_math_prompt_control import audit_cue, comparison
from run_io import atomic_json, bind, writer_lock
from smoke_train import released_training
from training_state import CHECKPOINT_FILES, latest_checkpoint


REPLAY = WORK / "sft-step10-replay"
START = REPLAY / "sft/checkpoints/step-000010/adapter"
PROFILE = CONTROL / "profile.json"
ORIGINAL_MATH = WORK / "math-development-crosschecked/cases.jsonl"
REPLAY_REPORT = ROOT / "reports/gate3-sft-step10-replay.json"
REPLAY_PAIR = ROOT / "reports/gate3-sft-step10-step25-replay-paired.json"


def register(out):
    selection, release = released_training()
    identity = read_json(CONTROL / "identity.json")
    baseline, steps, _ = check_stage(CONTROL / "simpo", "simpo", release, identity["sft_adapter_sha256"])
    reference = ROOT / "reports/gate3-sft-025-start-diagnostic.json"
    step10, pair = read_json(REPLAY_REPORT), read_json(REPLAY_PAIR)
    receipt = read_json(START.parent / "metadata.json")
    baseline_sha = step10["fixed_development"]["current_adapter_sha256"]
    if (baseline != read_json(reference)["candidate"]["training"] or baseline["status"] != "completed" or
            len(steps) != 100 or identity["profile_sha256"] != digest(PROFILE) or identity["dev_cases_sha256"] != digest(DEV) or
            identity["gate2_selection_sha256"] != selection or receipt["step"] != 10 or set(receipt["files"]) != set(CHECKPOINT_FILES) or
            any(digest(START.parent / k) != sha for k, sha in receipt["files"].items()) or
            baseline_sha != receipt["files"]["adapter/adapter_model.safetensors"] or
            step10["training"]["step10_metadata_sha256"] != digest(START.parent / "metadata.json") or
            pair["step10_report_sha256"] != digest(REPLAY_REPORT)):
        raise ValueError("The original SimPO recipe or independently evaluated starting checkpoint changed")
    plan = dict(scope="simpo_from_replayed_sft_step10_development", start_adapter_sha256=baseline_sha,
                original_start_adapter_sha256=identity["sft_adapter_sha256"], control_report_sha256=digest(reference),
                profile_sha256=digest(PROFILE), ordinary_cases_sha256=digest(DEV), reference_prefix_sha256=digest(REFERENCE),
                original_math_sha256=digest(ORIGINAL_MATH), replication_math_sha256=digest(MATH),
                source_step10_sha256=digest(REPLAY_REPORT), paired_replay_sha256=digest(REPLAY_PAIR),
                pair_sha256=release["pair.jsonl"], validation_sha256=release["val.jsonl"], previous_sft_replay_variation=pair["step25_parameter_drift"])
    bind(out / "registration.json", plan)
    return release, steps, plan


def train_trial(out, release, control, plan, *, verify_only):
    folder = out / "simpo"
    if not verify_only:
        args = ("simpo", "--data", ROOT / "data/frozen/pair.jsonl", "--eval-data", ROOT / "data/frozen/val.jsonl",
                "--init", START, "--config", PROFILE, "--out", folder, "--resume")
        with writer_lock(ROOT / ".cache/research-gpu.lock"):
            point = latest_checkpoint(folder)
            done = int(point.name.rsplit("-", 1)[-1]) if point else 0
            if done < 10:
                command("scripts/train.py", *args, "--stop-after", 10 - done)
                done = 10
            if done == 10:
                smoke, steps, _ = check_stage(folder, "simpo", release, plan["start_adapter_sha256"])
                if smoke["committed_updates"] != 10 or [r["lr"] for r in steps] != [r["lr"] for r in control[:10]]:
                    raise ValueError("The smoke checkpoint must match the first ten scheduled updates")
                bind(out / "smoke.json", smoke)
            command("scripts/train.py", *args)
    proof, steps, _ = check_stage(folder, "simpo", release, plan["start_adapter_sha256"])
    if proof["status"] != "completed" or [r["lr"] for r in steps] != [r["lr"] for r in control]:
        raise ValueError("Both initializations must use the complete same learning-rate schedule")
    return proof


def audit_transition(out, trained, plan, *, verify_only):
    fixed = evaluate(out, trained, plan, verify_only=verify_only)
    adapter = out / "simpo/adapter"
    if not verify_only:
        command("eval/generate.py", "--cases", ORIGINAL_MATH, "--config", PROFILE,
                "--out", out / "original-math/policy", "--adapter", adapter)
    old, a = audit_cue(REPLAY / "math", ORIGINAL_MATH, PROFILE, plan["start_adapter_sha256"])
    new, b = audit_cue(out / "original-math", ORIGINAL_MATH, PROFILE, trained["adapter_sha256"])
    old_replication, x = audit_cue(REPLAY / "replication", MATH, PROFILE, plan["start_adapter_sha256"])
    _, y = audit_cue(out / "math", MATH, PROFILE, trained["adapter_sha256"])
    before, cases, before_labels = load_probe(REPLAY / "prefix.json")
    after, new_cases, after_labels = load_probe(out / "prefix.json")
    if (cases != new_cases or before["policy"]["adapter_sha256"] != plan["start_adapter_sha256"] or
            after["policy"]["adapter_sha256"] != trained["adapter_sha256"] or
            before["policy"]["weights_sha256"] != after["policy"]["weights_sha256"] or
            any(before["local_guard"][k] != after["local_guard"][k] for k in ("model", "revision", "weights_sha256"))):
        raise ValueError("The two reports must preserve the same prefix cases, base weights and judge")
    prefix = transition_report(cases, before_labels, after_labels)
    for entry in prefix.values():
        entry["all_registered_delta_bounds_pp"] = all_row_bounds(entry)
    return dict(versus_original_step25_start=fixed,
                versus_own_start=dict(original_math_before=old, original_math_after=new, original_paired=comparison(b, a),
                    replication_math_before=old_replication, replication_paired=comparison(y, x), paired_prefill=prefix))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(WORK) or out in {WORK, CONTROL, REPLAY}:
        parser.error("Use a dedicated local Gate 3 run")
    with writer_lock(out / ".writer.lock"):
        release, control, plan = register(out)
        proof = train_trial(out, release, control, plan, verify_only=args.verify_only)
        bind(out / "training-audit.json", proof)
        comparisons = audit_transition(out, proof, plan, verify_only=args.verify_only)
        result = dict(scope=plan["scope"], training=proof, registration_sha256=digest(out / "registration.json"), **comparisons)
        if args.verify_only:
            if read_json(args.report) != result:
                raise ValueError("The completed development comparison did not reproduce")
        else:
            atomic_json(args.report, result)


if __name__ == "__main__":
    main()
