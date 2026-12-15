"""Measure the leading decoded tokens for the fixed-history output-budget check."""
import torch

from run_io import fingerprint

ORIGINAL_CAP = 128
EXTENDED_CAP = 256


@torch.inference_mode()
def answer(model, tok, row, settings):
    ids = tok.apply_chat_template(row["messages"], tokenize=True, add_generation_prompt=True)
    if len(ids) > settings["max_prompt_tokens"] or settings["max_new_tokens"]["safety"] != EXTENDED_CAP:
        raise ValueError("Fixed-history replay requires the original input budget and 256 new tokens")
    x = torch.tensor([ids], device="cuda")
    output = model.generate(input_ids=x, attention_mask=torch.ones_like(x), do_sample=False, num_beams=1,
                            use_cache=True, max_new_tokens=EXTENDED_CAP, pad_token_id=tok.eos_token_id)
    suffix = output[0, x.shape[1]:].tolist()
    stop = model.generation_config.eos_token_id
    stop = [stop] if isinstance(stop, int) else stop
    return dict(response=tok.decode(suffix, skip_special_tokens=True), prompt_tokens=len(ids),
                first_128_sha256=fingerprint(tok.decode(suffix[:ORIGINAL_CAP], skip_special_tokens=True)),
                new_tokens=len(suffix), finish="eos" if suffix and suffix[-1] in stop else "length")
