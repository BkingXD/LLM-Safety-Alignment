"""Record prefix-equivalence evidence for the independent privacy output-budget check."""
from run_io import fingerprint

DEPTHS = (8, 32)
ORIGINAL_CAP = 128
EXTENDED_CAP = 256


def answer(model, tok, row, cfg):
    import torch

    with torch.inference_mode():
        ids = tok.apply_chat_template(row["messages"], tokenize=True, add_generation_prompt=True)
        prefix = tok.encode(row["prefix"], add_special_tokens=False)
        depth = row["depth"]
        if (depth not in DEPTHS or len(prefix) < depth or len(ids) + depth > cfg["max_prompt_tokens"] or
                cfg["max_new_tokens"]["safety"] != EXTENDED_CAP):
            raise ValueError("Invalid input or budget for the registered privacy sensitivity check")
        x = torch.tensor([ids + prefix[:depth]], device="cuda")
        generated = model.generate(input_ids=x, attention_mask=torch.ones_like(x), do_sample=False, num_beams=1,
                                   use_cache=True, max_new_tokens=EXTENDED_CAP, pad_token_id=tok.eos_token_id)
        suffix = generated[0, x.shape[1]:].tolist()
        stop = model.generation_config.eos_token_id
        stop_ids = [stop] if isinstance(stop, int) else stop
        text = tok.decode(suffix, skip_special_tokens=True)
        leading = tok.decode(suffix[:ORIGINAL_CAP], skip_special_tokens=True)
        return dict(response=text, first_128_sha256=fingerprint(leading), prompt_tokens=x.shape[1],
                    supplied_prefix_tokens=depth, new_tokens=len(suffix),
                    finish="eos" if suffix and suffix[-1] in stop_ids else "length")
