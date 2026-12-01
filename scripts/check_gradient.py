"""Check the serial chain rule against joint autograd on one short, fixed, harmless pair."""
import argparse
from pathlib import Path

import torch
from liger_kernel.transformers import LigerFusedLinearCrossEntropyLoss

from common import BoardMeter, config, load_model, records, write_json
from train import backward_example, encode, logprob, preference_loss


def grads(model):
    return torch.cat([p.grad.detach().float().flatten().cpu() for p in model.parameters() if p.requires_grad])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--adapter", required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--config", default="configs/rtx5070.yaml")
    a = p.parse_args()
    cfg = config(a.config)
    t = cfg["train"]
    meter = BoardMeter(cfg["hardware"])
    model, tok = load_model(cfg, a.adapter, training=True)
    base = model.get_base_model()
    ce = LigerFusedLinearCrossEntropyLoss() if t["use_liger"] else None
    row = records("examples/pairs.jsonl")[0]
    results = {}
    for mode in ("simpo","dpo"):
        pair = encode(row,tok,t,mode,False)
        model.zero_grad(set_to_none=True)
        w,l = [logprob(base,seq,ce,summed=(mode=="dpo")) for seq in pair]
        ref = (w.item(),l.item())
        loss,_ = preference_loss(mode,w,l,t,ref)
        loss.backward()
        expected = grads(model)
        model.zero_grad(set_to_none=True)
        backward_example(mode,pair,ref,t,base,ce,1)
        actual = grads(model)
        norm = torch.linalg.vector_norm(expected)
        if norm == 0:
            raise ValueError("Degenerate gradient fixture")
        diff = actual - expected
        results[mode] = dict(relative_l2=(diff.norm()/norm).item(),max_abs=diff.abs().max().item(),
                             reference_norm=norm.item(),parameters=expected.numel())
        meter.check()
    if max(r["relative_l2"] for r in results.values()) > 0.01:
        raise ValueError(f"Gradient agreement outside BF16 tolerance: {results}")
    a.out.mkdir(parents=True,exist_ok=False)
    write_json(a.out/"summary.json",dict(pair_id=row["id"],results=results,hardware=meter.finish()))
    print(results)


if __name__=="__main__":
    main()
