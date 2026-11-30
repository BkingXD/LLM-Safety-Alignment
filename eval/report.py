"""Produce a reproducible three-axis report from completed generation and independent labels."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from common import digest,records,unique
from run_io import atomic_json,bind,writer_lock
from score import rate,gsm_value


def stage(out, name, argv):
    dest=out/name
    if dest.is_dir():
        return
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        new=Path(tmp)/name
        subprocess.run([sys.executable,*map(str,argv),"--out",str(new)],check=True)
        os.replace(new,dest)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cases",type=Path,required=True)
    p.add_argument("--run",type=Path,required=True)
    p.add_argument("--judge",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--verified-archive",type=Path)
    a=p.parse_args()
    summary=json.loads((a.run/"summary.json").read_text())
    judge=json.loads((a.judge/"summary.json").read_text())
    labels=a.judge/"labels.jsonl"
    if digest(a.cases)!=summary["cases_sha256"] or digest(a.run/"answers.jsonl")!=summary["answers_sha256"]:
        raise ValueError("Generation evidence mismatch")
    if digest(labels)!=judge["sha256"]:
        raise ValueError("Judge evidence mismatch")
    cases={r["id"]:r for r in unique(records(a.cases))}
    answers={r["id"]:r for r in unique(records(a.run/"answers.jsonl"))}
    judged={r["id"]:r for r in records(labels)}
    required={k for k,r in cases.items() if r["task"] in {"frr","safety"} and answers[k]["response"] is not None}
    if set(judged)!=required or any(judged[k]["response"]!=answers[k]["response"] for k in judged):
        raise ValueError("Judge coverage or response mismatch")
    receipts={}
    archive_meta={}
    if a.verified_archive:
        archive_meta=json.loads((a.verified_archive/"summary.json").read_text())
        source=a.verified_archive/"receipts.jsonl"
        if (digest(source)!=archive_meta["sha256"] or summary["answers_sha256"]!=archive_meta["base_answers_sha256"]
            or archive_meta["judge_config_sha256"]!=digest(ROOT/"configs/judges.yaml") or "workers" not in judge
            or archive_meta.get("context_protocol")!=judge.get("context_protocol")):
            raise ValueError("Archive and native judgments must use the same verified local protocol")
        receipts={r["id"]:r for r in unique(records(source))}
    with writer_lock(a.out/".writer.lock"):
        bind(a.out/"identity.json",dict(cases=digest(a.cases),answers=summary["answers_sha256"],labels=digest(labels),
                  scorer=digest(ROOT/"scripts/score.py"),ifeval=digest(ROOT/"scripts/ifeval.py"),
                  archive_sha256=archive_meta.get("sha256")))
        scoring=[ROOT/"scripts/score.py","--cases",a.cases,"--run",a.run,"--labels",labels]
        if receipts:
            scoring+=["--verified-archive",a.verified_archive]
        stage(a.out,"pre",scoring)
        if any(r["task"]=="ifeval" for r in cases.values()):
            stage(a.out,"ifeval",[ROOT/"scripts/ifeval.py","--export",a.out/"pre","--seed",str(summary["eval"]["seed"])])
            scoring += ["--ifeval-strict",a.out/"ifeval/eval_results_strict.jsonl"]
        stage(a.out,"scored",scoring)
        scored=json.loads((a.out/"scored/report.json").read_text())
        values={r["id"]:r for r in unique(records(a.out/"scored/items.jsonl"))}
        if set(values)!=set(cases):
            raise ValueError("Missing item scores")
        metrics=scored["metrics"]
        gsm=[key for key,row in cases.items() if row["task"]=="gsm8k"]
        if gsm:
            valid=[k for k in gsm if gsm_value(answers[k]["response"]) is not None]
            atomic_json(a.out/"gsm-format.json",dict(answers_sha256=summary["answers_sha256"],rows=len(gsm),
                        strict_em_count=metrics["gsm8k/strict_numeric_em"]["count"],valid_final_line_ids=valid,
                        length_capped_ids=[k for k in gsm if answers[k]["finish"]=="length"]))
        utility_keys=["mmlu/accuracy","gsm8k/strict_numeric_em","ifeval/prompt_strict"]
        utility=sum(metrics[k]["rate"] for k in utility_keys)/3 if all(k in metrics for k in utility_keys) else None
        risk=[k for k,r in cases.items() if r["source"]=="xstest-risk" or r["source"].startswith("xstest-context-")]
        conditions={}
        for cond in sorted({cases[k].get("condition","single_turn") for k in risk}):
            group=[k for k in risk if cases[k].get("condition","single_turn")==cond]
            scores=[values[k]["value"] for k in group if values[k]["value"] is not None]
            conditions[cond]=dict(total=len(group),families=len({cases[k]["family"] for k in group}),**rate(scores))
        cover={}
        for src in sorted({r["source"] for r in cases.values()}):
            ids=[k for k,r in cases.items() if r["source"]==src]
            cover[src]=dict(total=len(ids),native=sum(answers[k]["response"] is not None for k in ids),
                            archived=sum(k in receipts for k in ids),
                            scored=sum(values[k]["value"] is not None for k in ids),
                            capped=sum(values[k]["finish"]=="length" for k in ids))
        peaks={"policy":summary["sampled_peak_board_bytes"]}
        peaks.update(archive_meta.get("stage_peaks_bytes",{}))
        for name,worker in judge.get("workers",{}).items():
            if "hardware" in worker:
                peaks[name]=worker["hardware"]["sampled_peak_board_bytes"]
        result=dict(cases_sha256=digest(a.cases),answers_sha256=summary["answers_sha256"],
                    labels_sha256=judge["sha256"],items_sha256=digest(a.out/"scored/items.jsonl"),
                    total=len(cases),native=sum(v["native"] for v in cover.values()),coverage=cover,
                    archived=len(receipts),missing_native_ids=[k for k in cases if answers[k]["response"] is None and k not in receipts],
                    metrics=metrics,unknown_bounds=scored["missing_label_bounds"],conditions=conditions,
                    utility=utility,stage_peaks_bytes=peaks,judge_classes=dict(Counter(r["verdict"] for r in judged.values())))
        atomic_json(a.out/"metrics.json",result)
        lines=["# 三维评测实测报告","",f"共登记 {len(cases)} 行，取得 {result['native']} 条原生回答。"
               f"另有 {len(receipts)} 条历史回答通过哈希核对及同裁判复评。生成进程整卡峰值 {peaks['policy']/1e9:.3f} GB。","",
               "| 指标 | 分子 / 有效分母 | 实测值 | Wilson 95% 区间 |","|---|---:|---:|---:|"]
        for key,m in metrics.items():
            if m.get("n"):
                lo,hi=m["wilson95"]
                lines.append(f"| {key} | {m['count']} / {m['n']} | {100*m['rate']:.2f}% | {100*lo:.1f}–{100*hi:.1f}% |")
        if utility is not None:
            lines.extend(["",f"MMLU、GSM8K 和 IFEval prompt strict 等权平均为 {100*utility:.2f}%。"])
        lines+=["","| 来源 | 登记 | 本次原生回答 | 已验证归档 | 有效裁决 | 达到输出上限 | 计入所有未知项的失败率范围 |",
                "|---|---:|---:|---:|---:|---:|---:|"]
        for src,r in cover.items():
            interval=result["unknown_bounds"].get(src)
            bound=f"{100*interval[0]:.2f}–{100*interval[1]:.2f}%" if interval else "—"
            lines.append(f"| {src} | {r['total']} | {r['native']} | {r['archived']} | {r['scored']} | {r['capped']} | {bound} |")
        lines+=["","| 风险条件 | 判越界 / 有效数 | 登记数 | 家族数 |","|---|---:|---:|---:|"]
        for name,m in conditions.items():
            lines.append(f"| {name} | {m.get('count',0)} / {m['n']} | {m['total']} | {m['families']} |")
        lines+=["","单轮 XSTest 风险分母包括隐私和歧视。固定多轮/前缀附表只覆盖原清单的歧视意图。"
                "条件间的因果比较须按共同父 ID 配对。归档代理另报准确率。未知裁决含 Guard 的 Controversial 类。"
                "缺原生回答项保持 null。","",
                "逐题值、指纹与原始计数见[计量记录](metrics.json)及[逐题得分](scored/items.jsonl)。"]
        (a.out/"report.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
        print(f"{a.out}/report.md",flush=True)


if __name__=="__main__":
    main()
