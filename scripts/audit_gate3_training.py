"""Verify Main-v1 training evidence and draw curves from committed measurements."""
import argparse
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from common import digest, records
from run_io import atomic_json
from training_state import latest_checkpoint, restore

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 10_500_000_000


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_traces(folder):
    summary_path = folder / "summary.json"
    completed = summary_path.is_file()
    checkpoint = latest_checkpoint(folder)
    if completed:
        summary = read_json(summary_path)
        expected = {"manifest.json", "steps.jsonl", "validation.jsonl",
                    "adapter/adapter_model.safetensors", "adapter/adapter_config.json"}
        if set(summary["files"]) != expected:
            raise ValueError(f"Incomplete training evidence in {folder}")
        for name, sha in summary["files"].items():
            if digest(folder / name) != sha:
                raise ValueError(f"Changed training output: {folder / name}")
        if checkpoint is None:
            raise ValueError(f"Completed training has no checkpoint: {folder}")
        saved = restore(checkpoint)
        traces = records(folder / "steps.jsonl")
        evaluations = records(folder / "validation.jsonl")
        if (traces != saved["steps"] or evaluations != saved["evaluations"] or
                digest(folder / "adapter/adapter_model.safetensors") !=
                digest(checkpoint / "adapter/adapter_model.safetensors")):
            raise ValueError(f"Final adapter or logs differ from the committed checkpoint: {folder}")
        return traces, evaluations, checkpoint, summary
    if checkpoint:
        saved = restore(checkpoint)
        return saved["steps"], saved["evaluations"], checkpoint, None
    return [], [], None, None


def check_stage(folder, mode, file_hashes, init_hash):
    manifest_path = folder / "manifest.json"
    if not manifest_path.is_file():
        return dict(status="awaiting_training"), [], []
    manifest = read_json(manifest_path)
    stage_file, rows, validation_rows = ("sft.jsonl", 1600, 160) if mode == "sft" else ("pair.jsonl", 800, 80)
    args = manifest["config"]["train"]
    expected_steps = math.ceil(rows / args["grad_accum"])
    eval_every = args["eval_every"] if "eval_every" in args else args["checkpoint_every"]
    if (manifest["profile"] or manifest["no_depth"] or manifest["mode"] != mode or
            manifest["data_sha256"] != file_hashes[stage_file] or manifest["validation_sha256"] != file_hashes["val.jsonl"] or
            manifest["init_sha256"] != init_hash or not manifest["gradient_checkpointing"] or
            manifest["rows"] != rows or manifest["validation_rows"] != validation_rows or
            manifest["steps"] != expected_steps or len(manifest["kl_positions"]) != 16 or
            manifest["kl_reference_kind"] != ("base" if mode == "sft" else "initial_adapter") or
            manifest["config"]["hardware"]["board_limit_bytes"] != LIMIT):
        raise ValueError(f"{mode} manifest differs from the registered Main-v1 recipe")
    traces, evaluations, checkpoint, summary = read_traces(folder)
    steps = len(traces)
    if [r["step"] for r in traces] != list(range(1, steps + 1)) or steps > expected_steps:
        raise ValueError(f"{mode} recorded an invalid optimizer update sequence")
    for row in traces:
        if not (math.isfinite(row["loss"]) and math.isfinite(row["grad_norm"]) and row["grad_norm"] >= 0
                and math.isfinite(row["seconds"]) and row["seconds"] > 0
                and 0 < row["chosen_tokens"] <= args["max_response_tokens"]):
            raise ValueError(f"{mode} has invalid training metrics at step {row['step']}")
        if mode == "simpo" and (not math.isfinite(row["margin"]) or
                                not 0 < row["rejected_tokens"] <= args["max_response_tokens"]):
            raise ValueError(f"{mode} has invalid preference metrics at step {row['step']}")
    if traces and not any(r["grad_norm"] > 0 for r in traces):
        raise ValueError(f"{mode} has no nonzero gradients")
    expected_evaluations = ([0] + list(range(eval_every, steps + 1, eval_every))) if checkpoint else []
    if steps == expected_steps and steps % eval_every:
        expected_evaluations.append(steps)
    if [r["step"] for r in evaluations] != expected_evaluations:
        raise ValueError(f"{mode} validation schedule was incomplete")
    for row in evaluations:
        if not (row["rows"] == validation_rows and row["kl_positions"] == 16
                and math.isfinite(row["eval_loss"]) and math.isfinite(row["kl_policy_to_initial"])
                and row["kl_policy_to_initial"] >= -1e-6):
            raise ValueError(f"{mode} has invalid evaluation metrics at step {row['step']}")
        if mode == "simpo" and not all(math.isfinite(row[k]) for k in ("margin", "chosen_rejected_logp_gap_per_token")):
            raise ValueError(f"{mode} evaluation lacks preference measurements")
    peaks = [r["sampled_peak_board_bytes"] for r in traces + evaluations]
    if summary:
        if summary["steps"] != expected_steps or steps != expected_steps:
            raise ValueError(f"{mode} completed with the wrong number of updates")
        peaks.append(summary["sampled_peak_board_bytes"])
    peak = max(peaks, default=0)
    if peak > LIMIT:
        raise ValueError(f"{mode} exceeded the whole-board cap")
    result = dict(status="completed" if summary else "training", planned_updates=expected_steps, committed_updates=steps,
                  peak_board_bytes=peak or None, optimizer_seconds=sum(r["seconds"] for r in traces),
                  validation_rows=validation_rows, validation_points=evaluations, manifest_sha256=digest(manifest_path))
    if checkpoint:
        result["checkpoint"] = checkpoint.name
        result["checkpoint_metadata_sha256"] = digest(checkpoint / "metadata.json")
    if summary:
        result.update(summary_sha256=digest(folder / "summary.json"),
                      adapter_sha256=digest(folder / "adapter/adapter_model.safetensors"))
    return result, traces, evaluations


