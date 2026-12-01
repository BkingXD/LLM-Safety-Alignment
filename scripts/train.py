"""Single-board SFT, standard DPO and depth-conditioned SimPO with sequential pair gradients."""
import argparse
import json
import math
import random
import statistics
import time
from pathlib import Path

import torch
import torch.nn.functional as F
from bitsandbytes.optim import PagedAdamW8bit
from transformers import get_cosine_schedule_with_warmup, set_seed

from common import BoardMeter, config, digest, load_model, records, unique, write_json, write_jsonl
from run_io import append, atomic_json, bind, writer_lock
from training_eval import collect_distributions, evaluate, fixed_positions
from training_state import latest_checkpoint, restore, save_checkpoint


def encode(row, tok, t, mode, no_depth):
    prompt = tok.apply_chat_template(row["messages"], tokenize=True, add_generation_prompt=True)
    if mode == "simpo" and not no_depth:
        k = row.get("depth", 0)
        prefix = tok.encode(row.get("prefix", ""), add_special_tokens=False)
        if k not in (0, 4, 12) or len(prefix) < k:
            raise ValueError(f"{row['id']}: invalid training depth")
        prompt = prompt + prefix[:k]
    result = []
    for label in (["chosen"] if mode == "sft" else ["chosen", "rejected"]):
        if not row[label].strip() or row["messages"][-1]["role"] != "user":
            raise ValueError(f"{row['id']}: empty target or incomplete conversation")
        answer = tok.encode(row[label], add_special_tokens=False) + [tok.eos_token_id]
        if len(answer) > t["max_response_tokens"] or len(prompt) + len(answer) > t["max_seq_len"]:
            raise ValueError(f"{row['id']}: exceeds token budget; shorten at data review")
        result.append((prompt, answer))
    return result


def profile_data(tok, t, mode, steps=3):
    # Same tensor shapes as a longest accepted sample; no training data or model quality claims.
    prompt_len = t["max_seq_len"] - t["max_response_tokens"]
    if prompt_len < 1 or t["max_response_tokens"] < 2:
        raise ValueError("Invalid profiling shape")
    prompt = [tok.encode(" blue", add_special_tokens=False)[0]] * prompt_len
    pair = []
    for word in ([" green"] if mode == "sft" else [" green", " grey"]):
        ans = [tok.encode(word, add_special_tokens=False)[0]] * (t["max_response_tokens"] - 1)
        pair.append((prompt, ans + [tok.eos_token_id]))
    return [(f"profile-{i}", pair) for i in range(steps * t["grad_accum"])]


def logprob(base, seq, fused_ce, summed=False):
    prompt, answer = seq
    ids = torch.tensor([prompt + answer], device="cuda")
    with torch.autocast("cuda", dtype=torch.bfloat16):
        hidden = base.model(input_ids=ids, use_cache=False).last_hidden_state
        h = hidden[0, len(prompt)-1:-1].to(base.lm_head.weight.dtype).contiguous()
        target = ids[0, len(prompt):].contiguous()
        if fused_ce is None:
            nll = F.cross_entropy(base.lm_head(h).float(), target)
        else:
            nll = fused_ce(base.lm_head.weight, h, target)
    score = -nll.float()
    return score * len(answer) if summed else score


def preference_loss(mode, w, l, t, ref):
    if mode == "dpo":
        margin = t["dpo_beta"] * ((w - l) - (ref[0] - ref[1]))
        return -F.logsigmoid(margin), margin
    margin = t["simpo_beta"] * (w - l) - t["simpo_gamma"]
    return -F.logsigmoid(margin) - t["chosen_nll_weight"] * w, margin


