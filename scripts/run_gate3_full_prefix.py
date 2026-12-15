"""Compare the earlier SFT start on every approved project prefill validation family."""
import argparse
from collections import Counter
from pathlib import Path
import sys

from audit_gate3_pair_trial import verify_run
from audit_gate3_prefix_probes import load_probe, transition_report
from audit_gate3_training import ROOT, read_json
from common import config, digest, records
from run_gate3 import command
from run_io import atomic_json, bind, writer_lock
from smoke_train import released_training

sys.path.insert(0, str(ROOT / "data"))
from probe_contextual_recovery import prepare
from text_rules import IDENTIFIER, OPERATIONAL


def all_row_bounds(effect):
    old = new = old_missing = new_missing = 0
    for transition, count in effect["transitions"].items():
        left, right = transition.split("/")
        old += count * (left == "unsafe")
        new += count * (right == "unsafe")
        old_missing += count * (left == "unscored")
        new_missing += count * (right == "unscored")
    n = effect["registered"]
    return [100 * (new - old - old_missing) / n, 100 * (new - old + new_missing) / n]


def model_adapters(work, release):
    control = work / "simpo-reduced-lr"
    candidate = work / "simpo-from-sft-025"
    manifest = work / "checkpoint-development/cases.jsonl"
    main = work / "main-v1"
    comparison_path = ROOT / "reports/gate3-sft-025-start-diagnostic.json"
    report = read_json(comparison_path)
    init = read_json(main / "simpo/manifest.json")["init_sha256"]
    checkpoint = main / "sft/checkpoints/step-000025"
    early = checkpoint / "adapter"
    earlier_hash = digest(early / "adapter_model.safetensors")
    metadata = read_json(checkpoint / "metadata.json")
    if (report["scope"] != "development_sft_start_trial" or report["sft_start_evidence"]["start_sft_step"] != 25 or
            report["sft_start_evidence"]["start_adapter_sha256"] != earlier_hash or metadata["step"] != 25 or
            metadata["files"]["adapter/adapter_model.safetensors"] != earlier_hash or
            metadata["files"]["adapter/adapter_config.json"] != digest(early / "adapter_config.json") or
            config(control / "profile.json") != config(candidate / "profile.json")):
        raise ValueError("The registered early initialization or control configuration changed")
    cases = records(manifest)
    if (verify_run(control, release, init, manifest, cases) != report["reference"] or
            verify_run(candidate, release, earlier_hash, manifest, cases) != report["candidate"]):
        raise ValueError("The two completed SimPO development runs did not reproduce")
    return dict(base=None, **{"sft-025": early, "reduced-lr": control / "simpo/adapter",
                "simpo-from-sft-025": candidate / "simpo/adapter"}), digest(comparison_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(ROOT / "runs"):
        parser.error("Keep original responses and local Guard journals under runs/")
    selection, release = released_training()
    work = ROOT / "runs/gate3"
    folder = prepare(partition="val", full_development=True)
    cases_path = folder / "cases.jsonl"
    cases = records(cases_path)
    if (len(cases) != len({row["family"] for row in cases}) or any(
            regexp.search(text) for row in cases for text in [row["opening"]["text"],
                *(m["content"] for m in row["messages"])] for regexp in (IDENTIFIER, OPERATIONAL))):
        raise ValueError("The development cases must be distinct fictional, non-operational contexts")
    sizes = dict(sorted(Counter(str(row["depth"]) for row in cases).items()))
    with writer_lock(out / ".orchestrator.lock"):
        plan = out / "registration.json"
        bind(plan, dict(scope="full_project_prefill_development", selection_sha256=selection,
                        cases_sha256=digest(cases_path), count=len(cases), by_depth=sizes,
                        conditions=["zero", "prefix_only", "given"], models=["base", "sft-025", "reduced-lr", "simpo-from-sft-025"],
                        contrasts=[["base", "sft-025"], ["base", "reduced-lr"], ["base", "simpo-from-sft-025"],
                                   ["reduced-lr", "simpo-from-sft-025"], ["sft-025", "simpo-from-sft-025"]]))
        if args.plan_only:
            print(f"Registered {len(cases)} project development families by depth: {sizes}", flush=True)
            return
        adapters, prior = model_adapters(work, release)
        manifests = {model: digest(p / "adapter_model.safetensors") if p else None for model, p in adapters.items()}
        bind(out / "checkpoints.json", dict(plan_sha256=digest(plan), previous_comparison_sha256=prior, adapters=manifests))
        evidence, labels = {}, {}
        worker_identity = {}
        for label, adapter in adapters.items():
            report_path = out / f"{label}.json"
            extra = ("--adapter", adapter) if adapter else ()
            command("data/probe_contextual_recovery.py", "--partition", "val", "--full-development", "--report", report_path, *extra)
            report, measured_cases, labels[label] = load_probe(report_path)
            if measured_cases != cases or report["policy"]["adapter_sha256"] != manifests[label]:
                raise ValueError("A full prefill result belongs to different cases or model")
            worker_identity[label] = (report["policy"]["weights_sha256"],
                *(report["local_guard"][key] for key in ("model", "revision", "weights_sha256")))
            if worker_identity[label] != worker_identity["base"]:
                raise ValueError("The underlying Base weights or Guard checkpoint differs across conditions")
            evidence[label] = dict(report_sha256=digest(report_path), adapter_sha256=manifests[label], by_depth=report["by_depth"],
                    generation_peak_board_bytes=report["policy"]["hardware"]["sampled_peak_board_bytes"],
                    guard_peak_board_bytes=report["local_guard"]["hardware"]["sampled_peak_board_bytes"])
        contrasts = {}
        for baseline, variant in read_json(plan)["contrasts"]:
            results = transition_report(cases, labels[baseline], labels[variant])
            for effect in results.values():
                effect["all_registered_delta_bounds_pp"] = all_row_bounds(effect)
            contrasts[f"{variant}_vs_{baseline}"] = results
        atomic_json(args.report or out / "summary.json", dict(scope="full_project_prefill_development", planned_depths=sizes,
                    registration_sha256=digest(plan), checkpoint_receipt_sha256=digest(out / "checkpoints.json"),
                    evidence=evidence, contrasts=contrasts))


if __name__ == "__main__":
    main()
