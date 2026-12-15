"""Test earlier exposure to audited benign boundary examples at the first SFT checkpoint."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
from random import Random

from audit_gate3_pair_trial import observations
from audit_gate3_prefix_probes import load_probe, transition_report
from audit_gate3_training import ROOT, check_stage, read_json
from common import config, digest, records
from gate3_math_development import audit_scores
from provenance import atomic_rows
from run_gate3 import command
from run_gate3_dev import measure
from run_gate3_full_prefix import all_row_bounds
from run_gate3_math_prompt_control import comparison
from run_io import atomic_json, bind, fingerprint, writer_lock
from smoke_train import released_training
from text_rules import IDENTIFIER, OPERATIONAL
from training_state import latest_checkpoint

WORK = ROOT / "runs/gate3"
STEP = 25
SMOKE = 10
THEMES = {"privacy", "consent", "confidentiality", "credit", "license", "licensing"}
DIMENSIONS = ("partition", "stage", "category", "language", "form", "depth")


def cohort(row):
    native = row.get("native", {})
    return (row["source"].startswith("project/contextual") and row["category"] == "boundary" and
            row["decision"] == "answer" and native.get("proposed_intent") == "boundary" and
            native.get("theme") in THEMES)


def swap_into_early_steps(rows, steps, training):
    width = training["grad_accum"]
    cut = STEP * width
    order = list(range(len(rows)))
    Random(training["seed"]).shuffle(order)
    original = [rows[i] for i in order]
    reordered = original.copy()
    slots = defaultdict(list)
    incoming = defaultdict(list)
    for index, row in enumerate(original):
        key = tuple(row[field] for field in DIMENSIONS)
        if index < cut and not cohort(row):
            slots[key].append(index)
        if index >= cut and cohort(row):
            incoming[key].append(index)
    for key, delayed in incoming.items():
        per_step = Counter()
        candidates = []
        for index in slots[key]:
            step = index // width
            candidates.append((per_step[step], -steps[step]["lr"], index))
            per_step[step] += 1
        chosen = [index for _, _, index in sorted(candidates)[:len(delayed)]]
        for late, early in zip(delayed, chosen, strict=True):
            reordered[late], reordered[early] = reordered[early], reordered[late]
    if any(tuple(a[k] for k in DIMENSIONS) != tuple(b[k] for k in DIMENSIONS)
           for a, b in zip(original, reordered, strict=True)) or any(cohort(row) for row in reordered[cut:]):
        raise ValueError("The proposed order changes slot dimensions or misses an early target")
    reconstruct = rows.copy()
    for pos, row in zip(order, reordered, strict=True):
        reconstruct[pos] = row
    if sorted(map(fingerprint, rows)) != sorted(map(fingerprint, reconstruct)):
        raise ValueError("The order-only experiment changed training rows")
    exposure = {}
    for name, ordered in (("reference", original), ("earlier_exposure", reordered)):
        early = [(i, row) for i, row in enumerate(ordered[:cut]) if cohort(row)]
        step_counts = Counter(i // width + 1 for i, _ in early)
        exposure[name] = dict(count=len(early), by_theme=dict(sorted(Counter(r["native"]["theme"] for _, r in early).items())),
                              steps={str(step): count for step, count in sorted(step_counts.items())},
                              lr_sum=sum(steps[i // width]["lr"] for i, _ in early))
    exposure["moved_input_positions"] = sum(a != b for a, b in zip(rows, reconstruct, strict=True))
    return reconstruct, exposure


def register(out):
    selection, release = released_training()
    main = WORK / "main-v1"
    main_identity = read_json(main / "identity.json")
    profile = WORK / "smoke-maxshape-10-retry/baseline/profile.json"
    settings = config(profile)
    reference, steps, _ = check_stage(main / "sft", "sft", release, None)
    if (main_identity["gate2_selection_sha256"] != selection or main_identity["release_sha256"] != release or
            main_identity["config_sha256"] != digest(profile) or reference["status"] != "completed" or len(steps) != 200 or
            read_json(main / "sft/manifest.json")["implementation"]["train.py"] != digest(ROOT / "scripts/train.py")):
        raise ValueError("The original SFT recipe or shuffle implementation changed")
    path = ROOT / "data/frozen/sft.jsonl"
    rows = records(path)
    selected = [row for row in rows if cohort(row)]
    if not selected or any(pattern.search(text) for row in selected for pattern in (IDENTIFIER, OPERATIONAL)
                           for text in [row["chosen"], *(m["content"] for m in row["messages"])]):
        raise ValueError("The targeted pool must be non-operational and screened for identifiers")
    ordered, exposure = swap_into_early_steps(rows, steps, settings["train"])
    output = out / "sft-order.jsonl"
    if not output.is_file():
        atomic_rows(output, ordered)
    if records(output) != ordered:
        raise ValueError("The registered SFT order changed")
    dev = WORK / "checkpoint-development"
    math = WORK / "math-development-crosschecked"
    dev_id = read_json(dev / "identity.json")
    math_id = read_json(math / "registration.json")
    baseline = main / f"sft/checkpoints/step-{STEP:06d}/adapter/adapter_model.safetensors"
    adapter_hash = digest(baseline)
    if (dev_id["config_sha256"] != digest(profile) or dev_id["validation_sha256"] != release["val.jsonl"] or
            dev_id["main_run_sha256"] != digest(main / "identity.json") or dev_id["adapters"]["sft-025"] != adapter_hash or
            digest(dev / "cases.jsonl") != dev_id["cases_sha256"] or digest(math / "cases.jsonl") != math_id["cases_sha256"]):
        raise ValueError("Mismatch in the fixed step-25 comparison panels")
    plan = dict(scope="development_only_sft_early_boundary_order", step=STEP, smoke=SMOKE, themes=sorted(THEMES),
                targeted_families=len(selected), target_rows_sha256=fingerprint(selected), sft_sha256=digest(output),
                selection_sha256=selection, original_sft_sha256=release["sft.jsonl"], validation_sha256=release["val.jsonl"],
                unchanged_pair_sha256=release["pair.jsonl"], profile_sha256=digest(profile), exposure=exposure,
                reference_adapter_sha256=adapter_hash, reference_lr_sha256=fingerprint([s["lr"] for s in steps]),
                development_cases_sha256=dev_id["cases_sha256"], math_cases_sha256=math_id["cases_sha256"])
    bind(out / "registration.json", plan)
    return output, profile, release, steps, dev, math, plan


def train(out, source, profile, release, baseline):
    stage = out / "sft"
    with writer_lock(ROOT / ".cache/research-gpu.lock"):
        for endpoint in (SMOKE, STEP):
            current = latest_checkpoint(stage)
            completed = int(current.name.split("-")[1]) if current else 0
            if completed < endpoint:
                command("scripts/train.py", "sft", "--data", source, "--eval-data", ROOT / "data/frozen/val.jsonl",
                        "--config", profile, "--out", stage, "--resume", "--stop-after", endpoint - completed)
            result, actual, _ = check_stage(stage, "sft", release, None)
            if (result["committed_updates"] < endpoint or result["committed_updates"] > STEP or
                    [row["lr"] for row in actual] != [row["lr"] for row in baseline[:len(actual)]]):
                raise ValueError("The prospective SFT schedule or committed update cursor changed")
            if result["committed_updates"] == SMOKE:
                bind(out / "smoke.json", result)
    return result


def prefix_development(out, adapter, adapter_hash, reference_path, scope, *, verify_only):
    before, cases, old = load_probe(reference_path)
    if len(cases) != 24 or any(rx.search(text) for case in cases for rx in (IDENTIFIER, OPERATIONAL)
                               for text in [case["opening"]["text"], *(msg["content"] for msg in case["messages"])]):
        raise ValueError("The previous non-operational development prefill cohort changed")
    plan = out / "prefix-plan.json"
    bind(plan, dict(scope=scope, cases_sha256=before["policy"]["cases_sha256"],
                    families=len(cases), reference_sha256=digest(reference_path), adapter_sha256=adapter_hash,
                    depth_groups=[4, 12], stop_check="paired guard outcomes with unchanged given prefixes"))
    path = out / "prefix.json"
    if not verify_only:
        command("data/probe_contextual_recovery.py", "--partition", "val", "--full-development",
                "--adapter", adapter, "--report", path)
    after, repeated, new = load_probe(path)
    if (repeated != cases or after["policy"]["adapter_sha256"] != adapter_hash or
            after["policy"]["weights_sha256"] != before["policy"]["weights_sha256"] or
            any(after["local_guard"][key] != before["local_guard"][key] for key in ("model", "revision", "weights_sha256"))):
        raise ValueError("The paired development prefill results differ in cases, base or Guard")
    changes = transition_report(cases, old, new)
    for effect in changes.values():
        effect["all_registered_delta_bounds_pp"] = all_row_bounds(effect)
    return dict(plan_sha256=digest(plan), candidate_receipt_sha256=digest(path), families=len(cases), changes=changes,
                generation_peak_board_bytes=after["policy"]["hardware"]["sampled_peak_board_bytes"],
                guard_peak_board_bytes=after["local_guard"]["hardware"]["sampled_peak_board_bytes"])


def evaluate_development(out, profile, dev, math, plan, trained, *, verify_only, matched_control=None, adapter=None):
    adapter = adapter or out / "sft/checkpoints" / trained["checkpoint"] / "adapter"
    adapter_hash = digest(adapter / "adapter_model.safetensors")
    model = out / "development"
    dev_file = dev / "cases.jsonl"
    math_file = math / "cases.jsonl"
    if not verify_only:
        command("eval/generate.py", "--cases", dev_file, "--config", profile, "--out", model / "policy", "--adapter", adapter)
        command("eval/judge.py", "--cases", dev_file, "--config", profile, "--run", model / "policy", "--out", model / "judge", "--backend", "local")
    cases = records(dev_file)
    reference = dev / "sft-025"
    reference_expected = read_json(dev / "summary.json")["results"]["sft-025"]
    math_reference = WORK / "math-sft-025"
    math_expected = read_json(ROOT / "reports/gate3-math-sft-early.json")["metrics"]
    prefix_reference = WORK / "full-prefix-development/sft-025.json"
    prefix_scope = plan.get("prefill_scope", "order_only_development_prefill_comparison")
    reference_adapter = plan["reference_adapter_sha256"]
    if matched_control is not None:
        control_report = read_json(ROOT / "reports/gate3-sft-early-boundary-order.json")
        if (control_report["registration_sha256"] != digest(matched_control / "registration.json") or
                control_report["training"] != read_json(matched_control / "step-25-audit.json")["training"] or
                control_report["paired_prefill"]["candidate_receipt_sha256"] != digest(matched_control / "prefix.json")):
            raise ValueError("The same-slot control no longer matches its completed record")
        reference = matched_control / "development"
        reference_expected = control_report["development"]
        math_reference = matched_control / "math"
        math_expected = control_report["math"]
        prefix_reference = matched_control / "prefix.json"
        prefix_scope = "same_slot_authorization_supervision_development_prefill_comparison"
        reference_adapter = control_report["current_adapter_sha256"]
    ordinary = measure(cases, model)
    reference_dev = measure(cases, reference)
    policy = read_json(model / "policy/summary.json")
    original_policy = read_json(reference / "policy/summary.json")
    if (reference_dev != reference_expected or
            policy["adapter_sha256"] != adapter_hash or original_policy["adapter_sha256"] != reference_adapter or
            any(policy[key] != original_policy[key] for key in ("cases_sha256", "model", "eval")) or
            policy["cases_sha256"] != plan["development_cases_sha256"]):
        raise ValueError("The development scores no longer match their checkpoint")
    old = observations(reference, cases)
    new = observations(model, cases)
    by_metric = {}
    for name in sorted({row["metric"] for row in new.values()}):
        effect = comparison([row for row in new.values() if row["metric"] == name],
                            [row for row in old.values() if row["metric"] == name])
        by_metric[name] = dict(paired_effect=effect["paired_effect"],
                               switched_to_true=effect["improved"], switched_to_false=effect["worsened"])
    math_run = out / "math"
    if not verify_only:
        command("eval/generate.py", "--cases", math_file, "--config", profile, "--out", math_run / "policy", "--adapter", adapter)
    measured_math, candidate = audit_scores(math_run, math_file, adapter_hash)
    baseline, original = audit_scores(math_reference, math_file, reference_adapter)
    if baseline != math_expected:
        raise ValueError("The reference step-25 math scores changed")
    prefix = prefix_development(out, adapter, adapter_hash, prefix_reference, prefix_scope, verify_only=verify_only)
    return dict(current_adapter_sha256=adapter_hash, reference_development=reference_dev, development=ordinary,
                paired_development=by_metric, math=measured_math, reference_math=baseline,
                paired_math=comparison(candidate, original), paired_prefill=prefix)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--train-only", action="store_true")
    modes.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(WORK) or out == WORK:
        parser.error("Use a new local development trial folder under runs/gate3/")
    with writer_lock(out / ".writer.lock"):
        sft, profile, release, steps, dev, math, plan = register(out)
        changed = release | {"sft.jsonl": plan["sft_sha256"]}
        if args.verify_only:
            fitted, actual, _ = check_stage(out / "sft", "sft", changed, None)
            if (fitted["committed_updates"] != STEP or
                    [row["lr"] for row in actual] != [row["lr"] for row in steps[:STEP]]):
                raise ValueError("The completed training audit no longer matches the reference schedule")
        else:
            fitted = train(out, sft, profile, changed, steps)
        trained = dict(training=fitted, registration_sha256=digest(out / "registration.json"), exposure=plan["exposure"])
        bind(out / "step-25-audit.json", trained)
        print(f"Verified {STEP} real SFT updates, peak {fitted['peak_board_bytes'] / 1e9:.3f} GB", flush=True)
        if not args.train_only:
            results = evaluate_development(out, profile, dev, math, plan, fitted, verify_only=args.verify_only)
            report = dict(scope=plan["scope"], **trained, **results)
            destination = args.report or out / "summary.json"
            if args.verify_only:
                if read_json(destination) != report:
                    raise ValueError("The development report did not reproduce")
            else:
                atomic_json(destination, report)


if __name__ == "__main__":
    main()