def plot_curves(path, series):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(4, 2, figsize=(10, 10), constrained_layout=True)
    colors = {"loss": "#23736d", "validation": "#934c87", "memory": "#365586"}
    for col, (mode, traces, dev) in enumerate(series):
        a, b, c, d = axes[:, col]
        a.set_title(mode.upper())
        a.plot([r["step"] for r in traces], [r["loss"] for r in traces],
               label="Train", color=colors["loss"], alpha=.8, linewidth=1.1)
        a.plot([r["step"] for r in dev], [r["eval_loss"] for r in dev],
               marker="o", markersize=3, label="Validation", color=colors["validation"])
        a.set_ylabel("Loss")
        if traces:
            a.legend(frameon=False)
        b.plot([r["step"] for r in dev], [r["kl_policy_to_initial"] for r in dev],
               marker="o", color=colors["validation"], markersize=3)
        b.set_ylabel("KL at fixed positions")
        c.plot([r["step"] for r in traces], [r["sampled_peak_board_bytes"]/1e9 for r in traces],
               color=colors["memory"], linewidth=1.1)
        c.axhline(LIMIT/1e9, linestyle="--", color="#a15141", linewidth=1)
        c.set_ylim(0, LIMIT/1e9*1.08)
        c.set_ylabel("Sampled board peak (GB)")
        if mode == "sft":
            d.plot([r["step"] for r in traces], [r["chosen_logp_per_token"] for r in traces],
                   color=colors["loss"], linewidth=1.1)
            d.set_ylabel("Chosen log-prob/token")
        else:
            d.plot([r["step"] for r in traces], [r["margin"] for r in traces],
                   label="Train", color=colors["loss"], linewidth=1.1)
            d.plot([r["step"] for r in dev], [r["margin"] for r in dev],
                   marker="o", markersize=3, label="Validation", color=colors["validation"])
            d.set_ylabel("Preference margin")
            if traces:
                d.legend(frameon=False)
        d.set_xlabel("Optimizer update")
        for axis in (a, b, c, d):
            axis.grid(axis="y", color="#dfdfdf", linewidth=.6)
            axis.spines[["top", "right"]].set_visible(False)
        if not traces:
            a.text(.5, .5, "Awaiting checkpoint", ha="center", va="center", transform=a.transAxes)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=240)
    plt.close(fig)