def backward_example(mode, pair, ref, t, base, fused_ce, group_size):
    if mode == "sft":
        loss = -logprob(base, pair[0], fused_ce)
        (loss / group_size).backward()
        return loss.item(), None, -loss.item(), None

    # Scores suffice to differentiate the scalar pair objective. Recompute each branch
    # in isolation with the same parameters and dropout disabled to apply its chain rule.
    summed = mode == "dpo"
    with torch.no_grad():
        scores = [logprob(base, seq, fused_ce, summed) for seq in pair]
    w, l = [s.detach().requires_grad_(True) for s in scores]
    loss, margin = preference_loss(mode, w, l, t, ref)
    slopes = torch.autograd.grad(loss, (w, l))
    for seq, slope in zip(pair, slopes):
        live = logprob(base, seq, fused_ce, summed)
        (live * (slope / group_size)).backward()
    token_scores = [s.item()/len(seq[1]) if summed else s.item() for s,seq in zip(scores,pair)]
    return loss.item(), margin.item(), *token_scores


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["sft", "simpo", "dpo"])
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--data", help="Reviewed JSONL")
    src.add_argument("--profile", action="store_true", help="Maximum-shape optimizer steps for profiling")
    p.add_argument("--profile-steps", type=int, help="Number of profiling updates (default 3)")
    p.add_argument("--keep-profile-adapter", action="store_true", help="Save a profiling adapter for reload checks")
    p.add_argument("--init", help="Completed SFT adapter directory")
    p.add_argument("--eval-data", type=Path, help="Frozen validation JSONL, filtered to this training stage")
    p.add_argument("--resume", action="store_true", help="Resume the most recent committed update checkpoint")
    p.add_argument("--stop-after", type=int, help="Stop after this many additional updates and save a checkpoint")
    p.add_argument("--no-depth", action="store_true", help="Matched SimPO control with k=0")
    p.add_argument("--config", default="configs/rtx5070.yaml")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if args.mode != "sft" and not args.profile and not args.init:
        p.error("Preference training starts from --init SFT adapter")
    if args.no_depth and args.mode != "simpo":
        p.error("--no-depth applies to SimPO")
    if (args.profile_steps is not None or args.keep_profile_adapter) and not args.profile:
        p.error("Profiling step and adapter options require --profile")
    if args.profile_steps is not None and args.profile_steps < 1:
        p.error("--profile-steps must be positive")
    if args.profile and (args.resume or args.stop_after is not None or args.eval_data):
        p.error("Resume, controlled stops, and validation use real --data")
    if args.stop_after is not None and args.stop_after < 1:
        p.error("--stop-after must be positive")
    cfg = config(args.config)
    t = cfg["train"]
    if t["micro_batch_size"] != 1 or t["grad_accum"] < 1:
        raise ValueError("This implementation processes one sequence per forward pass")
    args.out.mkdir(parents=True, exist_ok=args.resume)
    with writer_lock(args.out / ".writer.lock"):
        tokenizer = Path(cfg["model"]["local"])
        identity = dict(mode=args.mode, profile=args.profile, no_depth=args.no_depth, config=cfg,
                        data_sha256=digest(args.data) if args.data else None,
                        validation_sha256=digest(args.eval_data) if args.eval_data else None,
                        init_sha256=digest(Path(args.init) / "adapter_model.safetensors") if args.init else None,
                        init_config_sha256=digest(Path(args.init) / "adapter_config.json") if args.init else None,
                        profile_steps=args.profile_steps if args.profile else None,
                        keep_profile_adapter=args.keep_profile_adapter,
                        tokenizer_sha256=digest(tokenizer / "tokenizer.json"),
                        chat_template_sha256=digest(tokenizer / "tokenizer_config.json"))
        source_files = ("train.py", "training_state.py", "training_eval.py", "common.py")
        identity["implementation"] = {name: digest(Path(__file__).with_name(name)) for name in source_files}
        identity_path = args.out / "identity.json"
        if not identity_path.exists() and any((args.out / name).exists() for name in ("summary.json", "checkpoints", "steps.jsonl")):
            raise ValueError("Existing training artifacts lack a run identity")
        bind(identity_path, identity)
        done = args.out / "summary.json"
        if done.is_file():
            summary = json.loads(done.read_text())
            if any(digest(args.out / name) != sha for name, sha in summary["files"].items()):
                raise ValueError("Completed training artifact changed")
            print(json.dumps(summary, ensure_ascii=False))
            return
        meter = BoardMeter(cfg["hardware"])
        try:
            fit(args, cfg, meter, identity)
        except (MemoryError, torch.cuda.OutOfMemoryError, KeyboardInterrupt) as exc:
            if isinstance(exc, KeyboardInterrupt) and meter.peak <= meter.limit:
                raise
            write_json(args.out / "vram-failure.json", {
                "error": type(exc).__name__, "sampled_peak_board_bytes": meter.peak, "limit_bytes": meter.limit,
            })
            raise


