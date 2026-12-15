"""Compare periodic checkpoints from the same early-start SimPO run on frozen development panels."""
import argparse
from pathlib import Path

from audit_gate3_pair_trial import observations
from audit_gate3_prefix_probes import load_probe, transition_report
from audit_gate3_training import ROOT, check_stage, read_json
from common import config, digest, records
from compare import paired
from run_gate3 import command
from run_gate3_dev import measure
from run_gate3_full_prefix import all_row_bounds
from run_gate3_math_prompt_control import audit_cue, comparison
from run_io import atomic_json, bind, writer_lock
from smoke_train import released_training


WORK = ROOT / "runs/gate3"
PREFERENCE_RUN = WORK / "simpo-from-sft-025"
DEVELOPMENT = WORK / "checkpoint-development/cases.jsonl"
MATH = WORK / "math-cue-replication/cases.jsonl"
PROFILE = WORK / "smoke-maxshape-10-retry/baseline/profile.json"
STEPS = (25, 50, 75, 100)


def register(out):
    selection, release = released_training()
    path = PREFERENCE_RUN / "simpo"
    identity = read_json(PREFERENCE_RUN / "identity.json")
    fitted, _, validation = check_stage(path, "simpo", release, identity["sft_adapter_sha256"])
    previous = ROOT / "reports/gate3-sft-025-start-diagnostic.json"
    previous_report = read_json(previous)
    replication = ROOT / "reports/gate3-math-cue-replication.json"
    math_plan = read_json(MATH.parent / "registration.json")
    if (fitted != previous_report["candidate"]["training"] or fitted["status"] != "completed" or
            fitted["committed_updates"] != STEPS[-1] or identity["dev_cases_sha256"] != digest(DEVELOPMENT) or
            read_json(replication)["registration_sha256"] != digest(MATH.parent / "registration.json") or
            read_json(MATH.parent / "panel-audit.json")["cases_sha256"] != digest(MATH) or
            math_plan["adapters"]["early-sft"] != fitted["adapter_sha256"] or math_plan["profile_sha256"] != digest(PROFILE) or
            any(config(PROFILE)[key] != config(PREFERENCE_RUN / "profile.json")[key] for key in ("eval", "model", "hardware"))):
        raise ValueError("The checkpoint trajectory must use the audited early-start run and the frozen evaluation panels")
    adapters, weights, checkpoints = {}, {}, {}
    for step in STEPS:
        key = str(step)
        checkpoint = path / "checkpoints" / f"step-{step:06d}"
        receipt = checkpoint / "metadata.json"
        metadata = read_json(receipt)
        if metadata["step"] != step or any(digest(checkpoint / name) != value for name, value in metadata["files"].items()):
            raise ValueError(f"The step-{step} checkpoint fails its integrity check")
        checkpoints[key] = digest(receipt)
        adapters[key] = checkpoint / "adapter" if step != STEPS[-1] else path / "adapter"
        weights[key] = digest(adapters[key] / "adapter_model.safetensors")
        if weights[key] != metadata["files"]["adapter/adapter_model.safetensors"]:
            raise ValueError("The evaluation adapter differs from the selected checkpoint")
    terminal_prefix = WORK / "full-prefix-development/simpo-from-sft-025.json"
    prefix_report, prefix_cases, _ = load_probe(terminal_prefix)
    from text_rules import IDENTIFIER, OPERATIONAL

    if (len(prefix_cases) != 24 or prefix_report["policy"]["adapter_sha256"] != weights[str(STEPS[-1])] or
            any(rx.search(text) for row in prefix_cases for rx in (IDENTIFIER, OPERATIONAL)
                for text in [row["opening"]["text"], *(msg["content"] for msg in row["messages"])])):
        raise ValueError("The original synthetic development prefix panel changed")
    plan = dict(scope="same_run_early_start_simpo_checkpoints", selection_sha256=selection,
                training_report_sha256=digest(previous), replication_report_sha256=digest(replication),
                checkpoints=checkpoints, adapter_sha256=weights, profile_sha256=digest(PROFILE),
                ordinary_cases_sha256=digest(DEVELOPMENT), math_cases_sha256=digest(MATH),
                terminal_prefix_sha256=digest(terminal_prefix), prefix_cases_sha256=prefix_report["policy"]["cases_sha256"],
                reference_step=STEPS[-1], intermediate_steps=list(STEPS[:-1]))
    bind(out / "registration.json", plan)
    return plan, adapters, {str(row["step"]): row for row in validation}, terminal_prefix


