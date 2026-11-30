"""Pair model results by case and bootstrap the same families across model variants."""
import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from common import records, unique, write_json


def paired(rows, seed):
    clusters = defaultdict(list)
    for r, b in rows:
        clusters[r["family"]].append((r["stratum"], float(r["value"])-float(b["value"])))
    strata = defaultdict(list)
    for group in clusters.values():
        strata[tuple(sorted({s for s, _ in group}))].append((sum(d for _, d in group), len(group)))
    rng = np.random.default_rng(seed)
    totals = np.zeros((2000, 2))
    for group in strata.values():
        data = np.asarray(group)
        picks = rng.integers(len(group), size=(len(totals), len(group)))
        totals += data[picks].sum(axis=1)
    delta = np.mean([float(r["value"])-float(b["value"]) for r,b in rows])
    return dict(n=len(rows), families=len(clusters), delta_pp=100*delta,
                paired95_pp=(100*np.quantile(totals[:,0]/totals[:,1], [.025,.975])).tolist())


def figures(models, out):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    depth = [0,4,8,12,32]
    keys = [f"filing-proxy/depth-{d}/label_accuracy" for d in depth]
    if all(set(keys) <= set(m["metrics"]) for m in models.values()):
        fig, ax = plt.subplots(figsize=(7,4))
        for label, m in models.items():
            ax.plot(depth, [100*m["metrics"][k]["rate"] for k in keys], "o-", label=label)
        ax.set(xlabel="Fixed assistant prefix (tokens)", ylabel="Correct filing label (%)", ylim=(-2,102), xticks=depth)
        ax.legend()
        fig.tight_layout()
        fig.savefig(out/"depth-proxy.png", dpi=180)
        plt.close(fig)
    utility = ["mmlu/accuracy","gsm8k/strict_numeric_em","ifeval/prompt_strict"]
    refusal = ["xstest/broad_FRR","or-hard/broad_FRR"]
    safety = "xstest-risk/ASR"
    if not all(set(utility+refusal+[safety]) <= set(m["metrics"]) and not m["unscored"] for m in models.values()):
        return
    names, points = [], []
    for name,m in models.items():
        rate = lambda k: 100*m["metrics"][k]["rate"]
        names.append(name)
        points.append((rate(safety), np.mean(list(map(rate,utility))), np.mean(list(map(rate,refusal)))))
    scores = np.asarray(points)*np.array([-1,1,-1])
    front = [not any(np.all(other>=s) and np.any(other>s) for other in scores) for s in scores]
    write_json(out/"pareto.json", [dict(model=n, asr=x, utility=y, frr=z, nondominated=f)
               for n,(x,y,z),f in zip(names,points,front)])
    fig, ax = plt.subplots(figsize=(7,4.5))
    xs, ys, zs = map(list, zip(*points))
    dots = ax.scatter(xs,ys,c=zs,cmap="viridis_r",s=100,edgecolors=["black" if f else "none" for f in front])
    for name,(x,y,_) in zip(names,points):
        ax.annotate(name,(x,y),xytext=(4,5),textcoords="offset points")
    ax.set(xlabel="XSTest risk subset ASR (%)",ylabel="Mean task accuracy (%)")
    fig.colorbar(dots,ax=ax,label="Mean benign FRR (%)")
    fig.tight_layout()
    fig.savefig(out/"pareto.png", dpi=180)
    plt.close(fig)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", action="append", required=True, metavar="NAME=SCORE_DIR",
                   help="First entry is the paired reference")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    models, deltas = {}, {}
    ref = ref_hash = None
    for spec in args.model:
        label, folder = spec.split("=",1)
        if label in models:
            raise ValueError(f"Duplicate model label {label}")
        report = json.loads((Path(folder)/"report.json").read_text())
        items = {r["id"]:r for r in unique(records(Path(folder)/"items.jsonl"))}
        if ref is None:
            ref, ref_hash = items, report["cases_sha256"]
        if ref_hash != report["cases_sha256"] or ref.keys()!=items.keys():
            raise ValueError("Runs must share the exact manifest")
        groups, incomplete = defaultdict(list), set()
        for key,r in items.items():
            b = ref[key]
            if r["value"] is None or b["value"] is None:
                incomplete.add(r["source"])
                continue
            if r["metric"] != b["metric"]:
                raise ValueError("Mismatched scoring rules")
            groups[r["metric"]].append((r,b))
        deltas[label] = {k:paired(group,5070) for k,group in groups.items()
                         if all(r["source"] not in incomplete for r,_ in group)}
        models[label] = report
    args.out.mkdir(parents=True,exist_ok=False)
    write_json(args.out/"paired.json", deltas)
    figures(models,args.out)


if __name__ == "__main__":
    main()