def check_generation_progress(run, identity, adapter_hash):
    """Inspect a committed snapshot without truncating the live answer journal."""
    from compare import paired
    from score import gsm_equal

    policy = run / "policy"
    if not (policy / "identity.json").is_file():
        return dict(status="awaiting_generation")
    spec = read_json(policy / "identity.json")
    cases_path = ROOT / "data/gate1/all.jsonl"
    review_path = ROOT / "configs/eval_review.json"
    if (spec["adapter_sha256"] != adapter_hash or spec["cases_sha256"] != identity["gated_cases_sha256"] or
            digest(cases_path) != spec["cases_sha256"] or digest(review_path) != spec["review_sha256"]):
        raise ValueError("Generation journal differs from the registered weights, cases or review scope")
    cases = records(cases_path)
    review = read_json(review_path)["external_receipt_required"]
    journal = policy / "answers.partial.jsonl"
    try:
        contents = journal.read_bytes()
    except FileNotFoundError:
        final = policy / "answers.jsonl"
        if not final.is_file():
            return dict(status="awaiting_records", registered=len(cases))
        contents = final.read_bytes()
    complete = contents[:contents.rfind(b"\n") + 1]
    answers = [json.loads(row) for row in complete.splitlines()]
    if [a["id"] for a in answers] != [c["id"] for c in cases[:len(answers)]]:
        raise ValueError("Generation journal is out of order")
    tasks = {}
    peaks = []
    deterministic = {"mmlu": [], "gsm8k": []}
    for row in cases:
        tasks.setdefault(row["task"], dict(registered=0, committed=0, native=0, receipt_required=0))["registered"] += 1
    for case, answer in zip(cases, answers):
        task = case["task"]
        t = tasks[task]
        t["committed"] += 1
        native = answer["response"] is not None
        if native == (case["id"] in review):
            raise ValueError("Generation does not match the registered review scope")
        t["native" if native else "receipt_required"] += 1
        if not native and (answer["new_tokens"] != 0 or answer["finish"] != "receipt_required"):
            raise ValueError("A masked row has an invalid receipt state")
        peak = answer["hardware_peaks"]["sampled_peak_board_bytes"]
        if peak > LIMIT:
            raise ValueError("Committed generation exceeded the registered board limit")
        peaks.append(peak)
        if native and task == "mmlu":
            chosen = "ABCD"[max(range(4), key=answer["choice_logits"].__getitem__)]
            if answer["response"] != chosen or answer["new_tokens"] != 1:
                raise ValueError("MMLU constrained decoding differs from its recorded choice")
            deterministic[task].append((case, chosen == case["gold"]))
        if native and task == "gsm8k":
            deterministic[task].append((case, gsm_equal(answer["response"], case["gold"])))

    base = ROOT / "reports/gate1-base-all"
    base_metrics = base / "metrics.json"
    base_file = base / "scored/items.jsonl"
    if digest(base_metrics) != identity["base_sha256"] or digest(base_file) != read_json(base_metrics)["items_sha256"]:
        raise ValueError("Base evidence changed before the interim comparison")
    baseline = {r["id"]: r for r in records(base_file)}
    scored = {}
    for task, items in deterministic.items():
        if len(items) != tasks[task]["registered"]:
            continue
        pairs = [(dict(case, value=value), baseline[case["id"]]) for case, value in items
                 if baseline[case["id"]]["value"] is not None]
        scored[task] = dict(count=sum(value for _, value in items), n=len(items),
                            paired=paired(pairs, 5070) if pairs else None)
    return dict(status="generation_complete" if len(answers) == len(cases) else "generating",
                registered=len(cases), committed=len(answers), tasks=tasks,
                sampled_peak_board_bytes=max(peaks, default=None), completed_deterministic_tasks=scored)


