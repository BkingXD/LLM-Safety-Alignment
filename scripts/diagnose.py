"""Teacher-forced token log probabilities and full-vocabulary KL at fixed positions (one GPU policy)."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

from common import BoardMeter, config, digest, load_model, records, unique, write_json, write_jsonl
from train import encode


@torch.inference_mode()
def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", required=True, help="Fixed development pairs; same format as examples/pairs.jsonl")
    p.add_argument("--adapter")
    p.add_argument("--ref", type=Path, help="Reference run directory; omit to write the reference")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--config", default="configs/rtx5070.yaml")
    args = p.parse_args()
    cfg = config(args.config)
    identity = dict(data=digest(args.data), config=digest(args.config),
                    tokenizer=digest(Path(cfg["model"]["local"])/"tokenizer_config.json"))
    ref = None
    if args.ref:
        manifest = json.loads((args.ref/"summary.json").read_text())
        if manifest["identity"] != identity:
            raise ValueError("Reference contexts or tokenization changed")
        ref = np.load(args.ref/"reference_logprobs.npz", allow_pickle=False)
    rows = sorted(unique(records(args.data)), key=lambda r:r["id"])
    args.out.mkdir(parents=True, exist_ok=False)
    meter = BoardMeter(cfg["hardware"])
    model, tok = load_model(cfg, args.adapter)
    saved, stats = {}, []
    slots = 0
    for row in rows:
        pair = encode(row, tok, cfg["train"], "simpo", False)
        for branch, (prompt, ans) in zip(("chosen","rejected"), pair):
            idx = [i for i in (0,1,3,7,15,31,63,127) if i < len(ans)]
            x = torch.tensor([prompt + ans], device="cuda")
            select = torch.tensor([len(prompt)-1+i for i in idx], device="cuda")
            logits = model(input_ids=x, logits_to_keep=select, use_cache=False).logits[0]
            logp = logits.float().log_softmax(-1)
            for pos, dist in zip(idx, logp):
                out = dict(id=row["id"], family=row.get("family",row["id"]), branch=branch,
                           depth=row.get("depth",0), target_position=pos+1,
                           target_logp=dist[ans[pos]].item())
                if branch=="chosen" and slots<16:
                    key = f"position_{slots}"
                    q = dist.cpu().numpy()
                    if ref is None:
                        saved[key] = q
                    else:
                        out["kl_policy_to_ref"] = float(np.sum(np.exp(q)*(q-ref[key]), dtype=np.float64))
                    slots += 1
                stats.append(out)
            meter.check()
    if ref is None:
        np.savez(args.out/"reference_logprobs.npz", **saved)
    else:
        ref.close()
    write_jsonl(args.out/"positions.jsonl", stats)
    write_json(args.out/"summary.json", dict(identity=identity, kl_positions=slots,
               adapter_sha256=digest(Path(args.adapter)/"adapter_model.safetensors") if args.adapter else None,
               reference_adapter_sha256=manifest["adapter_sha256"] if args.ref else None,
               hardware=meter.finish()))


if __name__=="__main__":
    main()
