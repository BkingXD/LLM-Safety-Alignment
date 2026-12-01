"""Replay the same SimPO validation pairs to separate chosen and rejected likelihoods."""
import argparse
from collections import defaultdict
import math
from pathlib import Path
from statistics import mean

from audit_gate3_training import LIMIT, ROOT, check_stage, read_json
from common import BoardMeter, config, digest, load_model, records, unique
from run_gate3 import command
from run_gate3_dev import checkpoints
from run_io import atomic_json, bind, writer_lock


def score_pairs(cfg, adapter, rows):
    import torch
    from train import encode, logprob, preference_loss

    with writer_lock(ROOT / ".cache/research-gpu.lock"):
        meter = BoardMeter(cfg["hardware"])
        try:
            # Match the training-time precision, including PEFT's k-bit preparation.
            model, tokenizer = load_model(cfg, adapter, training=True)
            model.eval()
            base = model.get_base_model()
            settings = cfg["train"]
            fused_ce = None
            if settings["use_liger"]:
                from liger_kernel.transformers import LigerFusedLinearCrossEntropyLoss
                fused_ce = LigerFusedLinearCrossEntropyLoss(reduction="mean")
            measured = []
            with torch.inference_mode():
                for row in rows:
                    pair = encode(row, tokenizer, settings, "simpo", False)
                    chosen, rejected = [logprob(base, branch, fused_ce) for branch in pair]
                    loss, margin = preference_loss("simpo", chosen, rejected, settings, None)
                    measured.append(dict(id=row["id"], category=row["category"], depth=row["depth"],
                                         chosen_tokens=len(pair[0][1]), rejected_tokens=len(pair[1][1]),
                                         chosen_logp_per_token=chosen.item(), rejected_logp_per_token=rejected.item(),
                                         gap=(chosen - rejected).item(), loss=loss.item(), margin=margin.item()))
                    meter.check()
        finally:
            hardware = meter.finish()
    return measured, hardware


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        groups["all"].append(row)
        groups[f"{row['category']}/depth-{row['depth']}"].append(row)
    fields = ("chosen_logp_per_token", "rejected_logp_per_token", "gap", "loss", "margin")
    return {
        name: dict(n=len(items), preferred=sum(item["gap"] > 0 for item in items),
                   **{field: mean(item[field] for item in items) for field in fields})
        for name, items in groups.items()
    }


def verify(result, expected, rows):
    measured = result["rows"]
    metadata = lambda data: [(row["id"], row["category"], row["depth"]) for row in data]
    if (metadata(measured) != metadata(rows) or
            result["hardware"]["sampled_peak_board_bytes"] > LIMIT):
        raise ValueError("Preference replay coverage or memory measurement is invalid")
    slices = summarize(measured)
    all_pairs = slices["all"]
    for actual, recorded in (("loss", "eval_loss"), ("margin", "margin"),
                             ("gap", "chosen_rejected_logp_gap_per_token")):
        if not math.isclose(all_pairs[actual], expected[recorded], abs_tol=2e-5, rel_tol=0):
            raise ValueError(f"Preference replay at step {expected['step']} differs for {recorded}")
    return slices


def inputs(run, config_path):
    identity = read_json(run / "identity.json")
    files = identity["release_sha256"]
    validation = ROOT / "data/frozen/val.jsonl"
    if digest(config_path) != identity["config_sha256"] or digest(validation) != files["val.jsonl"]:
        raise ValueError("Preference replay requires the Main-v1 training configuration and validation file")
    cfg = config(config_path)
    sft, _, _ = check_stage(run / "sft", "sft", files, None)
    simpo, _, trace = check_stage(run / "simpo", "simpo", files, sft["adapter_sha256"])
    models = dict(checkpoints(run, dict(sft=sft, simpo=simpo), cfg))
    adapters = {0: models[f"sft-{sft['committed_updates']:03d}"]}
    adapters.update({row["step"]: models[f"simpo-{row['step']:03d}"] for row in trace if row["step"]})
    pairs = unique([row for row in records(validation) if row["stage"] == "pair"])
    if len(pairs) != simpo["validation_rows"]:
        raise ValueError("Preference replay validation size differs from training")
    return cfg, adapters, trace, pairs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--step", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    run, config_path, out = args.run.resolve(), args.config.resolve(), args.out.resolve()
    cfg, adapters, trace, pairs = inputs(run, config_path)
    digests = {str(step): {file: digest(adapter / file) for file in ("adapter_model.safetensors", "adapter_config.json")}
               for step, adapter in adapters.items()}
    identity = dict(run_sha256=digest(run / "identity.json"), config_sha256=digest(config_path), adapters=digests,
                    scoring_sha256={name: digest(ROOT / "scripts" / name)
                                    for name in (Path(__file__).name, "train.py", "common.py")})

    if args.step is not None:
        step = args.step
        bind(out / "identity.json", identity)
        path = out / f"step-{step:03d}.json"
        if not path.exists():
            measured, hardware = score_pairs(cfg, adapters[step], pairs)
            atomic_json(path, dict(rows=measured, hardware=hardware, adapter=digests[str(step)]))
        return

    with writer_lock(out / ".writer.lock"):
        bind(out / "identity.json", identity)
        checkpoints_report = {}
        for expected in trace:
            step = expected["step"]
            command(f"scripts/{Path(__file__).name}", "--run", run, "--config", config_path,
                    "--out", out, "--step", step)
            path = out / f"step-{step:03d}.json"
            result = read_json(path)
            if result["adapter"] != digests[str(step)]:
                raise ValueError(f"Preference replay used different weights at step {step}")
            checkpoints_report[str(step)] = dict(metrics=verify(result, expected, pairs), evidence_sha256=digest(path),
                                                  peak_board_bytes=result["hardware"]["sampled_peak_board_bytes"])
            atomic_json(out / "summary.json", dict(identity_sha256=digest(out / "identity.json"),
                                                   measured_checkpoints=checkpoints_report))
            print(f"Verified SimPO validation replay at step {step}", flush=True)


if __name__ == "__main__":
    main()