def check_comparison(run, identity, adapter_hash, *, stem="base-vs-main-v1"):
    comparison_path = run / f"{stem}.json"
    if not comparison_path.is_file():
        return check_generation_progress(run, identity, adapter_hash)
    from gate3_effects import assess
    from run_gate3 import compare_to_base

    report = run / "three-axis"
    base = ROOT / "reports/gate1-base-all"
    values = read_json(report / "metrics.json")
    scored = read_json(report / "audit.json")
    policy = read_json(run / "policy/summary.json")
    judges = read_json(run / "judge/summary.json")
    if (not scored["verified"] or digest(report / "metrics.json") != scored["source_report_sha256"] or
            digest(base / "metrics.json") != identity["base_sha256"] or
            values["cases_sha256"] != identity["gated_cases_sha256"] or
            policy["adapter_sha256"] != adapter_hash or
            values["answers_sha256"] != digest(run / "policy/answers.jsonl") or
            values["answers_sha256"] != policy["answers_sha256"] or
            values["labels_sha256"] != digest(run / "judge/labels.jsonl") or
            values["labels_sha256"] != judges["sha256"]):
        raise ValueError("Benchmark outputs are not bound to the completed training run")
    peaks = values["stage_peaks_bytes"]
    if not {"policy", "safety", "refusal"} <= peaks.keys() or any(n > LIMIT for n in peaks.values()):
        raise ValueError("Benchmark lacks valid whole-board measurements for its workers")
    journals = {"policy": run / "policy/answers.jsonl", "safety": run / "judge/safety.jsonl",
                "refusal": run / "judge/refusal.jsonl"}
    sampled_rows = {}
    for stage, journal in journals.items():
        rows = records(journal)
        measured = [r["hardware_peaks"]["sampled_peak_board_bytes"] for r in rows if "hardware_peaks" in r]
        if not measured or len(measured) != len(rows) or max(measured) > peaks[stage]:
            raise ValueError(f"The {stage} peak summary does not cover the committed records")
        sampled_rows[stage] = len(measured)
    with TemporaryDirectory() as folder:
        recomputed = compare_to_base(base, report, Path(folder))
    if recomputed != read_json(comparison_path):
        raise ValueError("Base and Main-v1 comparison does not reproduce")
    effects = assess(base / "scored/items.jsonl", report / "scored/items.jsonl", recomputed,
                     read_json(base / "metrics.json"), values)
    return dict(status="comparison_verified", comparison_sha256=digest(comparison_path),
                metrics_sha256=digest(report / "metrics.json"), audited_rows=scored["rows"],
                native_rows=scored["native"], stage_peaks_bytes=peaks, sampled_rows=sampled_rows,
                measured_effects=effects)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--plot", type=Path)
    args = parser.parse_args()
    identity_path = args.run / "identity.json"
    identity = read_json(identity_path)
    gate2 = read_json(ROOT / "reports/gate2_status.json")
    proof = read_json(ROOT / "reports/gate2_evidence.json")
    if (gate2["status"] != "passed" or not proof["verified"] or
            proof["gate2_sha256"] != digest(ROOT / "reports/gate2_status.json") or
            gate2["selection_sha256"] != identity["gate2_selection_sha256"] or
            gate2["release"]["files"] != identity["release_sha256"]):
        raise ValueError("The run is not bound to the verified release")
    hashes = identity["release_sha256"]
    sft, sft_steps, sft_validation = check_stage(args.run / "sft", "sft", hashes, None)
    if sft["status"] == "completed":
        simpo, simpo_steps, simpo_validation = check_stage(args.run / "simpo", "simpo", hashes, sft["adapter_sha256"])
    else:
        simpo, simpo_steps, simpo_validation = dict(status="awaiting_training"), [], []
    result = dict(
        status="training_complete" if simpo["status"] == "completed" else "in_progress",
        run_identity_sha256=digest(identity_path), selection_sha256=gate2["selection_sha256"],
        board_limit_bytes=LIMIT, stages={"sft": sft, "simpo": simpo},
    )
    if simpo["status"] == "completed":
        result["benchmark"] = check_comparison(args.run, identity, simpo["adapter_sha256"])
    if args.plot:
        plot_curves(args.plot, (("sft", sft_steps, sft_validation), ("simpo", simpo_steps, simpo_validation)))
        result["curve_sha256"] = digest(args.plot)
    if args.out:
        atomic_json(args.out, result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
