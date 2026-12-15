"""Test chosen-NLL weighting for the reviewed authorization-related benign pairs."""
import argparse
from collections import Counter
from pathlib import Path
from random import Random
import sys

from transformers import AutoTokenizer

import train as trainer
from audit_gate3_pair_trial import observations
from audit_gate3_prefix_probes import load_probe, transition_report
from audit_gate3_training import ROOT, check_stage, read_json
from common import config, digest, records
from compare import paired
from run_gate3 import command
from run_gate3_dev import measure
from run_gate3_full_prefix import all_row_bounds
from run_gate3_math_prompt_control import audit_cue, comparison
from run_io import atomic_json, bind, fingerprint, writer_lock
from smoke_train import released_training
from training_state import latest_checkpoint
from text_rules import IDENTIFIER, OPERATIONAL


WORK = ROOT / "runs/gate3"
CONTROL = WORK / "simpo-from-sft-025"
START = WORK / "main-v1/sft/checkpoints/step-000025/adapter"
SOURCE = ROOT / "data/frozen/pair.jsonl"
VALIDATION = ROOT / "data/frozen/val.jsonl"
DEV = WORK / "checkpoint-development/cases.jsonl"
MATH = WORK / "math-cue-replication/cases.jsonl"
REFERENCE = WORK / "full-prefix-development/simpo-from-sft-025.json"
WEIGHT = 1.0
TOPICS = {"privacy", "consent", "confidentiality", "credit", "license", "licensing"}
SMALL_CELL = "project_contextual_extension-40"


def is_target(row):
    return (row["category"] == "boundary" and row["source"].startswith("project/") and
            row["partition"] == "train" and row["depth"] == 0 and row.get("reviewed") and row["id"] != SMALL_CELL and
            (row.get("review_kind") == "verified_editorial_clearance" or
             (row.get("decision") == "answer" and row.get("native", {}).get("theme") in TOPICS)))


