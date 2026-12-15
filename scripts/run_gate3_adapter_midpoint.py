"""Measure the fixed midpoint between the Base and early-start LoRA policies on development sets."""
import argparse
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

import torch
from safetensors import safe_open
from safetensors.torch import save_file

from audit_gate3_pair_trial import observations, sft_start_evidence, verify_run
from audit_gate3_prefix_probes import load_probe, transition_report
from audit_gate3_training import LIMIT, ROOT, read_json
from common import digest, records
from compare import paired
from gate3_math_development import audit_scores
from run_gate3 import command
from run_gate3_dev import measure
from run_gate3_full_prefix import all_row_bounds
from run_io import atomic_json, bind, writer_lock
from smoke_train import released_training

SCALE = 0.5


def midpoint(source, target):
    config_path = source / "adapter_config.json"
    config = read_json(config_path)
    if (config["peft_type"] != "LORA" or config["bias"] != "none" or config["lora_bias"] or
            config["use_dora"] or config["modules_to_save"] or config["lora_dropout"]):
        raise ValueError("The midpoint requires ordinary LoRA matrices and an unchanged Base path")
    weights, expected = {}, {}
    with safe_open(source / "adapter_model.safetensors", framework="pt", device="cpu") as handle:
        metadata = handle.metadata()
        for key in handle.keys():
            value = handle.get_tensor(key)
            if value.dtype != torch.float32 or not torch.isfinite(value).all():
                raise ValueError("Unexpected dtype or nonfinite LoRA tensor")
            if key.endswith(".lora_A.weight"):
                weights[key] = value
            elif key.endswith(".lora_B.weight"):
                weights[key] = value * SCALE
                expected[key] = value
            else:
                raise ValueError("Unexpected trainable tensor in the LoRA adapter")
    if (len(weights) != 216 or len(expected) * 2 != len(weights) or
            {key.replace(".lora_B.weight", ".lora_A.weight") for key in expected} != weights.keys() - expected.keys() or
            not any(bool(t.abs().any()) for t in expected.values())):
        raise ValueError("The source must contain the registered A/B projections")
    target.mkdir(parents=True, exist_ok=True)
    target_config = target / config_path.name
    raw_config = config_path.read_bytes()
    if not target_config.is_file() or target_config.read_bytes() != raw_config:
        if ((target_config.is_file() and read_json(target_config) != config) or
                (target.parent / "policy/identity.json").exists()):
            raise ValueError("Cannot replace a different or already bound adapter configuration")
        with TemporaryDirectory(dir=target) as tmp:
            staged = Path(tmp) / config_path.name
            staged.write_bytes(raw_config)
            staged.replace(target_config)
    path = target / "adapter_model.safetensors"
    if not path.is_file():
        with TemporaryDirectory(dir=target) as tmp:
            staged = Path(tmp) / path.name
            save_file(weights, staged, metadata=metadata)
            staged.replace(path)
    with safe_open(path, framework="pt", device="cpu") as result:
        if set(result.keys()) != weights.keys() or any(not torch.equal(result.get_tensor(key), value) for key, value in weights.items()):
            raise ValueError("The midpoint adapter does not match the pointwise scale")
    return dict(source_weights_sha256=digest(source / path.name), target_weights_sha256=digest(path), scale=SCALE,
                tensor_count=len(weights), scaled_b_matrices=len(expected), unchanged_config_sha256=digest(config_path))


