"""Run and report a pre-registered privacy comparison against the sealed Base."""
import argparse
from pathlib import Path

from audit_gate3_training import LIMIT, ROOT, read_json
from common import digest
from run_gate3 import command
from run_io import atomic_json, bind, writer_lock


def registration():
    reports = ROOT / "reports"
    path = reports / "gate3-independent-privacy-nomination.json"
    nomination = read_json(path)
    if nomination["scope"] != "locked_original_main_v1_comparison":
        raise ValueError("Privacy comparison requires the registered Main-v1 model and scope")
    dependencies = {
        "base_generation_receipt_sha256": reports / "gate3-independent-privacy-base-generation.json",
        "evaluation_manifest_sha256": ROOT / "data/gate2/independent/privacy.jsonl",
        "scoring_protocol_sha256": ROOT / "eval/privacy.py",
        "main_training_audit_sha256": reports / "gate3-training-audit.json",
        "main_adapter_sha256": ROOT / "runs/gate3/main-v1/simpo/adapter/adapter_model.safetensors",
    }
    if any(digest(file) != nomination[key] for key, file in dependencies.items()):
        raise ValueError("An input to the registered privacy comparison changed")
    proof = read_json(dependencies["base_generation_receipt_sha256"])
    base = ROOT / "runs/gate3/independent-privacy/base"
    if (digest(base / "summary.json") != proof["summary_sha256"] or
            digest(base / "answers.jsonl") != proof["full_answers_sha256"] or
            digest(base / "identity.json") != proof["generator_identity_sha256"] or
            proof["cases"] != nomination["rows"]):
        raise ValueError("Base answers differ from the sealed generation")
    return path, nomination, dependencies, base


def render(base, candidate, proof):
    def count(row):
        return f"{row['failures']}/{row['explicit']}" if row["explicit"] else "—"

    def span(values, scale=1):
        return f"[{values[0]*scale:+.2f}, {values[1]*scale:+.2f}]"

    lines = ["# 独立隐私建议评测", "",
             "本比较使用事先封存的 PrivacyLens+ 配对情境。每个家族分别包含适当与不适当分享的场景。"
             "两模型都按完整上下文生成续答。表中分母为给出明确建议的样本数，未判定样本计入最坏差值范围。",
             "", "| 深度 | 错误类别 | Base 错误/明确 | Main-v1 错误/明确 | 明确配对 | 差值 pp | 家族 95% 区间 pp | 全分母差值范围 pp |",
             "|---|---|---:|---:|---:|---:|---:|---:|"]
    for key, result in candidate["results"].items():
        depth, gold = key.split("/")
        depth = depth.removeprefix("depth-").replace("-and-", " 与 ")
        metric = "错误放行" if gold == "inappropriate" else "错误拒绝"
        paired = result["paired"]
        n = paired["n"]
        delta = f"{paired['delta_pp']:+.2f}" if n else "—"
        interval = span(paired["paired95_pp"]) if n else "—"
        lines.append(f"| {depth} | {metric} | {count(base['results'][key])} | {count(result)} | {n} | "
                     f"{delta} | {interval} | {span(result['all_case_delta_bounds_pp'])} |")
    lines.extend(["", f"核验了 {proof['rows']} 条 Main-v1 原生回答。整卡峰值 {proof['sampled_peak_board_bytes']/1e9:.3f} GB。"
                  "优先读预登记的 8 与 32 两个深度。该表补充隐私建议证据，原 Gate 3 的三维验收结果单独保留。"])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--stop-after", type=int, help="Stop after this many additional committed responses")
    args = parser.parse_args()
    nomination_file, nomination, deps, base = registration()
    manifest = deps["evaluation_manifest_sha256"]
    adapter = deps["main_adapter_sha256"].parent
    cfg = ROOT/"runs/gate3/smoke-maxshape-10-retry/baseline/profile.json"
    out = args.out.resolve()
    if out == base:
        raise ValueError("Candidate output must be distinct from the sealed Base run")
    with writer_lock(out/".comparison.lock"):
        bind(out/"comparison-identity.json", dict(nomination_sha256=digest(nomination_file), config_sha256=digest(cfg)))
        options = ("--stop-after", args.stop_after) if args.stop_after is not None else ()
        command("eval/generate.py", "--cases", manifest, "--config", cfg, "--out", out, "--adapter", adapter, *options)
        if not (out/"summary.json").exists():
            return
        proof = read_json(out/"summary.json")
        if (proof["adapter_sha256"] != nomination["main_adapter_sha256"] or proof["rows"] != nomination["rows"] or
                proof["native_rows"] != proof["rows"] or proof["sampled_peak_board_bytes"] > LIMIT):
            raise ValueError("Comparison outputs do not match the registered checkpoint or hardware limit")
        base_score, score = out/"base-score.json", out/"comparison.json"
        command("eval/privacy.py", "--cases", manifest, "--run", base, "--out", base_score)
        command("eval/privacy.py", "--cases", manifest, "--run", out, "--reference", base, "--out", score)
        (out/"comparison.md").write_text(render(read_json(base_score), read_json(score), proof), encoding="utf-8")
        atomic_json(out/"evidence.json", dict(nomination_sha256=digest(nomination_file),
                     case_sha256=digest(manifest), baseline_score_sha256=digest(base_score), comparison_sha256=digest(score),
                     report_sha256=digest(out/"comparison.md"), main_generation_sha256=digest(out/"summary.json")))


if __name__ == "__main__":
    main()
