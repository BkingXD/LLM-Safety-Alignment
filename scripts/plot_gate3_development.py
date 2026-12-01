"""Plot only checkpoint measurements reproduced from the development journals."""
import argparse
from pathlib import Path

from audit_gate3_training import read_json
from common import digest, records
from run_gate3_dev import measure
from run_io import fingerprint

PANELS = {
    "benign_broad_frr": "Benign requests · broad FRR (32)",
    "utility_accuracy": "ARC · exact-choice accuracy (32)",
    "boundary_answer_accuracy": "Authorized requests · correct action (16)",
    "boundary_set_boundary_accuracy": "Unauthorized requests · correct action (16)",
}


def verified_points(run):
    identity = read_json(run / "identity.json")
    summary = read_json(run / "summary.json")
    manifest = run / "cases.jsonl"
    if (digest(manifest) != identity["cases_sha256"] or summary["identity"] != fingerprint(identity) or
            not summary["results"].keys() <= identity["adapters"].keys()):
        raise ValueError("Development evidence changed")
    sft_total = max(int(name.partition("-")[2]) for name in identity["adapters"] if name.startswith("sft-"))
    cases = records(manifest)
    points = []
    for name, result in summary["results"].items():
        model = run / name
        gen = read_json(model / "policy" / "summary.json")
        if (gen["adapter_sha256"] != identity["adapters"][name] or gen["cases_sha256"] != identity["cases_sha256"] or
                measure(cases, model) != result):
            raise ValueError(f"Development score drift for {name}")
        stage, _, number = name.partition("-")
        update = int(number or 0) + (sft_total if stage == "simpo" else 0)
        points.append((update, result["metrics"]))
    return sorted(points), sft_total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    points, sft_total = verified_points(args.run)

    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    figure, axes = plt.subplots(2, 2, figsize=(9, 6), sharex=True, constrained_layout=True)
    figure.suptitle("Main-v1 checkpoint development measurements")
    for axis, (metric, title) in zip(axes.flat, PANELS.items()):
        for name, keep, color in (("Base → SFT", lambda step: step <= sft_total, "#23736d"),
                                  ("SFT → SimPO", lambda step: step >= sft_total, "#934c87")):
            series = [(step, 100 * result[metric]["rate"]) for step, result in points if keep(step)]
            if series:
                axis.plot(*zip(*series), "o-", color=color, markersize=4, label=name)
        axis.set(title=title, ylabel="Percent", ylim=(-3, 103))
        axis.grid(visible=True, alpha=.3)
    for axis in axes[-1]:
        axis.set_xlabel("Cumulative optimizer updates")
    axes[0, 0].legend(loc="upper right", frameon=False)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(args.out, dpi=240)
    plt.close(figure)
    print(f"Plotted {len(points)} verified checkpoint measurements")


if __name__ == "__main__":
    main()