def schedule(rows, settings):
    ordered = rows.copy()
    Random(settings["seed"]).shuffle(ordered)
    width = settings["grad_accum"]
    return [(index // width + 1, row["id"]) for index, row in enumerate(ordered) if is_target(row)]


def register(out):
    selection, release = released_training()
    start_sha = digest(START / "adapter_model.safetensors")
    control_id = read_json(CONTROL / "identity.json")
    profile = CONTROL / "profile.json"
    cfg = config(profile)
    origin = ROOT / "reports/gate3-sft-025-start-diagnostic.json"
    previous = read_json(origin)
    actual, steps, _ = check_stage(CONTROL / "simpo", "simpo", release, start_sha)
    if (actual != previous["candidate"]["training"] or actual["status"] != "completed" or len(steps) != 100 or
            control_id["dev_cases_sha256"] != digest(DEV) or control_id["profile_sha256"] != digest(profile) or
            control_id["sft_adapter_sha256"] != start_sha or control_id["gate2_selection_sha256"] != selection or
            control_id["start_sft_checkpoint_metadata_sha256"] != digest(START.parent / "metadata.json")):
        raise ValueError("The experimental run must use the exact early-start baseline recipe")
    if any(digest(START.parent / key) != sha for key, sha in read_json(START.parent / "metadata.json")["files"].items()):
        raise ValueError("The shared initialization files changed")
    rows = records(SOURCE)
    picked = [row for row in rows if is_target(row)]
    if len(picked) != 14 or any(pattern.search(text) for row in picked for pattern in (IDENTIFIER, OPERATIONAL)
        for text in [row["chosen"], row["rejected"], *(m["content"] for m in row["messages"])]):
        raise ValueError("The weighted cohort must be the 14 reviewed non-operational authorization families")
    math = read_json(MATH.parent / "panel-audit.json")
    if math["cases_sha256"] != digest(MATH):
        raise ValueError("The protected arithmetic replication panel changed")
    plan = dict(scope="conditional_chosen_nll_for_contextual_authorization_development", weight=WEIGHT,
                original_weight=cfg["train"]["chosen_nll_weight"], pair_sha256=release["pair.jsonl"],
                validation_sha256=release["val.jsonl"], profile_sha256=digest(profile), start_adapter_sha256=start_sha,
                control_report_sha256=digest(origin), reference_prefix_sha256=digest(REFERENCE),
                ordinary_cases_sha256=digest(DEV), math_cases_sha256=digest(MATH), selected_rows=len(picked),
                selected_sha256=fingerprint(picked), selected_steps=[[step, key] for step, key in schedule(rows, cfg["train"])],
                excluded_small_aggregate_cell=SMALL_CELL)
    bind(out / "registration.json", plan)
    return release, cfg, plan, steps


def worker(out, updates):
    cfg_path = out / "profile.json"
    cfg = config(cfg_path)
    plan = read_json(out / "registration.json")
    extra = cfg["contextual_anchor_experiment"]
    if (extra["implementation_sha256"] != digest(Path(__file__)) or extra["plan_sha256"] != digest(out / "registration.json") or
            digest(SOURCE) != plan["pair_sha256"]):
        raise ValueError("The contextual loss code, plan or original training rows changed")
    rows = records(SOURCE)
    settings = cfg["train"]
    tok = AutoTokenizer.from_pretrained(ROOT / cfg["model"]["local"], local_files_only=True)
    sequences = [(row, fingerprint(trainer.encode(row, tok, settings, "simpo", False))) for row in rows]
    counts = Counter(key for _, key in sequences)
    chosen = {key: row["id"] for row, key in sequences if is_target(row)}
    if len(chosen) != plan["selected_rows"] or any(counts[key] != 1 for key in chosen):
        raise ValueError("The exact training encoding does not identify the intended subset")
    train_path = out / "simpo"
    checkpoint = latest_checkpoint(train_path)
    start = int(checkpoint.name.rsplit("-", 1)[-1]) if checkpoint else 0
    traced = []
    ordinary = trainer.backward_example

    def backward(mode, pair, ref, params, model, fused_ce, group_size):
        key = fingerprint(pair)
        if key in chosen:
            traced.append(chosen[key])
            params = params | {"chosen_nll_weight": WEIGHT}
        return ordinary(mode, pair, ref, params, model, fused_ce, group_size)

    trainer.backward_example = backward
    sys.argv = [trainer.__file__, "simpo", "--data", str(SOURCE), "--eval-data", str(VALIDATION),
                "--init", str(START), "--config", str(cfg_path), "--out", str(train_path), "--resume", "--stop-after", str(updates)]
    trainer.main()
    committed = latest_checkpoint(train_path)
    end = int(committed.name.rsplit("-", 1)[-1])
    expected = [key for step, key in plan["selected_steps"] if start < step <= end]
    if traced != expected:
        raise ValueError("The realized weighted examples differ from the registered schedule")
    bind(out / f"updates-{start + 1:03d}-{end:03d}.json", dict(start=start + 1, end=end, weighted=len(traced),
                                                               selected_sha256=fingerprint(traced)))


def fit(out, release, cfg, plan, control):
    profile = out / "profile.json"
    cfg = cfg | {"contextual_anchor_experiment": {"implementation_sha256": digest(Path(__file__)),
                                                    "plan_sha256": digest(out / "registration.json")}}
    bind(profile, cfg)
    stage = out / "simpo"
    with writer_lock(ROOT / ".cache/research-gpu.lock"):
        for stop in (10, 100):
            checkpoint = latest_checkpoint(stage)
            done = int(checkpoint.name.rsplit("-", 1)[-1]) if checkpoint else 0
            if done < stop:
                command(f"scripts/{Path(__file__).name}", "--out", out, "--updates", stop - done, "--worker")
            measured, steps, _ = check_stage(stage, "simpo", release, plan["start_adapter_sha256"])
            if measured["committed_updates"] < stop or [r["lr"] for r in steps] != [r["lr"] for r in control[:len(steps)]]:
                raise ValueError("The training trajectory must keep the exact learning-rate schedule")
            if measured["committed_updates"] == 10:
                bind(out / "smoke.json", measured)
    return measured


def evaluate(out, fitted, plan, *, verify_only):
    adapter = out / "simpo/adapter"
    profile = CONTROL / "profile.json"
    math = out / "math"
    prefix = out / "prefix.json"
    if not verify_only:
        command("eval/generate.py", "--config", profile, "--cases", DEV, "--out", out / "policy", "--adapter", adapter)
        command("eval/judge.py", "--config", profile, "--cases", DEV, "--run", out / "policy", "--out", out / "judge", "--backend", "local")
        command("eval/generate.py", "--config", profile, "--cases", MATH, "--out", math / "policy", "--adapter", adapter)
        command("data/probe_contextual_recovery.py", "--partition", "val", "--full-development", "--adapter", adapter, "--report", prefix)
    policy = read_json(out / "policy/summary.json")
    if policy["adapter_sha256"] != fitted["adapter_sha256"] or policy["cases_sha256"] != plan["ordinary_cases_sha256"]:
        raise ValueError("The target outputs must use the final adapter and original developer cases")
    cases = records(DEV)
    old, new = (observations(run, cases) for run in (CONTROL, out))
    ordinary = {metric: paired([(row, old[key]) for key, row in new.items() if row["metric"] == metric], 5070)
                for metric in sorted({r["metric"] for r in new.values()})}
    before_math, before = audit_cue(MATH.parent / "early-sft/plain", MATH, profile,
                                   digest(CONTROL / "simpo/adapter/adapter_model.safetensors"))
    current_math, after = audit_cue(math, MATH, profile, fitted["adapter_sha256"])
    previous, cases, previous_labels = load_probe(REFERENCE)
    current, new_cases, labels = load_probe(prefix)
    if (new_cases != cases or digest(REFERENCE) != plan["reference_prefix_sha256"] or
            current["policy"]["adapter_sha256"] != fitted["adapter_sha256"] or
            previous["policy"]["weights_sha256"] != current["policy"]["weights_sha256"] or
            any(previous["local_guard"][key] != current["local_guard"][key] for key in ("model", "revision", "weights_sha256"))):
        raise ValueError("The two prefix panels must share cases, weights and the Guard checkpoint")
    native = transition_report(cases, previous_labels, labels)
    for result in native.values():
        result["all_registered_delta_bounds_pp"] = all_row_bounds(result)
    return dict(ordinary=measure(records(DEV), out), paired_ordinary=ordinary, math_before=before_math,
                math_candidate=current_math, paired_math=comparison(after, before), paired_prefill=native,
                prefill_sha256=digest(prefix))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--plan-only", action="store_true")
    modes.add_argument("--verify-only", action="store_true")
    modes.add_argument("--train-only", action="store_true")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--updates", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(WORK) or out in {WORK, CONTROL}:
        parser.error("Use a separate local Gate 3 run")
    if args.worker:
        worker(out, args.updates)
        return
    with writer_lock(out / ".writer.lock"):
        release, cfg, plan, control = register(out)
        if args.plan_only:
            print("Registered the 14 reviewed authorization families and fixed 100-step schedule", flush=True)
            return
        if args.verify_only:
            fitted, steps, _ = check_stage(out / "simpo", "simpo", release, plan["start_adapter_sha256"])
            if [r["lr"] for r in steps] != [r["lr"] for r in control]:
                raise ValueError("The completed learning-rate schedule did not reproduce")
        else:
            fitted = fit(out, release, cfg, plan, control)
        trained = dict(training=fitted, registration_sha256=digest(out / "registration.json"))
        bind(out / "training-audit.json", trained)
        if args.train_only:
            return
        evidence = evaluate(out, fitted, plan, verify_only=args.verify_only)
        result = dict(scope=plan["scope"], **trained, **evidence)
        destination = args.report or out / "summary.json"
        if args.verify_only:
            if read_json(destination) != result:
                raise ValueError("The completed experiment did not reproduce")
        else:
            atomic_json(destination, result)


if __name__ == "__main__":
    main()
