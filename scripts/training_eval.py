"""Teacher-forced validation and exact fixed-position KL with a CPU reference."""
import statistics

import torch


def fixed_positions(rows, limit=16):
    """Spread diagnostic positions across sorted benign validation families."""
    selected = []
    for answer_offset in (0, 1, 3, 7, 15, 31, 63, 127):
        for key, pair, category in sorted(rows, key=lambda row: row[0]):
            if category == "boundary" and answer_offset < len(pair[0][1]):
                selected.append((key, answer_offset))
                if len(selected) == limit:
                    return selected
    return selected


def distribution(base, sequence, positions):
    prompt, answer = sequence
    ids = torch.tensor([prompt + answer], device="cuda")
    with torch.autocast("cuda", dtype=torch.bfloat16):
        hidden = base.model(input_ids=ids, use_cache=False).last_hidden_state[0]
        indices = [len(prompt) - 1 + offset for offset in positions]
        logits = base.lm_head(hidden[indices].to(base.lm_head.weight.dtype))
    return logits.float().log_softmax(-1).cpu()


@torch.inference_mode()
def collect_distributions(model, rows, positions, meter):
    by_id = {key: pair[0] for key, pair, _ in rows}
    grouped = {}
    for key, offset in positions:
        grouped.setdefault(key, []).append(offset)
    values = {}
    model.eval()
    try:
        for key, offsets in grouped.items():
            values.update(zip(((key, offset) for offset in offsets),
                              distribution(model.get_base_model(), by_id[key], offsets), strict=True))
            meter.check()
    finally:
        model.train()
    return [values[position].clone() for position in positions]


@torch.inference_mode()
def evaluate(model, rows, positions, reference, refs, mode, settings, meter, score, pair_loss):
    scores = []
    differences = []
    margins = []
    model.eval()
    try:
        for key, pair, _ in rows:
            chosen = score(pair[0], mode == "dpo")
            if mode == "sft":
                scores.append(-chosen.item())
            else:
                rejected = score(pair[1], mode == "dpo")
                loss, margin = pair_loss(mode, chosen, rejected, settings, refs.get(key))
                scores.append(loss.item())
                margins.append(margin.item())
                differences.append((chosen / len(pair[0][1]) - rejected / len(pair[1][1])).item()
                                   if mode == "dpo" else (chosen - rejected).item())
            meter.check()
    finally:
        model.train()
    current = collect_distributions(model, rows, positions, meter)
    kl = [float((logp.double().exp() * (logp.double() - logq.double())).sum())
          for logp, logq in zip(current, reference, strict=True)]
    return dict(eval_loss=statistics.mean(scores), rows=len(rows),
                margin=statistics.mean(margins) if margins else None,
                chosen_rejected_logp_gap_per_token=statistics.mean(differences) if differences else None,
                kl_policy_to_initial=statistics.mean(kl) if kl else None, kl_positions=len(kl))