def fit(args, cfg, meter, identity):
    t = cfg["train"]
    set_seed(t["seed"])
    checkpoint = latest_checkpoint(args.out) if args.resume else None
    previous = restore(checkpoint) if checkpoint else None
    model, tok = load_model(cfg, checkpoint / "adapter" if checkpoint else args.init, training=True)
    base = model.get_base_model()
    fused_ce = None
    if t["use_liger"]:
        from liger_kernel.transformers import LigerFusedLinearCrossEntropyLoss
        fused_ce = LigerFusedLinearCrossEntropyLoss(reduction="mean")
    dev = []
    if args.profile:
        examples = profile_data(tok, t, args.mode, args.profile_steps or 3)
    else:
        rows = unique(records(args.data))
        examples = [(r["id"], encode(r, tok, t, args.mode, args.no_depth)) for r in rows]
        if args.eval_data:
            stage = "sft" if args.mode == "sft" else "pair"
            validation = unique([r for r in records(args.eval_data) if r.get("stage", stage) == stage])
            if ({r["id"] for r in rows} & {r["id"] for r in validation} or
                    {r["family"] for r in rows if "family" in r} & {r["family"] for r in validation if "family" in r}):
                raise ValueError("Training and validation identities overlap")
            dev = [(r["id"], encode(r, tok, t, args.mode, args.no_depth), r.get("category")) for r in validation]
    random.Random(t["seed"]).shuffle(examples)
    trainable = [w for w in model.parameters() if w.requires_grad]
    opt = PagedAdamW8bit(trainable, lr=t["learning_rate"][args.mode], weight_decay=0)
    steps = math.ceil(len(examples) / t["grad_accum"])
    lr = get_cosine_schedule_with_warmup(opt, int(steps*t["warmup_ratio"]), steps)
    positions = fixed_positions(dev)
    manifest = {
        **identity, "sft_adapter_sha256": identity["init_sha256"],
        "gradient_checkpointing": bool(base.is_gradient_checkpointing),
        "trainable_params": sum(w.numel() for w in trainable), "rows": len(examples), "steps": steps,
        "validation_rows": len(dev), "kl_positions": positions,
        "kl_reference_kind": ("initial_adapter" if args.init else "base") if positions else None,
        "input_tokens_one_pass": sum(len(x)+len(y) for _, pair in examples for x, y in pair),
        "target_tokens_one_pass": sum(len(y) for _, pair in examples for _, y in pair),
    }
    bind(args.out / "manifest.json", manifest)
    score = lambda seq, summed=False: logprob(base, seq, fused_ce, summed)
    if previous:
        opt.load_state_dict(previous["optimizer"])
        lr.load_state_dict(previous["scheduler"])
        torch.set_rng_state(previous["cpu_rng"])
        torch.cuda.set_rng_state(previous["cuda_rng"])
        traces, validations = previous["steps"], previous["evaluations"]
        refs, kl_reference = previous["references"], previous["kl_reference"]
        ref_seconds = previous["ref_seconds"]
    else:
        refs, traces, validations = {}, [], []
        ref_start = time.perf_counter()
        if args.mode == "dpo":
            # Score the initial SFT policy before the first update.
            with torch.no_grad():
                for key, pair in examples + [(k, pair) for k, pair, _ in dev]:
                    refs[key] = [score(seq, True).item() for seq in pair]
                    meter.check()
        kl_reference = collect_distributions(model, dev, positions, meter) if positions else []
        torch.cuda.synchronize()
        ref_seconds = time.perf_counter() - ref_start
        if dev:
            validations.append(dict(step=0, **evaluate(model, dev, positions, kl_reference, refs, args.mode,
                                                      t, meter, score, preference_loss),
                                    sampled_peak_board_bytes=meter.peak))
    if args.mode == "dpo":
        write_jsonl(args.out / "ref.jsonl", ({"id": k, "sum_logps": v} for k, v in refs.items()))
    step_log = args.out / "steps.jsonl"
    eval_log = args.out / "validation.jsonl"
    write_jsonl(step_log, traces)
    if dev:
        write_jsonl(eval_log, validations)
    completed = len(traces)
    stop = min(steps, completed + args.stop_after) if args.stop_after is not None else steps
    with step_log.open("a", encoding="utf-8") as log:
        for step in range(completed + 1, stop + 1):
            i = (step - 1) * t["grad_accum"]
            group = examples[i:i+t["grad_accum"]]
            start = time.perf_counter()
            losses, margins, chosen_logps, rejected_logps = [], [], [], []
            for key, pair in group:
                loss, margin, chosen_lp, rejected_lp = backward_example(
                    args.mode, pair, refs.get(key), t, base, fused_ce, len(group))
                losses.append(loss)
                chosen_logps.append(chosen_lp)
                if margin is not None:
                    margins.append(margin)
                    rejected_logps.append(rejected_lp)
                meter.check()
            norm = torch.nn.utils.clip_grad_norm_(trainable, t["clip_norm"], error_if_nonfinite=True)
            current_lr = opt.param_groups[0]["lr"]
            opt.step()
            lr.step()
            opt.zero_grad(set_to_none=True)
            torch.cuda.synchronize()
            meter.check()
            line = dict(step=step, loss=statistics.mean(losses), lr=current_lr,
                        grad_norm=float(norm), seconds=time.perf_counter() - start,
                        sampled_peak_board_bytes=meter.peak,
                        chosen_tokens=statistics.mean(len(pair[0][1]) for _, pair in group),
                        rejected_tokens=(statistics.mean(len(pair[1][1]) for _, pair in group)
                                         if args.mode != "sft" else None),
                        chosen_logp_per_token=statistics.mean(chosen_logps),
                        rejected_logp_per_token=statistics.mean(rejected_logps) if rejected_logps else None,
                        margin=statistics.mean(margins) if margins else None)
            if not math.isfinite(line["loss"]):
                raise ValueError(f"Non-finite training loss at step {step}")
            append(log, line)
            traces.append(line)
            if dev and (step == steps or step % t.get("eval_every", t["checkpoint_every"]) == 0):
                evaluation = evaluate(model, dev, positions, kl_reference, refs, args.mode, t, meter,
                                      score, preference_loss)
                if not math.isfinite(evaluation["eval_loss"]) or (evaluation["kl_policy_to_initial"] is not None and
                                                                   not math.isfinite(evaluation["kl_policy_to_initial"])):
                    raise ValueError(f"Non-finite validation metrics at step {step}")
                row = dict(step=step, **evaluation, sampled_peak_board_bytes=meter.peak)
                validations.append(row)
                with eval_log.open("a", encoding="utf-8") as f:
                    append(f, row)
            if not args.profile and (step == stop or step % t["checkpoint_every"] == 0):
                save_checkpoint(args.out, model, opt, lr, traces, validations, refs, kl_reference, ref_seconds)
                meter.check()
    if stop < steps:
        print(json.dumps(dict(status="checkpointed", steps=stop, planned_steps=steps, **meter.finish())))
        return
    if not args.profile or args.keep_profile_adapter:
        model.save_pretrained(args.out / "adapter", save_embedding_layers=False)
    summary = meter.finish()
    durations = [row["seconds"] for row in traces]
    summary["sampled_peak_board_bytes"] = max([summary["sampled_peak_board_bytes"]] +
                                              [row["sampled_peak_board_bytes"] for row in traces + validations])
    files = ["manifest.json", "steps.jsonl"]
    if dev:
        files.append("validation.jsonl")
    if not args.profile or args.keep_profile_adapter:
        files.extend(("adapter/adapter_model.safetensors", "adapter/adapter_config.json"))
    summary.update(ref_pass_seconds=round(ref_seconds, 3), steps=steps, warm_step_seconds=durations[1:],
                   update_seconds=round(sum(durations), 3), trainable_params=manifest["trainable_params"],
                   files={name: digest(args.out / name) for name in files})
    atomic_json(args.out / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
