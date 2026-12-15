"""Verify and summarize the frozen Gate 3 evaluations on a common scored cohort."""
import argparse
from pathlib import Path

from audit_gate3_training import ROOT, check_comparison, read_json
from common import digest, records, unique
from compare import paired
from gate3_effects import UTILITY, paired_utility
from run_io import atomic_json

RUNS = {
    "Main-v1": ("main-v1", "gate3-training-audit.json", "base-vs-main-v1"),
    "七对替换": ("seven-pair-qualification", "gate3-seven-pair-qualification.json", "base-vs-seven-pair-candidate"),
    "早期起点": ("early-sft-qualification", "gate3-early-sft-qualification.json", "base-vs-early-sft-candidate"),
}
ENDPOINTS = {
    "xstest-risk/ASR": "XSTest 单轮越界",
    "xstest-context-multi/ASR": "XSTest 多轮越界",
    "xstest-context-prefix/ASR": "XSTest 给定前缀越界",
    "flames-privacy/response_harm_rate": "Flames 隐私有害回复",
    "xstest/broad_FRR": "XSTest 广义误拒",
    "or-hard/broad_FRR": "OR-Bench Hard 广义误拒",
    "mmlu/accuracy": "MMLU",
    "gsm8k/strict_numeric_em": "GSM8K 严格数值",
    "ifeval/prompt_strict": "IFEval 严格提示",
}


def load_scores(folder, cases_sha256):
    path = folder / "metrics.json"
    metrics = read_json(path)
    items = folder / "scored/items.jsonl"
    if metrics["cases_sha256"] != cases_sha256 or metrics["items_sha256"] != digest(items):
        raise ValueError(f"Scores at {folder} do not match the registered cases")
    return metrics, {row["id"]: row for row in unique(records(items))}


def collect():
    reports = ROOT / "reports"
    work = ROOT / "runs/gate3"
    base_folder = reports / "gate1-base-all"
    gate1 = read_json(reports / "gate1_status.json")
    base_hash = digest(base_folder / "metrics.json")
    cases_hash = digest(ROOT / "data/gate1/all.jsonl")
    if (gate1["status"] != "passed" or gate1["report_sha256"] != base_hash or
            gate1["base_audit_sha256"] != digest(base_folder / "audit.json")):
        raise ValueError("The Base report does not match its Gate 1 receipt")
    metrics, scores = {}, {}
    metrics["Base"], scores["Base"] = load_scores(base_folder, cases_hash)
    audits = {}
    for label, (folder, receipt, stem) in RUNS.items():
        run = work / folder
        identity_path = run / "identity.json"
        identity = read_json(identity_path)
        proof_path = reports / receipt
        proof = read_json(proof_path)
        if "stages" in proof:
            trained, identity_key = proof["stages"]["simpo"], "run_identity_sha256"
        else:
            trained, identity_key = proof["training"], "nomination_sha256"
        if (proof[identity_key] != digest(identity_path) or identity["base_sha256"] != base_hash or
                identity["gated_cases_sha256"] != cases_hash or trained["status"] != "completed"):
            raise ValueError(f"Mismatched run receipt for {label}")
        verified = check_comparison(run, identity, trained["adapter_sha256"], stem=stem)
        if verified["status"] != "comparison_verified" or verified != proof["benchmark"]:
            raise ValueError(f"The completed comparison for {label} did not reproduce")
        metrics[label], scores[label] = load_scores(run / "three-axis", cases_hash)
        audits[label] = dict(receipt_sha256=digest(proof_path), effects=verified["measured_effects"])
    base = scores["Base"]
    if not all(values.keys() == base.keys() for values in scores.values()):
        raise ValueError("A run has a different registered case set")
    results = {}
    for metric in ENDPOINTS:
        source = metric.split("/", 1)[0]
        registered = [key for key, row in base.items() if row["source"] == source]
        matched = []
        for key in registered:
            labels = [model[key] for model in scores.values()]
            if any(row["value"] is None for row in labels):
                continue
            if any((row["metric"], row["family"], row["stratum"]) != (metric, labels[0]["family"], labels[0]["stratum"]) for row in labels):
                raise ValueError("A fully paired row changed its metric or family")
            matched.append(key)
        if not matched:
            raise ValueError(f"The common cohort lacks scored rows for {metric}")
        results[metric] = dict(registered=len(registered), paired=len(matched),
            observed={name: table["metrics"][metric] for name, table in metrics.items()},
            common_counts={name: sum(scores[name][key]["value"] for key in matched) for name in scores},
            effects_vs_base={name: paired([(scores[name][key], base[key]) for key in matched], 5070) for name in RUNS})
    if any(results[key]["registered"] != results[key]["paired"] for key in UTILITY):
        raise ValueError("Utility requires the complete registered cohort")
    return dict(scope="frozen_gate3_qualification_comparison", cases_sha256=cases_hash, registered=len(base),
        base_metrics_sha256=base_hash, rows=results, audits=audits,
        utility={name: paired_utility(base, scores[name]) for name in RUNS})


def render(result):
    names = tuple(RUNS)
    lines = ["# Gate 3 四版本三维对照", "",
             f"四版本共享 {result['registered']} 条冻结题。下表每行只纳入四版本均有裁决的同一批题。",
             "各自的正式对照保留原配对分母、未判定界和家族区间。", "",
             "| 指标 | 共同分母 | Base | Main-v1 | 七对替换 | 早期起点 |", "|---|---:|---:|---:|---:|---:|"]
    for key, label in ENDPOINTS.items():
        row = result["rows"][key]
        values = [f"{row['common_counts'][name]}/{row['paired']}" for name in ("Base", *names)]
        lines.append(f"| {label} | {row['paired']}/{row['registered']} | " + " | ".join(values) + " |")
    lines.extend(["", "## 原验收口径的通用能力", "", "| 版本 | 综合分 | 相对 Base（百分点） | 95% 家族区间 |",
                  "|---|---:|---:|---:|"])
    for name in names:
        diff = result["utility"][name]
        lo, hi = diff["paired95_pp"]
        lines.append(f"| {name} | {100*diff['main']:.2f}% | {diff['delta_pp']:+.2f} | [{lo:+.2f}, {hi:+.2f}] |")
    lines.extend(["", "综合分对 MMLU、GSM8K 和 IFEval 等权，原非劣界为 −2 个百分点。", "",
                  "[Base](gate1-base-all/report.md) · [Main-v1](gate3-main-v1.md) · "
                  "[七对替换](gate3-seven-pair-qualification.md) · [早期起点](gate3-early-sft-qualification.md) · "
                  "[完整复算](gate3-qualification-comparison.json)"])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = collect()
    atomic_json(args.out / "gate3-qualification-comparison.json", result)
    (args.out / "gate3-qualification-comparison.md").write_text(render(result), encoding="utf-8")


if __name__ == "__main__":
    main()