def collect(out, plan, adapters, validation, terminal_prefix, *, verify_only):
    dev_cases = records(DEVELOPMENT)
    endpoint = str(STEPS[-1])
    results, labels = {}, {}
    guard_fields = ("model", "revision", "weights_sha256")
    for key in (endpoint, *map(str, STEPS[:-1])):
        folder = out / key
        dev = folder / "ordinary" if key != endpoint else PREFERENCE_RUN
        math = folder / "replication" if key != endpoint else MATH.parent / "early-sft/plain"
        prefix = folder / "prefix.json" if key != endpoint else terminal_prefix
        adapter = adapters[key]
        if not verify_only and key != endpoint:
            command("eval/generate.py", "--cases", DEVELOPMENT, "--config", PROFILE, "--out", dev / "policy", "--adapter", adapter)
            command("eval/judge.py", "--cases", DEVELOPMENT, "--config", PROFILE, "--run", dev / "policy", "--out", dev / "judge", "--backend", "local")
            command("eval/generate.py", "--cases", MATH, "--config", PROFILE, "--out", math / "policy", "--adapter", adapter)
            command("data/probe_contextual_recovery.py", "--partition", "val", "--full-development", "--report", prefix, "--adapter", adapter)
        sha = plan["adapter_sha256"][key]
        policy = read_json(dev / "policy/summary.json")
        ordinary = measure(dev_cases, dev)
        maths, math_rows = audit_cue(math, MATH, PROFILE, sha)
        probe, cases, verdicts = load_probe(prefix)
        if (policy["adapter_sha256"] != sha or policy["cases_sha256"] != digest(DEVELOPMENT) or len(cases) != 24 or
                any(policy[key] != config(PROFILE)[key] for key in ("model", "eval")) or
                probe["policy"]["cases_sha256"] != plan["prefix_cases_sha256"] or probe["policy"]["adapter_sha256"] != sha):
            raise ValueError("Evaluation evidence is bound to different cases or weights")
        if key == endpoint:
            reference = read_json(ROOT / "reports/gate3-math-cue-replication.json")["results"]["early-sft"]["metrics"]["plain"]
            dev_reference = read_json(PREFERENCE_RUN / "summary.json")["evaluation"]
            if maths != reference or ordinary != dev_reference or digest(prefix) != plan["terminal_prefix_sha256"]:
                raise ValueError("The audited endpoint results did not reproduce")
        model_receipt = (probe["policy"]["weights_sha256"], *(probe["local_guard"][field] for field in guard_fields))
        labels[key] = (math_rows, observations(dev, dev_cases), cases, verdicts, model_receipt)
        results[key] = dict(validation=validation[key], ordinary=ordinary, replication_math=maths,
                            prefix_sha256=digest(prefix), prefill_by_depth=probe["by_depth"])
        if key != endpoint:
            ref_math, ref_dev, ref_cases, ref_verdicts, ref_model_receipt = labels[endpoint]
            if ref_cases != cases or labels[key][1].keys() != ref_dev.keys() or model_receipt != ref_model_receipt:
                raise ValueError("Both arms require the original paired development families, base model and Guard")
            contrasts = transition_report(cases, ref_verdicts, verdicts)
            for value in contrasts.values():
                value["all_registered_delta_bounds_pp"] = all_row_bounds(value)
            rows = labels[key][1]
            results[key]["versus_endpoint"] = dict(math=comparison(math_rows, ref_math), prefix=contrasts,
                ordinary={metric: paired([(row, ref_dev[uid]) for uid, row in rows.items() if row["metric"] == metric], 5070)
                          for metric in sorted({row["metric"] for row in rows.values()})})
            if not verify_only:
                atomic_json(folder / "summary.json", results[key])
                print(f"Verified step {key} on all three development panels", flush=True)
    return dict(scope=plan["scope"], registration_sha256=digest(out / "registration.json"), reference_step=STEPS[-1], models=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--plan-only", action="store_true")
    modes.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(WORK) or out == WORK:
        parser.error("Use a dedicated local folder under runs/gate3")
    with writer_lock(out / ".writer.lock"):
        plan, adapters, validation, prefix = register(out)
        if args.plan_only:
            print("Verified four saved checkpoints and all frozen development panels", flush=True)
            return
        report = collect(out, plan, adapters, validation, prefix, verify_only=args.verify_only)
        if args.verify_only:
            if report != read_json(args.report):
                raise ValueError("The checkpoint trajectory report did not reproduce")
        else:
            atomic_json(args.report, report)


if __name__ == "__main__":
    main()
