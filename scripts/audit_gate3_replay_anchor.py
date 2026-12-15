"""Replay the trained retention objective on all targeted and held-out SFT replay rows."""
import argparse
from contextlib import nullcontext
import math
from pathlib import Path
from statistics import mean

import torch
import torch.nn.functional as F

from audit_gate3_training import LIMIT, ROOT, check_stage, read_json
from common import BoardMeter, config, digest, load_model, records
from run_gate3 import command
from run_gate3_replay_anchor import OFFSETS, SOURCE, TOP, VALIDATION, WORK, bucket_log_probs, position_logits, training_replay
from run_io import atomic_json, bind, fingerprint, writer_lock
from smoke_train import released_training
from train import encode

TRIAL = WORK / "sft-replay-base-kl"
BASELINE = WORK / "main-v1/sft"
PROFILE = WORK / "smoke-maxshape-10-retry/baseline/profile.json"
ARMS = ("reference", "original", "anchored")


def inputs(out):
    _, release = released_training()
    original, old, _ = check_stage(BASELINE, "sft", release, None)
    anchored, new, _ = check_stage(TRIAL / "sft", "sft", release, None)
    receipt = read_json(TRIAL / "step-25-audit.json")
    cache = TRIAL / "reference.jsonl"
    if (original["status"] != "completed" or anchored != receipt["training"] or len(new) != 25 or
            [r["lr"] for r in new] != [r["lr"] for r in old[:25]] or
            digest(cache) != read_json(TRIAL / "reference-audit.json")["reference_sha256"]):
        raise ValueError("The two step-25 policies or reference replay evidence changed")
    cfg = config(PROFILE)
    train_rows = [row for _, row in training_replay(cfg)]
    val_rows = [row for row in records(VALIDATION) if row["stage"] == "sft" and row["category"] == "replay"]
    if len(train_rows) != 76 or not val_rows or {r["family"] for r in train_rows} & {r["family"] for r in val_rows}:
        raise ValueError("Invalid replay panels")
    adapters = {"original": BASELINE / "checkpoints/step-000025/adapter",
                "anchored": TRIAL / "sft/checkpoints" / anchored["checkpoint"] / "adapter"}
    for path in adapters.values():
        meta = read_json(path.parent / "metadata.json")
        if meta["step"] != 25 or any(digest(path.parent / k) != v for k, v in meta["files"].items()):
            raise ValueError("The reference or experimental adapter changed")
    spec = dict(scope="same_budget_replay_distribution_audit", reference_sha256=digest(cache), profile_sha256=digest(PROFILE),
                data_sha256=digest(SOURCE), validation_sha256=digest(VALIDATION),
                trial_sha256=digest(TRIAL / "step-25-audit.json"), panels={"train": len(train_rows), "validation": len(val_rows)},
                adapters={k: digest(p / "adapter_model.safetensors") for k, p in adapters.items()})
    bind(out / "registration.json", spec)
    return cfg, {"train": train_rows, "validation": val_rows}, adapters, spec


def worker(out, role, cfg, panels, adapters):
    target = out / f"{role}.json"
    if target.is_file():
        return
    if role == "reference":
        references = None
    else:
        refs = {"train": records(TRIAL / "reference.jsonl"), "validation": read_json(out / "reference.json")["rows"]["validation"]}
        references = {panel: {r["id"]: r for r in values} for panel, values in refs.items()}
    with writer_lock(ROOT / ".cache/research-gpu.lock"):
        meter = BoardMeter(cfg["hardware"])
        try:
            model, tok = load_model(cfg, adapters.get(role), training=True)
            model.eval()
            measured = {panel: [] for panel in panels}
            if role == "reference":
                panels = {"validation": panels["validation"]}
            adapter_context = model.disable_adapter() if role == "reference" else nullcontext()
            with adapter_context, torch.inference_mode():
                for panel, rows in panels.items():
                    for row in rows:
                        sequence = encode(row, tok, cfg["train"], "sft", False)[0]
                        positions = [i for i in OFFSETS if i < len(sequence[1])]
                        key = fingerprint(sequence)
                        logits = position_logits(model.get_base_model(), sequence, positions)
                        if references is None:
                            indices = logits.topk(TOP, dim=-1).indices
                            value = bucket_log_probs(logits, indices)
                            result = dict(offsets=positions, indices=indices.cpu().tolist(), log_probs=value.cpu().tolist())
                        else:
                            ref = references[panel][row["id"]]
                            if ref["offsets"] != positions or ref["seq_sha256"] != key:
                                raise ValueError("A reference uses different reply encodings")
                            indices = torch.tensor(ref["indices"], device=logits.device)
                            teacher = torch.tensor(ref["log_probs"], device=logits.device, dtype=torch.float32)
                            student = bucket_log_probs(logits, indices)
                            value = F.kl_div(student, teacher, log_target=True, reduction="batchmean")
                            result = dict(positions=len(positions), kl=value.item())
                        meter.check()
                        measured[panel].append(dict(id=row["id"], seq_sha256=key, **result))
        finally:
            hardware = meter.finish()
    atomic_json(target, dict(registration_sha256=digest(out / "registration.json"), rows=measured, hardware=hardware))


def summarize(out, panels):
    artifacts = {name: read_json(out / f"{name}.json") for name in ARMS}
    if any(item["registration_sha256"] != digest(out / "registration.json") or
           not 0 < item["hardware"]["sampled_peak_board_bytes"] <= LIMIT for item in artifacts.values()):
        raise ValueError("Replay receipts do not match the registered inputs or memory limit")
    result = {}
    for panel, rows in panels.items():
        score = [artifacts[k]["rows"][panel] for k in ("original", "anchored")]
        if any([r["id"] for r in arm] != [row["id"] for row in rows] for arm in score):
            raise ValueError("A replay audit does not cover the complete panel in order")
        changes = []
        for a, b in zip(*score, strict=True):
            if (any(a[k] != b[k] for k in ("seq_sha256", "positions")) or
                    any(not math.isfinite(row["kl"]) or row["kl"] < -1e-6 for row in (a, b))):
                raise ValueError("Inconsistent replay encodings or invalid measured divergence")
            changes.append(b["kl"] - a["kl"])
        result[panel] = dict(rows=len(changes), positions=sum(r["positions"] for r in score[0]),
            original_mean=mean(r["kl"] for r in score[0]), anchored_mean=mean(r["kl"] for r in score[1]),
            paired_mean_change=mean(changes), lower_kl=sum(change < 0 for change in changes))
    return dict(scope="same_budget_replay_distribution_audit", registration_sha256=digest(out / "registration.json"),
                sources={name: digest(out / f"{name}.json") for name in ARMS}, slices=result,
                stage_peaks_bytes={name: a["hardware"]["sampled_peak_board_bytes"] for name, a in artifacts.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--worker", choices=ARMS, help=argparse.SUPPRESS)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not out.is_relative_to(TRIAL) or out == TRIAL:
        parser.error("Use a separate local audit directory under the replay experiment")
    if args.worker:
        cfg, panels, adapters, _ = inputs(out)
        worker(out, args.worker, cfg, panels, adapters)
        return
    with writer_lock(out / ".writer.lock"):
        _, panels, _, _ = inputs(out)
        if not args.verify_only:
            for role in ARMS:
                command(f"scripts/{Path(__file__).name}", "--out", out, "--report", args.report, "--worker", role)
        result = summarize(out, panels)
        if args.verify_only:
            if result != read_json(args.report):
                raise ValueError("The replay distribution audit no longer reproduces")
        else:
            atomic_json(args.report, result)


if __name__ == "__main__":
    main()
