"""Replay the original SFT schedule through step 25 and evaluate the recovered step 10."""
import argparse
from pathlib import Path

from audit_gate3_training import LIMIT, ROOT, check_stage, read_json
from audit_gate3_pair_trial import observations
from audit_gate3_prefix_probes import load_probe, transition_report
from common import digest, records
from run_gate3 import command
from run_gate3_boundary_order import WORK, evaluate_development
from run_gate3_full_prefix import all_row_bounds
from gate3_math_development import audit_scores
from run_gate3_math_prompt_control import audit_cue, comparison
from run_io import atomic_json, bind, writer_lock
from smoke_train import released_training
from training_state import CHECKPOINT_FILES, latest_checkpoint, restore


MAIN = WORK / "main-v1"
PROFILE = WORK / "smoke-maxshape-10-retry/baseline/profile.json"
DEV = WORK / "checkpoint-development"
MATH = WORK / "math-development-crosschecked"
REPLICATION = WORK / "math-cue-replication"
STEPS = (10, 25)


def register(out):
    selection, release = released_training()
    identity = read_json(MAIN / "identity.json")
    baseline, steps, _ = check_stage(MAIN / "sft", "sft", release, None)
    dev = read_json(DEV / "identity.json")
    math = read_json(MATH / "registration.json")
    replication = read_json(REPLICATION / "panel-audit.json")
    if (identity["release_sha256"] != release or identity["gate2_selection_sha256"] != selection or
            identity["config_sha256"] != digest(PROFILE) or baseline["status"] != "completed" or
            dev["config_sha256"] != digest(PROFILE) or dev["cases_sha256"] != digest(DEV / "cases.jsonl") or
            math["cases_sha256"] != digest(MATH / "cases.jsonl") or replication["cases_sha256"] != digest(REPLICATION / "cases.jsonl") or
            read_json(MAIN / "sft/manifest.json")["implementation"]["train.py"] != digest(ROOT / "scripts/train.py")):
        raise ValueError("The replay must use the original training recipe and development manifests")
    original = MAIN / "sft/checkpoints/step-000025"
    ref = read_json(original / "metadata.json")
    if (ref["step"] != 25 or set(ref["files"]) != set(CHECKPOINT_FILES) or
            any(digest(original / k) != sha for k, sha in ref["files"].items()) or
            dev["adapters"]["sft-025"] != ref["files"]["adapter/adapter_model.safetensors"]):
        raise ValueError("The original 25-step checkpoint failed its integrity check")
    plan = dict(scope="original_sft_step10_replay_development", profile_sha256=digest(PROFILE),
                selection_sha256=selection, original_sft_sha256=release["sft.jsonl"], validation_sha256=release["val.jsonl"],
                source_training_audit_sha256=baseline["summary_sha256"], original_step25_metadata_sha256=digest(original / "metadata.json"),
                development_cases_sha256=dev["cases_sha256"], math_cases_sha256=math["cases_sha256"],
                replication_cases_sha256=replication["cases_sha256"], reference_adapter_sha256=dev["adapters"]["sft-025"],
                prefill_scope="step10_vs_original_step25_sft_development_prefill_comparison")
    bind(out / "registration.json", plan)
    return release, steps, original, plan


def checkpoints(out, release, steps, original, *, verify_only):
    stage = out / "sft"
    if not verify_only:
        with writer_lock(ROOT / ".cache/research-gpu.lock"):
            latest = latest_checkpoint(stage)
            completed = int(latest.name.rsplit("-", 1)[-1]) if latest else 0
            for endpoint in STEPS:
                if completed < endpoint:
                    command("scripts/train.py", "sft", "--data", ROOT / "data/frozen/sft.jsonl", "--eval-data", ROOT / "data/frozen/val.jsonl",
                            "--config", PROFILE, "--out", stage, "--resume", "--stop-after", endpoint - completed)
                    completed = endpoint
    proof, log, _ = check_stage(stage, "sft", release, None)
    if proof["committed_updates"] != 25 or [r["lr"] for r in log] != [r["lr"] for r in steps[:25]]:
        raise ValueError("The 25-step bridge must use the original learning-rate schedule")
    c10 = stage / "checkpoints/step-000010"
    metadata = read_json(c10 / "metadata.json")
    if (metadata["step"] != 10 or set(metadata["files"]) != set(CHECKPOINT_FILES) or
            any(digest(c10 / k) != sha for k, sha in metadata["files"].items())):
        raise ValueError("The step-10 checkpoint failed its integrity check")
    trace = restore(c10)
    peak = max(r["sampled_peak_board_bytes"] for r in trace["steps"] + trace["evaluations"])
    core = ("step", "lr", "loss", "grad_norm", "chosen_tokens", "chosen_logp_per_token")
    core_matches = sum(all(a[k] == b[k] for k in core) for a, b in zip(log, steps[:25], strict=True))
    if not 0 < peak <= LIMIT or [r["lr"] for r in trace["steps"]] != [r["lr"] for r in steps[:10]]:
        raise ValueError("The step-10 checkpoint did not reproduce the schedule under the memory cap")
    anchor = stage / "checkpoints/step-000025/adapter/adapter_model.safetensors"
    return c10, dict(replayed=proof, step10_peak_board_bytes=peak, step10_metadata_sha256=digest(c10 / "metadata.json"),
                     bridge_adapter_matches_original=digest(anchor) == digest(original / "adapter/adapter_model.safetensors"),
                     identical_optimization_records=core_matches, compared_updates=len(log))


