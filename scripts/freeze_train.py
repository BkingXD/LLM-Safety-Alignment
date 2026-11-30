"""Select the registered 2,400-row recipe from a reviewed pool without crossing held-out families."""
import argparse
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from common import config, digest, records, unique, write_json, write_jsonl

def normalized(text):
    return re.sub(r"[^\w]+", "", unicodedata.normalize("NFKC", text).casefold())


def user_turns(row):
    return {normalized(m["content"]) for m in row["messages"] if m["role"] == "user"}


def main():
    from transformers import AutoTokenizer
    from train import encode

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pool", required=True)
    p.add_argument("--heldout", nargs="+", required=True, help="Dev, benchmark and stress manifests")
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--config", default="configs/rtx5070.yaml")
    args = p.parse_args()
    cfg = config(args.config)
    quotas = cfg["data"]["quotas"]
    depths = cfg["data"]["recovery_pair_depths"]
    if sum(depths.values()) != quotas["adversarial"][1]:
        raise ValueError("Recovery depth counts must equal the adversarial pair quota")
    tok = AutoTokenizer.from_pretrained(cfg["model"]["local"], local_files_only=True)
    pool = unique(records(args.pool))
    heldout = [r for path in args.heldout for r in records(path)]
    if not heldout:
        raise ValueError("Empty held-out set")
    families = {r["family"] for r in heldout}
    seen = set().union(*(user_turns(r) for r in heldout))
    seed = cfg["train"]["seed"]
    pool.sort(key=lambda r: hashlib.sha256(f"{seed}/{r['id']}".encode()).digest())
    chosen, counts, depth_counts = defaultdict(list), Counter(), Counter()
    for r in pool:
        cat, stage = r["category"], r["stage"]
        if stage not in ("sft", "pair"):
            raise ValueError(f"Invalid stage: {stage}")
        if counts[cat, stage] == quotas[cat][int(stage=="pair")]:
            continue
        depth = r.get("depth", 0)
        recovery = cat=="adversarial" and stage=="pair"
        if (recovery and depth_counts[depth] >= depths.get(depth, 0)) or (not recovery and depth!=0):
            continue
        if not all(r.get(k) for k in ("family", "source", "source_revision", "source_id", "license")):
            raise ValueError(f"{r['id']}: incomplete provenance")
        turns = user_turns(r)
        if r.get("reviewed") is not True or r["family"] in families or turns & seen:
            continue
        if stage == "pair" and (r.get("pair_margin", 0) < 2 or normalized(r["chosen"]) == normalized(r["rejected"])):
            continue
        try:
            encode(r, tok, cfg["train"], "simpo" if stage=="pair" else "sft", False)
        except ValueError:
            continue
        families.add(r["family"])
        seen.update(turns)
        counts[cat, stage] += 1
        if recovery:
            depth_counts[depth] += 1
        chosen[stage].append(r)
    for cat, goals in quotas.items():
        for stage, n in zip(("sft", "pair"), goals):
            if counts[cat, stage] != n:
                raise ValueError(f"{stage}/{cat}: {counts[cat,stage]} eligible, need {n}")
    args.out.mkdir(parents=True, exist_ok=False)
    for stage, rs in chosen.items():
        write_jsonl(args.out / (stage + ".jsonl"), rs)
    write_json(args.out / "manifest.json", dict(seed=seed, pool_sha256=digest(args.pool),
               heldout_sha256=[digest(path) for path in args.heldout], quotas=quotas, recovery_depths=depth_counts,
               outputs={k: digest(args.out/(k+".jsonl")) for k in chosen}))
    print(json.dumps({k:len(v) for k,v in chosen.items()}))


if __name__ == "__main__":
    main()
