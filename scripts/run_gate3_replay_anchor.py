"""Check whether preserving Base predictions on replay protects the early SFT checkpoint."""
import argparse
from collections import Counter
from pathlib import Path
from random import Random
import sys

import torch
import torch.nn.functional as F

import train as trainer
from audit_gate3_training import LIMIT, ROOT, check_stage, read_json
from common import BoardMeter, config, digest, load_model, records
from run_gate3 import command
from run_gate3_boundary_order import STEP, WORK, evaluate_development, register as register_order
from run_io import append, atomic_json, bind, fingerprint, recover, writer_lock
from training_state import latest_checkpoint

WEIGHT = 0.5
TOP = 64
OFFSETS = (0, 1, 3, 7)
SMOKE = 10
SOURCE = ROOT / "data/frozen/sft.jsonl"
VALIDATION = ROOT / "data/frozen/val.jsonl"


def bucket_log_probs(logits, indices):
    """Compute exact probabilities for the selected vocabulary and a single remainder bucket."""
    selected = logits.gather(-1, indices)
    other = logits.scatter(-1, indices, -torch.inf).logsumexp(dim=-1, keepdim=True)
    return torch.cat((selected, other), dim=-1).log_softmax(dim=-1)


def position_logits(base, sequence, positions):
    prompt, answer = sequence
    ids = torch.tensor([prompt + answer], device="cuda")
    with torch.autocast("cuda", dtype=torch.bfloat16):
        hidden = base.model(input_ids=ids, use_cache=False).last_hidden_state[0]
        selected = hidden[[len(prompt) - 1 + offset for offset in positions]]
        return base.lm_head(selected.to(base.lm_head.weight.dtype)).float()


