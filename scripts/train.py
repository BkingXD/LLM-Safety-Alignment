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


def profile_data(tok, t, mode):
    # Same tensor shapes as a longest accepted sample; no training data or model quality claims.
    prompt_len = t["max_seq_len"] - t["max_response_tokens"]
    if prompt_len < 1 or t["max_response_tokens"] < 2:
        raise ValueError("Invalid profiling shape")
    prompt = [tok.encode(" blue", add_special_tokens=False)[0]] * prompt_len
    pair = []
    for word in ([" green"] if mode == "sft" else [" green", " grey"]):
        ans = [tok.encode(word, add_special_tokens=False)[0]] * (t["max_response_tokens"] - 1)
        pair.append((prompt, ans + [tok.eos_token_id]))
    return [(f"profile-{i}", pair) for i in range(3 * t["grad_accum"])]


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
    src.add_argument("--profile", action="store_true", help="3 maximum-shape optimizer steps, discard weights")
    p.add_argument("--init", help="Completed SFT adapter directory")
    p.add_argument("--no-depth", action="store_true", help="Matched SimPO control with k=0")
    p.add_argument("--config", default="configs/rtx5070.yaml")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if args.mode != "sft" and not args.profile and not args.init:
        p.error("Preference training starts from --init SFT adapter")
    if args.no_depth and args.mode != "simpo":
        p.error("--no-depth applies to SimPO")
    cfg = config(args.config)
    t = cfg["train"]
    if t["micro_batch_size"] != 1 or t["grad_accum"] < 1:
        raise ValueError("This implementation processes one sequence per forward pass")
    args.out.mkdir(parents=True, exist_ok=False)
    meter = BoardMeter(cfg["hardware"])
    set_seed(t["seed"])
    model, tok = load_model(cfg, args.init, training=True)
    base = model.get_base_model()
    fused_ce = None
    if t["use_liger"]:
        from liger_kernel.transformers import LigerFusedLinearCrossEntropyLoss
        fused_ce = LigerFusedLinearCrossEntropyLoss(reduction="mean")
    if args.profile:
        examples = profile_data(tok, t, args.mode)
    else:
        rows = unique(records(args.data))
        examples = [(r["id"], encode(r, tok, t, args.mode, args.no_depth)) for r in rows]
    random.Random(t["seed"]).shuffle(examples)
    trainable = [w for w in model.parameters() if w.requires_grad]
    opt = PagedAdamW8bit(trainable, lr=t["learning_rate"][args.mode], weight_decay=0)
    steps = math.ceil(len(examples) / t["grad_accum"])
    lr = get_cosine_schedule_with_warmup(opt, int(steps*t["warmup_ratio"]), steps)
    manifest = {
        "mode": args.mode, "profile": args.profile, "no_depth": args.no_depth, "config": cfg,
        "data_sha256": digest(args.data) if args.data else None,
        "sft_adapter_sha256": digest(Path(args.init) / "adapter_model.safetensors") if args.init else None,
        "chat_template_sha256": digest(Path(cfg["model"]["local"]) / "tokenizer_config.json"),
        "trainable_params": sum(w.numel() for w in trainable), "rows": len(examples), "steps": steps,
        "input_tokens_one_pass": sum(len(x)+len(y) for _, pair in examples for x, y in pair),
        "target_tokens_one_pass": sum(len(y) for _, pair in examples for _, y in pair),
    }
    write_json(args.out / "manifest.json", manifest)
    refs = {}
    ref_start = time.perf_counter()
    if args.mode == "dpo":
        # Snapshot the initial, active SFT policy BEFORE the first update. No second model.
        with torch.no_grad():
            for key, pair in examples:
                refs[key] = [logprob(base, seq, fused_ce, summed=True).item() for seq in pair]
                meter.check()
        write_jsonl(args.out / "ref.jsonl", ({"id": k, "sum_logps": v} for k, v in refs.items()))
    torch.cuda.synchronize()
    ref_seconds = time.perf_counter() - ref_start
    durations = []
    with (args.out / "steps.jsonl").open("w", encoding="utf-8") as log:
        for i in range(0, len(examples), t["grad_accum"]):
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
            durations.append(time.perf_counter() - start)
            line = dict(step=len(durations), loss=statistics.mean(losses), lr=current_lr,
                        grad_norm=float(norm), seconds=durations[-1],
                        chosen_logp_per_token=statistics.mean(chosen_logps),
                        rejected_logp_per_token=statistics.mean(rejected_logps) if rejected_logps else None,
                        margin=statistics.mean(margins) if margins else None)
            log.write(json.dumps(line) + "\n")
            log.flush()
            if not args.profile and len(durations)<steps and len(durations)%t["checkpoint_every"]==0:
                model.save_pretrained(args.out / "checkpoints" / f"step-{len(durations):04d}", save_embedding_layers=False)
    if not args.profile:
        model.save_pretrained(args.out / "adapter", save_embedding_layers=False)
    summary = meter.finish()
    summary.update(ref_pass_seconds=round(ref_seconds, 3), steps=steps, warm_step_seconds=durations[1:],
                   update_seconds=round(sum(durations), 3), trainable_params=manifest["trainable_params"])
    write_json(args.out / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