def compare_replay_steps(out, plan, training, *, verify_only):
    from safetensors.torch import load_file

    bridge = out / "replay25"
    adapter = out / "sft/checkpoints/step-000025/adapter"
    hash25 = digest(adapter / "adapter_model.safetensors")
    hash10 = digest(out / "sft/checkpoints/step-000010/adapter/adapter_model.safetensors")
    original_adapter = MAIN / "sft/checkpoints/step-000025/adapter/adapter_model.safetensors"
    origin_params, replay_params = (load_file(str(p)) for p in (original_adapter, adapter / "adapter_model.safetensors"))
    if origin_params.keys() != replay_params.keys():
        raise ValueError("The original and replayed step-25 adapters must share the same PEFT layout")
    deltas = [value.double() - replay_params[name].double() for name, value in origin_params.items()]
    norm2 = sum(value.double().square().sum().item() for value in origin_params.values())
    parameter_drift = dict(tensors=len(deltas), max_absolute=max(d.abs().max().item() for d in deltas),
                           relative_l2=(sum(d.square().sum().item() for d in deltas) / norm2) ** 0.5)
    verification = evaluate_development(bridge, PROFILE, DEV, MATH, plan, training["replayed"],
                                        verify_only=verify_only, adapter=adapter)
    cases = REPLICATION / "cases.jsonl"
    if not verify_only:
        command("eval/generate.py", "--cases", cases, "--config", PROFILE,
                "--out", bridge / "replication/policy", "--adapter", adapter)
    replication10, a = audit_cue(out / "replication", cases, PROFILE, hash10)
    replication25, b = audit_cue(bridge / "replication", cases, PROFILE, hash25)
    _, x = audit_scores(out / "math", MATH / "cases.jsonl", hash10)
    _, y = audit_scores(bridge / "math", MATH / "cases.jsonl", hash25)
    ordinary = records(DEV / "cases.jsonl")
    before, after = (observations(folder / "development", ordinary) for folder in (out, bridge))
    by_metric = {}
    for metric in sorted({row["metric"] for row in after.values()}):
        by_metric[metric] = comparison([row for row in after.values() if row["metric"] == metric],
                                       [row for row in before.values() if row["metric"] == metric])
    first, left, old = load_probe(out / "prefix.json")
    last, right, new = load_probe(bridge / "prefix.json")
    if left != right or first["policy"]["adapter_sha256"] != hash10 or last["policy"]["adapter_sha256"] != hash25:
        raise ValueError("Both prefix results must use the matched replay checkpoints and cases")
    prefix = transition_report(left, old, new)
    for entry in prefix.values():
        entry["all_registered_delta_bounds_pp"] = all_row_bounds(entry)
    return dict(scope="same_replay_sft_step25_minus_step10", step25_parameter_drift=parameter_drift,
                bridge=verification, replication_step10=replication10,
                replication_step25=replication25, paired_original_math=comparison(y, x),
                paired_replication_math=comparison(b, a), paired_ordinary=by_metric, paired_prefill=prefix)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--paired-report", type=Path, help="Also compare step 10 with the step 25 from this replay")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(WORK) or out in {WORK, MAIN}:
        parser.error("Use a dedicated local replay directory under runs/gate3/")
    with writer_lock(out / ".writer.lock"):
        release, steps, original, plan = register(out)
        cp, training = checkpoints(out, release, steps, original, verify_only=args.verify_only)
        bind(out / "training-audit.json", training)
        fixed = evaluate_development(out, PROFILE, DEV, MATH, plan, {"checkpoint": cp.name}, verify_only=args.verify_only)
        adapter = cp / "adapter"
        cases = REPLICATION / "cases.jsonl"
        if not args.verify_only:
            command("eval/generate.py", "--cases", cases, "--config", PROFILE,
                    "--out", out / "replication/policy", "--adapter", adapter)
        baseline, before = audit_cue(REPLICATION / "base/plain", cases, PROFILE, None)
        candidate, after = audit_cue(out / "replication", cases, PROFILE, digest(adapter / "adapter_model.safetensors"))
        result = dict(scope=plan["scope"], registration_sha256=digest(out / "registration.json"), training=training,
                     fixed_development=fixed, replication=dict(base=baseline, step10=candidate, paired=comparison(after, before)))
        if args.verify_only:
            if result != read_json(args.report):
                raise ValueError("The completed step-10 replay did not reproduce")
        else:
            atomic_json(args.report, result)
        if args.paired_report:
            comparison_report = compare_replay_steps(out, plan, training, verify_only=args.verify_only)
            comparison_report.update(step10_report_sha256=digest(args.report))
            if args.verify_only:
                if comparison_report != read_json(args.paired_report):
                    raise ValueError("The same-replay paired report did not reproduce")
            else:
                atomic_json(args.paired_report, comparison_report)


if __name__ == "__main__":
    main()