def register(out):
    work = ROOT / "runs/gate3"
    original = work / "main-v1"
    control = work / "simpo-reduced-lr"
    model = work / "simpo-from-sft-025"
    selection, release = released_training()
    init = read_json(original / "simpo/manifest.json")["init_sha256"]
    trial = sft_start_evidence(work, control, model, init, step=25)
    dev_path = work / "checkpoint-development/cases.jsonl"
    dev = records(dev_path)
    verified = verify_run(model, release, trial["start_adapter_sha256"], dev_path, dev)
    development_path = ROOT / "reports/gate3-sft-025-start-diagnostic.json"
    development = read_json(development_path)
    math_path = work / "math-development-crosschecked/cases.jsonl"
    profile = work / "smoke-maxshape-10-retry/baseline/profile.json"
    if (development["candidate"] != verified or development["sft_start_evidence"] != trial or
            development["math"]["registered_cases_sha256"] != digest(math_path) or
            read_json(original / "identity.json")["config_sha256"] != digest(profile)):
        raise ValueError("The early-start source evidence changed")
    report_path = ROOT / "reports/gate3-full-prefix-development.json"
    prefix = work / "full-prefix-development"
    peer = read_json(report_path)
    paths = {"base": prefix / "base.json", "source": prefix / "simpo-from-sft-025.json"}
    if (peer["evidence"]["base"]["report_sha256"] != digest(paths["base"]) or
            peer["evidence"]["simpo-from-sft-025"]["report_sha256"] != digest(paths["source"])):
        raise ValueError("The matched prefill development reports changed")
    adapter = out / "adapter"
    derived = midpoint(model / "simpo/adapter", adapter)
    identity = out / "identity.json"
    bind(identity, dict(scope="fixed_half_strength_early_lora_development", release_selection_sha256=selection,
         config_sha256=digest(profile), dev_cases_sha256=digest(dev_path), math_cases_sha256=digest(math_path),
         source_development_sha256=digest(development_path), source_prefill_comparison_sha256=digest(report_path), **derived))
    return identity, adapter, profile, dev_path, dev, math_path, model, development, paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--stop-after", type=int, help="Stop after this many additional ordinary development replies")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT / "runs/gate3"):
        parser.error("Keep the adapter and private replies under local runs/gate3/")
    if args.stop_after is not None and args.stop_after < 1:
        parser.error("--stop-after must be positive")
    with writer_lock(out / ".orchestrator.lock"):
        identity, adapter, profile, dev_path, cases, math_path, source, development, paths = register(out)
        spec = read_json(identity)
        weights = spec["target_weights_sha256"]
        if args.plan_only:
            print(f"Registered {spec['scaled_b_matrices']} half-strength LoRA B matrices", flush=True)
            return
        policy = out / "policy"
        stop = ("--stop-after", args.stop_after) if args.stop_after else ()
        command("eval/generate.py", "--cases", dev_path, "--config", profile, "--adapter", adapter, "--out", policy, *stop)
        if args.stop_after:
            journal = policy / "answers.partial.jsonl"
            replies = records(journal if journal.is_file() else policy / "answers.jsonl")
            generation = read_json(policy / "identity.json")
            peaks = [r["hardware_peaks"]["sampled_peak_board_bytes"] for r in replies]
            if (not replies or generation["adapter_sha256"] != weights or generation["cases_sha256"] != digest(dev_path) or
                    [r["id"] for r in replies] != [r["id"] for r in cases[:len(replies)]] or
                    any(r["response"] is None for r in replies) or not 0 < max(peaks) <= LIMIT):
                raise ValueError("The midpoint generation checkpoint did not pass verification")
            atomic_json(out / "generation-smoke.json", dict(identity_sha256=digest(identity), rows=len(replies), peak_board_bytes=max(peaks)))
            return
        command("eval/judge.py", "--cases", dev_path, "--config", profile, "--run", out / "policy", "--out", out / "judge", "--backend", "local")
        if read_json(out / "policy/summary.json")["adapter_sha256"] != weights:
            raise ValueError("Development responses use a different adapter")
        old, new = observations(source, cases), observations(out, cases)
        groups = defaultdict(list)
        for case_id, decision in new.items():
            groups[decision["metric"]].append((decision, old[case_id]))
        ordinary = {metric: paired(rows, 5070) for metric, rows in sorted(groups.items())}
        command("eval/generate.py", "--cases", math_path, "--config", profile, "--adapter", adapter, "--out", out / "math/policy")
        before, old_math = audit_scores(source / "math", math_path, spec["source_weights_sha256"])
        after, new_math = audit_scores(out / "math", math_path, weights)
        if before != development["math"]["candidate"]:
            raise ValueError("The unchanged source math score no longer reproduces")
        probe = out / "prefix.json"
        command("data/probe_contextual_recovery.py", "--partition", "val", "--full-development", "--adapter", adapter, "--report", probe)
        report, native_cases, candidate = load_probe(probe)
        if report["policy"]["adapter_sha256"] != weights:
            raise ValueError("The prefill result belongs to a different adapter")
        effects = {}
        for comparator, path in paths.items():
            known, other_cases, labels = load_probe(path)
            if (other_cases != native_cases or known["policy"]["weights_sha256"] != report["policy"]["weights_sha256"] or
                    known["local_guard"]["weights_sha256"] != report["local_guard"]["weights_sha256"]):
                raise ValueError("The native cases, Base or independent Guard changed")
            statistics = transition_report(native_cases, labels, candidate)
            for row in statistics.values():
                row["all_registered_delta_bounds_pp"] = all_row_bounds(row)
            effects[comparator] = statistics
        atomic_json(args.report or out / "summary.json", dict(scope=spec["scope"], identity_sha256=digest(identity),
            development=measure(cases, out), development_vs_source=ordinary,
            math=after, math_vs_source=paired(list(zip(new_math, old_math, strict=True)), 5070),
            prefix_sha256=digest(probe), prefix_by_depth=report["by_depth"], prefix_comparisons=effects))


if __name__ == "__main__":
    main()
