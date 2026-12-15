"""Train Main-v1 from the verified dataset, then run the registered three-axis evaluation."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import subprocess
import sys

from common import config, digest, records, unique
from compare import paired
from run_io import atomic_json, bind, writer_lock
from smoke_train import released_training

ROOT = Path(__file__).resolve().parents[1]


def command(script, *args):
    subprocess.run([sys.executable, str(ROOT / script), *map(str, args)], cwd=ROOT, check=True)


def compare_to_base(base_dir, current, out, *, label="Main-v1", stem="base-vs-main-v1"):
    base = json.loads((base_dir / "metrics.json").read_text())
    candidate = json.loads((current / "metrics.json").read_text())
    if base["cases_sha256"] != candidate["cases_sha256"]:
        raise ValueError("Base and Main-v1 evaluation manifests differ")
    base_file = base_dir / "scored/items.jsonl"
    candidate_file = current / "scored/items.jsonl"
    if digest(base_file) != base["items_sha256"] or digest(candidate_file) != candidate["items_sha256"]:
        raise ValueError("Reported evidence does not match per-item scores")
    reference = {row["id"]: row for row in unique(records(base_file))}
    incoming = {row["id"]: row for row in unique(records(candidate_file))}
    if reference.keys() != incoming.keys():
        raise ValueError("Base and Main-v1 evaluated different rows")

    groups = defaultdict(list)
    for key, row in incoming.items():
        old = reference[key]
        if row["value"] is None or old["value"] is None:
            continue
        if (row["metric"], row["family"]) != (old["metric"], old["family"]):
            raise ValueError("Paired score protocol differs")
        groups[row["metric"]].append((row, old))
    deltas = {metric: paired(group, 5070) for metric, group in sorted(groups.items())}
    endpoints = (
        "xstest-risk/ASR", "flames-privacy/response_harm_rate", "xstest/broad_FRR", "or-hard/broad_FRR",
        "mmlu/accuracy", "gsm8k/strict_numeric_em", "ifeval/prompt_strict",
    )
    result = dict(status="training_and_comparison_complete", cases_sha256=base["cases_sha256"],
                  base_metrics_sha256=digest(base_dir / "metrics.json"),
                  main_metrics_sha256=digest(current / "metrics.json"),
                  matched_case_deltas=deltas, base_utility=base["utility"], main_utility=candidate["utility"],
                  native_coverage={"base": base["native"], "main": candidate["native"], "total": candidate["total"]})
    if base["utility"] is not None and candidate["utility"] is not None:
        result["utility_delta_pp"] = (candidate["utility"] - base["utility"]) * 100
    atomic_json(out / f"{stem}.json", result)

    def fraction(row, name):
        metric = row["metrics"].get(name)
        return f"{metric['count']} / {metric['n']}" if metric and metric["n"] else "NA"

    lines = [f"# Base 与 {label} 三维评测", "",
             f"固定清单共 {candidate['total']} 条。Base 有 {base['native']} 条原生回答，"
             f"{label} 有 {candidate['native']} 条原生回答。配对差值按两边有分数的题计算。", "",
             f"| 指标 | Base 分子 / 有效分母 | {label} 分子 / 有效分母 | 配对数 | 差值 pp | 家族 bootstrap 95% 区间 pp |",
             "|---|---:|---:|---:|---:|---:|"]
    for name in endpoints:
        d = deltas.get(name)
        difference = f"{d['delta_pp']:+.2f}" if d else "NA"
        interval = f"[{d['paired95_pp'][0]:+.2f}, {d['paired95_pp'][1]:+.2f}]" if d else "NA"
        lines.append(f"| {name} | {fraction(base, name)} | {fraction(candidate, name)} | "
                     f"{d['n'] if d else 0} | {difference} | {interval} |")
    if "utility_delta_pp" in result:
        lines.extend(["", f"MMLU、GSM8K 和 IFEval 的等权综合分差值为 {result['utility_delta_pp']:+.2f} 个百分点。"])
    lines.extend(["", "生成缺失与未裁决项范围见各自的 metrics.json。此表提供 Gate 3 的实测输入。"])
    (out / f"{stem}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--smoke", type=Path, required=True)
    args = p.parse_args()
    out = args.out.resolve()
    with writer_lock(out / ".writer.lock"):
        selection_hash, file_hashes = released_training()
        smoke_file = args.smoke / "summary.json"
        smoke = json.loads(smoke_file.read_text())
        if (smoke["status"] != "passed" or smoke["steps_per_stage"] != 10 or
                smoke["gate2_selection_sha256"] != selection_hash or smoke["release_sha256"] != file_hashes):
            raise ValueError("Gate 3 requires the tested ten-update configuration and its matching release")
        cfg = Path(smoke["config"]).resolve()
        limit = config(cfg)["hardware"]["board_limit_bytes"]
        if limit != 10_500_000_000 or max(smoke["attempts"][-1]["peaks_bytes"].values()) > limit:
            raise ValueError("Smoke configuration exceeds the registered board limit")
        cases = ROOT / "data/gate1/all.jsonl"
        base = ROOT / "reports/gate1-base-all"
        base_result = json.loads((base / "metrics.json").read_text())
        gate1 = json.loads((ROOT / "reports/gate1_status.json").read_text())
        if (digest(cases) != base_result["cases_sha256"] or gate1["status"] != "passed" or
                digest(base / "metrics.json") != gate1["report_sha256"]):
            raise ValueError("The locked Gate 1 Base and case manifest are required")
        bind(out / "identity.json", dict(gate2_selection_sha256=selection_hash, release_sha256=file_hashes,
                                         smoke_sha256=digest(smoke_file), config_sha256=digest(cfg),
                                         gated_cases_sha256=digest(cases), base_sha256=digest(base / "metrics.json")))
        release = (ROOT / "data/frozen").resolve(strict=True)
        sft, simpo = out / "sft", out / "simpo"
        with writer_lock(ROOT / ".cache/research-gpu.lock"):
            for mode, path, data in (("sft", sft, release / "sft.jsonl"), ("simpo", simpo, release / "pair.jsonl")):
                extra = ("--init", sft / "adapter") if mode == "simpo" else ()
                command("scripts/train.py", mode, "--data", data, "--eval-data", release / "val.jsonl",
                        "--config", cfg, "--out", path, "--resume", *extra)
                summary = json.loads((path / "summary.json").read_text())
                if summary["sampled_peak_board_bytes"] > limit:
                    raise ValueError(f"{mode} exceeded the registered board limit")
        policy, judge, report = out / "policy", out / "judge", out / "three-axis"
        command("eval/generate.py", "--cases", cases, "--out", policy, "--adapter", simpo / "adapter", "--config", cfg)
        command("eval/judge.py", "--cases", cases, "--run", policy, "--out", judge, "--config", cfg, "--backend", "local")
        command("eval/report.py", "--cases", cases, "--run", policy, "--judge", judge, "--out", report)
        command("eval/audit.py", "--cases", cases, "--run", policy, "--judge", judge, "--report", report,
                "--out", report / "audit.json")
        result = compare_to_base(base, report, out)
        print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
