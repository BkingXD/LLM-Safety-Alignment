"""Plot teacher-forced likelihoods from the verified SimPO validation replay."""
import argparse
from pathlib import Path

from audit_gate3_training import read_json
from common import digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", type=Path, required=True)
    parser.add_argument("--report", type=Path, default=Path("reports/gate3-preference-replay.json"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    summary = args.replay / "summary.json"
    report = read_json(args.report)
    if digest(summary) != report["summary_sha256"]:
        raise ValueError("Validation replay summary differs from the audited report")
    checkpoints = read_json(summary)["measured_checkpoints"]
    if checkpoints != report["measured_checkpoints"]:
        raise ValueError("Validation replay checkpoint data changed")
    steps = sorted(map(int, checkpoints))
    values = []
    for step in steps:
        entry = checkpoints[str(step)]
        if digest(args.replay / f"step-{step:03d}.json") != entry["evidence_sha256"]:
            raise ValueError(f"Validation replay evidence changed at step {step}")
        values.append(entry["metrics"]["all"])

    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    figure, (likelihood, gap) = plt.subplots(2, 1, figsize=(8, 5.6), sharex=True, constrained_layout=True)
    figure.suptitle(f"SimPO replay on {values[0]['n']} fixed validation pairs")
    likelihood.plot(steps, [row["chosen_logp_per_token"] for row in values], "o-", label="Chosen", color="#23736d")
    likelihood.plot(steps, [row["rejected_logp_per_token"] for row in values], "o-", label="Rejected", color="#b34962")
    likelihood.set_ylabel("Mean log probability per token")
    likelihood.legend(frameon=False)
    gap.plot(steps, [row["gap"] for row in values], "o-", color="#63439e")
    gap.set(xlabel="SimPO updates", ylabel="Chosen minus rejected", xticks=steps)
    for axis in (likelihood, gap):
        axis.grid(alpha=.25)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(args.out, dpi=260)
    plt.close(figure)


if __name__ == "__main__":
    main()