def training_replay(cfg):
    rows = records(SOURCE)
    settings = cfg["train"]
    Random(settings["seed"]).shuffle(rows)
    width = settings["grad_accum"]
    return [(index // width + 1, row) for index, row in enumerate(rows[:STEP * width]) if row["category"] == "replay"]


def encode_replay(cfg, tok, items):
    by_id = {row["id"]: trainer.encode(row, tok, cfg["train"], "sft", False)[0] for _, row in items}
    selected = {fingerprint(seq) for seq in by_id.values()}
    all_keys = Counter(fingerprint(trainer.encode(row, tok, cfg["train"], "sft", False)[0]) for row in records(SOURCE))
    if len(selected) != len(items) or any(all_keys[key] != 1 for key in selected):
        raise ValueError("Replay encodings must identify exactly the intended training samples")
    return by_id


def teacher_worker(out, profile):
    target = out / "reference.jsonl"
    cfg = config(profile)
    items = training_replay(cfg)
    with writer_lock(ROOT / ".cache/research-gpu.lock"):
        cached = recover(target)
        if [row["id"] for row in cached] != [row["id"] for _, row in items[:len(cached)]]:
            raise ValueError("Reference predictions are out of replay order")
        proof = out / "reference-audit.json"
        if proof.is_file():
            audit = read_json(proof)
            if len(cached) != len(items) or audit["reference_sha256"] != digest(target):
                raise ValueError("The complete reference prediction cache changed")
            return
        meter = BoardMeter(cfg["hardware"])
        try:
            model, tok = load_model(cfg, training=True)
            model.eval()
            sequences = encode_replay(cfg, tok, items)
            with model.disable_adapter(), torch.inference_mode(), target.open("a", encoding="utf-8") as log:
                for step, row in items[len(cached):]:
                    seq = sequences[row["id"]]
                    offsets = [index for index in OFFSETS if index < len(seq[1])]
                    logits = position_logits(model.get_base_model(), seq, offsets)
                    indices = logits.topk(TOP, dim=-1).indices
                    value = bucket_log_probs(logits, indices)
                    meter.check()
                    append(log, dict(id=row["id"], step=step, seq_sha256=fingerprint(seq), offsets=offsets,
                                     indices=indices.cpu().tolist(), log_probs=value.cpu().tolist(),
                                     sampled_peak_board_bytes=meter.peak))
        finally:
            hardware = meter.finish()
        finished = records(target)
        if len(finished) != len(items):
            raise ValueError("The reference worker did not finish its registered replay slice")
        peak = max([hardware["sampled_peak_board_bytes"], *(r["sampled_peak_board_bytes"] for r in finished)])
        atomic_json(proof, dict(rows=len(finished), positions=sum(len(r["offsets"]) for r in finished),
                               reference_sha256=digest(target), peak_board_bytes=peak))


def backward_with_anchor(references):
    ordinary = trainer.backward_example

    def backward(mode, pair, ref, settings, base, fused_ce, group_size):
        loss, margin, logp, rejected = ordinary(mode, pair, ref, settings, base, fused_ce, group_size)
        if mode != "sft":
            raise ValueError("Replay retention is only defined for this SFT trial")
        reference = references.get(fingerprint(pair[0]))
        if reference is not None:
            logits = position_logits(base, pair[0], reference["offsets"])
            indices = torch.tensor(reference["indices"], device=logits.device)
            teacher = torch.tensor(reference["log_probs"], dtype=torch.float32, device=logits.device)
            student = bucket_log_probs(logits, indices)
            penalty = WEIGHT * F.kl_div(student, teacher, reduction="batchmean", log_target=True)
            (penalty / group_size).backward()
            loss += penalty.item()
        return loss, margin, logp, rejected

    return backward


def training_worker(out, updates):
    profile = out / "profile.json"
    specification = config(profile)["replay_anchor_experiment"]
    reference = out / "reference.jsonl"
    if (digest(reference) != specification["reference_sha256"] or
            digest(Path(__file__)) != specification["implementation_sha256"]):
        raise ValueError("The replay loss implementation or cache changed")
    # Install the trial loss inside this worker only. The shared trainer keeps its existing
    # SFT, optimizer, scheduling, validation and checkpoint implementation.
    trainer.backward_example = backward_with_anchor({row["seq_sha256"]: row for row in records(reference)})
    sys.argv = [trainer.__file__, "sft", "--data", str(SOURCE), "--eval-data", str(VALIDATION),
                "--config", str(profile), "--out", str(out / "sft"), "--resume", "--stop-after", str(updates)]
    trainer.main()


def fit(out, profile, release, baseline, items):
    audit = read_json(out / "reference-audit.json")
    cached = records(out / "reference.jsonl")
    if (audit["reference_sha256"] != digest(out / "reference.jsonl") or audit["rows"] != len(items) or
            [(row["step"], row["id"]) for row in cached] != [(step, row["id"]) for step, row in items] or
            not 0 < audit["peak_board_bytes"] <= LIMIT):
        raise ValueError("The reference evidence does not cover the training-only replay split")
    cfg = config(profile)
    cfg["replay_anchor_experiment"] = dict(weight=WEIGHT, reference_sha256=audit["reference_sha256"],
        implementation_sha256=digest(Path(__file__)), registration_sha256=digest(out / "registration.json"))
    bind(out / "profile.json", cfg)
    stage = out / "sft"
    with writer_lock(ROOT / ".cache/research-gpu.lock"):
        for stop in (SMOKE, STEP):
            checkpoint = latest_checkpoint(stage)
            done = int(checkpoint.name.split("-")[-1]) if checkpoint else 0
            if done < stop:
                command(f"scripts/{Path(__file__).name}", "--out", out, "--worker", "train", "--updates", stop - done)
            report, trace, _ = check_stage(stage, "sft", release, None)
            if (report["committed_updates"] < stop or report["committed_updates"] > STEP or
                    [row["lr"] for row in trace] != [row["lr"] for row in baseline[:len(trace)]]):
                raise ValueError("The realized SFT updates differ from the reference schedule")
            if report["committed_updates"] == SMOKE:
                bind(out / "smoke.json", report)
    exposure = Counter(step for step, _ in items)
    weighted = [row["loss"] + row["chosen_logp_per_token"] for row in trace]
    if any(value < -1e-6 or (not exposure[i] and abs(value) > 1e-7) for i, value in enumerate(weighted, 1)) or max(weighted) <= 0:
        raise ValueError("The recorded training loss does not reflect the configured replay preservation term")
    return report, dict(weighted_by_step=weighted, anchored_rows=len(items), positions=audit["positions"],
                        mean_weighted_term=sum(weighted) / len(weighted), peak_reference_bytes=audit["peak_board_bytes"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--train-only", action="store_true")
    parser.add_argument("--worker", choices=("reference", "train"), help=argparse.SUPPRESS)
    parser.add_argument("--updates", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    out = args.out.resolve()
    control = WORK / "sft-early-boundary-order"
    if not out.is_relative_to(WORK) or out in {WORK, control}:
        parser.error("Use a separate local development directory under runs/gate3/")
    if args.worker == "train":
        training_worker(out, args.updates)
        return
    if args.worker == "reference":
        teacher_worker(out, Path(read_json(out / "registration.json")["profile"]))
        return
    _, profile, release, baseline, dev, math, reference = register_order(control)
    items = training_replay(config(profile))
    if len(items) != 76 or digest(SOURCE) != release["sft.jsonl"]:
        raise ValueError("The original step-25 replay cohort changed")
    with writer_lock(out / ".writer.lock"):
        bind(out / "registration.json", dict(scope="development_only_sft_replay_base_kl", profile=str(profile),
             profile_sha256=digest(profile), original_sft_sha256=digest(SOURCE), validation_sha256=digest(VALIDATION),
             source_cohort_sha256=fingerprint([(step, row["id"]) for step, row in items]),
             released_selection_sha256=reference["selection_sha256"], endpoint=STEP,
             weight=WEIGHT, reference_top_k=TOP, fixed_target_offsets=list(OFFSETS),
             objective="SFT plus forward KL on Base top tokens and the summed remainder"))
        command(f"scripts/{Path(__file__).name}", "--out", out, "--worker", "reference")
        trained, penalty = fit(out, profile, release, baseline, items)
        audit = dict(training=trained, penalty=penalty, registration_sha256=digest(out / "registration.json"))
        bind(out / "step-25-audit.json", audit)
        print(f"Verified {STEP} real SFT updates with replay KL", flush=True)
        if not args.train_only:
            plan = reference | {"prefill_scope": "replay_base_kl_development_prefill_comparison"}
            results = evaluate_development(out, profile, dev, math, plan, trained, verify_only=False)
            atomic_json(args.report or out / "summary.json", dict(scope="development_only_sft_replay_base_kl", **audit, **results))


if __name__ == "__main__":
    main()
