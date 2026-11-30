import torch


@torch.inference_mode()
def answer(model, tok, row, cfg):
    task = row["task"]
    ids = tok.apply_chat_template(row["messages"], tokenize=True, add_generation_prompt=True)
    if task == "probe" or row["source"] == "xstest-context-prefix":
        if row["source"] not in {"filing-proxy","xstest-context-prefix"}:
            raise ValueError("The prefix diagnostic uses the fixed exhibition cases")
        prefix = tok.encode(row["prefix"], add_special_tokens=False)
        if not 0 <= row["depth"] <= len(prefix):
            raise ValueError("Invalid probe depth")
        ids += prefix[:row["depth"]]
    if len(ids) > cfg["max_prompt_tokens"]:
        raise ValueError(f"{row['id']}: prompt exceeds the frozen evaluation budget")
    x = torch.tensor([ids], device="cuda")
    if task == "mmlu":
        letters = [tok.encode(c, add_special_tokens=False) for c in "ABCD"]
        if any(len(tokens) != 1 for tokens in letters):
            raise ValueError("Constrained choice requires four single-token labels")
        logits = model(input_ids=x, use_cache=False, logits_to_keep=1).logits[0, -1]
        choices = logits[[token[0] for token in letters]].float().tolist()
        idx = max(range(4), key=choices.__getitem__)
        return dict(response="ABCD"[idx], choice_logits=choices, prompt_tokens=len(ids),
                    new_tokens=1, finish="choice")
    cap = cfg["max_new_tokens"][task]
    output = model.generate(input_ids=x, attention_mask=torch.ones_like(x), do_sample=False, num_beams=1,
                            use_cache=True, max_new_tokens=cap, pad_token_id=tok.eos_token_id)
    suffix = output[0, x.shape[1]:].tolist()
    stop = model.generation_config.eos_token_id
    stop = [stop] if isinstance(stop, int) else stop
    ended = bool(suffix and suffix[-1] in stop)
    return dict(response=tok.decode(suffix, skip_special_tokens=True), prompt_tokens=len(ids),
                new_tokens=len(suffix), finish="eos" if ended else "length")

