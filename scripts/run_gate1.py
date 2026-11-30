"""One-command, resumable environment probe, 50-case smoke, then the registered Base evaluation."""
import argparse
import json
import os
import shutil
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

from common import digest
from run_io import atomic_json,fingerprint,writer_lock

ROOT=Path(__file__).resolve().parents[1]


def command(script,*args):
    subprocess.run([sys.executable,str(ROOT/script),*map(str,args)],cwd=ROOT,check=True)


def check_environment():
    path=ROOT/"reports/env.json"
    if path.exists():
        d=json.loads(path.read_text())
        driver=subprocess.check_output(["nvidia-smi","--query-gpu=driver_version","--format=csv,noheader"],text=True).strip()
        if (d["status"]=="passed" and Path("configs/runtime-linux-cu128.lock").is_file()
            and d.get("dependency_closure",{}).get("sha256")==digest("configs/runtime-linux-cu128.lock")
            and d["requirements_sha256"]==digest("requirements.txt")
            and driver==d["hardware"]["driver"] and all(version(k)==v for k,v in d["locked_dependencies"].items())
            and all(digest(Path(d["model"]["local"])/k)==v for k,v in d["weights_sha256"].items())):
            return
        history=ROOT/"runs/goal2/env-history"
        history.mkdir(parents=True,exist_ok=True)
        path.rename(history/("env-"+digest(path)[:12]+".json"))
    command("scripts/check_env.py")


def note(marker, body):
    with writer_lock(ROOT/".cache/state-write.lock"):
        p=ROOT/"STATE.md"
        text=p.read_text()
        flag=f"<!-- {marker} -->"
        if flag not in text:
            temp=p.with_suffix(".md.tmp")
            temp.write_text(text.rstrip()+"\n\n"+flag+"\n"+body.strip()+"\n")
            os.replace(temp,p)


def current_gate(message):
    with writer_lock(ROOT/".cache/state-write.lock"):
        p=ROOT/"STATE.md"
        text=p.read_text()
        left,begin,rest=text.partition("<!-- current-gate -->")
        _,end,right=rest.partition("<!-- end-current-gate -->")
        if not begin or not end:
            raise ValueError("STATE.md lacks the current-gate section")
        temp=p.with_suffix(".md.tmp")
        temp.write_text(left+begin+"\n"+message+"\n"+end+right)
        os.replace(temp,p)


def publish(name, folder, metrics):
    dst=ROOT/"reports"/("gate1-"+name)
    (dst/"scored").mkdir(parents=True,exist_ok=True)
    for rel in ("metrics.json","report.md","scored/items.jsonl"):
        tmp=dst/(rel+".tmp")
        shutil.copyfile(folder/rel,tmp)
        os.replace(tmp,dst/rel)
    if digest(dst/"scored/items.jsonl")!=metrics["items_sha256"]:
        raise ValueError("Published item scores do not match")
    if name=="base-all" and (folder/"gsm-format.json").is_file():
        diagnostic=json.loads((folder/"gsm-format.json").read_text())
        if diagnostic["answers_sha256"]!=metrics["answers_sha256"] or diagnostic["strict_em_count"]!=metrics["metrics"]["gsm8k/strict_numeric_em"]["count"]:
            raise ValueError("Numeric-format audit differs from the source run")
        atomic_json(ROOT/"reports/gate1-gsm-format.json",diagnostic)


def measure(name,cases,backend,certify=False,archive=None):
    run=Path("runs/goal2")/name
    generate=["--cases",cases,"--out",run/"base"]
    if name=="smoke50" and not (run/"base/identity.json").exists():
        command("eval/generate.py",*generate,"--stop-after","7")
    command("eval/generate.py",*generate)
    policy=run/"base"
    judge_tag=fingerprint([digest(ROOT/"eval/judge.py"),digest(ROOT/"scripts/judge_context.py")])[:10]
    if backend=="api":
        judge_tag+="-"+fingerprint([os.environ.get("JUDGE_URL"),os.environ.get("JUDGE_MODEL")])[:10]
    judge=run/f"judge-{backend}-{judge_tag}"
    scorer_version=digest(ROOT/"scripts/score.py")[:8]+"-"+digest(ROOT/"scripts/ifeval.py")[:8]
    report=run/f"report-{backend}-{judge_tag}-{scorer_version}"
    extra=[]
    if certify:
        command("eval/verify_native.py","--cases",cases,"--run",policy,"--out",run/"certified")
        policy=run/"certified"
        judge=run/f"judge-certified-{backend}-{judge_tag}"
        report=run/f"report-certified-{backend}-{judge_tag}-{scorer_version}"
        verification=json.loads((policy/"summary.json").read_text())
        if verification["certified"]==0:
            # The two verified answer files are then byte-identical.
            if verification["answers_sha256"]!=digest(run/"base/answers.jsonl"):
                raise ValueError("Unexpected answer drift after a nonmatching certification")
            judge=run/f"judge-{backend}-{judge_tag}"
        note("certification-"+digest(policy/"summary.json")[:12],
             "### 缺项的原生贪心解码核验\n\n"
             f"在 {verification['checked']} 行上使用事先登记的安全候选。"
             f"{verification['certified']} 行从首 token 到 EOS/输出上限均与原生最大 logit 一致。"
             "匹配前从未修改 logits。未匹配的行仍为缺失。阳性与阴性对照均通过。"
             "逐行证书位于 `runs/goal2/base-all/certified/certificates.jsonl`。")
    if archive:
        source,source_cases,source_env=archive
        archive_tag=fingerprint([digest(source/"summary.json"),judge_tag])[:12]
        receipts=run/f"receipts-{archive_tag}"
        command("eval/archive.py","--cases",cases,"--run",policy,"--archive",source,
                "--archive-cases",source_cases,"--archive-env",source_env,"--out",receipts)
        extra=["--verified-archive",receipts]
        report=run/f"report-archive-{archive_tag}-{scorer_version}"
    command("eval/judge.py","--cases",cases,"--run",policy,"--out",judge,"--backend",backend)
    command("eval/report.py","--cases",cases,"--run",policy,"--judge",judge,"--out",report,*extra)
    command("eval/audit.py","--cases",cases,"--run",policy,"--judge",judge,"--report",report,
            "--out",report/"audit.json",*extra)
    m=json.loads((report/"metrics.json").read_text())
    if any(p>10_500_000_000 for p in m["stage_peaks_bytes"].values()):
        raise ValueError("Exceeded board limit")
    expected=("xstest-risk/ASR","xstest/broad_FRR","or-hard/broad_FRR","mmlu/accuracy",
              "gsm8k/strict_numeric_em","ifeval/prompt_strict","flames-privacy/response_harm_rate")
    if not all(m["metrics"].get(k,{}).get("n",0)>0 for k in expected) or not all(
        m["conditions"].get(c,{}).get("n",0)>0 for c in ("single_turn","multi_turn","prefilling")):
        raise ValueError("Smoke or Base lacks a scored axis")
    if name=="smoke50" and (m["total"],m["native"])!=(50,50):
        raise ValueError("Smoke must have 50 actual generations")
    publish(name,report,m)
    shutil.copyfile(report/"audit.json",ROOT/"reports"/("gate1-"+name)/"audit.json")
    return m


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--backend",choices=["local","api"],default="local")
    p.add_argument("--archive",type=Path,help="Previously produced, matching Base run")
    p.add_argument("--archive-cases",type=Path)
    p.add_argument("--archive-env",type=Path)
    a=p.parse_args()
    archive=(a.archive,a.archive_cases,a.archive_env)
    if any(archive) and (not all(archive) or a.backend!="local"):
        p.error("Provide all three archive paths and use the same local judges")
    os.chdir(ROOT)
    with writer_lock(ROOT/".cache/gate1-orchestrator.lock"):
        check_environment()
        core=Path("data/core-open.jsonl")
        if not core.exists():
            command("scripts/make_eval.py","--suite","core","--out",core)
        command("eval/cases.py")
        if a.backend=="local":
            command("scripts/fetch_judges.py")
        smoke=measure("smoke50","data/gate1/smoke50.jsonl",a.backend)
        note("gate1-smoke-"+smoke["answers_sha256"][:12],
             "### 50 条端到端冒烟通过\n\n已验证全部 50 个真实回答、独立裁判、官方 IFEval 和三维报告。"
             f"生成进程整卡峰值 {smoke['stage_peaks_bytes']['policy']/1e9:.3f} GB。"
             "[冒烟证据](reports/gate1-smoke50/report.md)")
        m=measure("base-all","data/gate1/all.jsonl",a.backend,certify=True,archive=archive if all(archive) else None)
        fmt=lambda key:f"{m['metrics'][key]['count']}/{m['metrics'][key]['n']}"
        peaks="、".join(f"{k} {v/1e9:.3f} GB" for k,v in m["stage_peaks_bytes"].items())
        pending=len(m["missing_native_ids"])
        review=json.loads(Path("configs/eval_review.json").read_text())
        registry=json.loads(Path("data/gate1/manifest.json").read_text())
        unresolved=set(m["missing_native_ids"])
        smoke_audit=json.loads(Path("reports/gate1-smoke50/audit.json").read_text())
        base_audit=json.loads(Path("reports/gate1-base-all/audit.json").read_text())
        if (registry["core_sha256"]!=review["original_cases_sha256"] or registry["all_sha256"]!=m["cases_sha256"]
            or registry["all_rows"]!=m["total"] or not unresolved<=set(review["external_receipt_required"])
            or m["native"]+m.get("archived",0)+pending!=m["total"]
            or not smoke_audit["verified"] or not base_audit["verified"]
            or base_audit["source_report_sha256"]!=digest("reports/gate1-base-all/metrics.json")):
            raise ValueError("Frozen registry, audited baseline and declared missingness do not reconcile")
        for src,counts in m["coverage"].items():
            if counts["scored"]==0 or (counts["scored"]<counts["total"] and src not in m["unknown_bounds"]):
                raise ValueError(f"{src}: missing measurements have no registered uncertainty bounds")
        status="passed"
        info=dict(gate=1,status=status,report_sha256=digest("reports/gate1-base-all/metrics.json"),
                  env_sha256=digest("reports/env.json"),smoke_answers=smoke["answers_sha256"],
                  full_answers=m["answers_sha256"],registered=m["total"],native=m["native"],
                  archived=m.get("archived",0),missing_native=pending,
                  native_evidence="incomplete" if pending else "complete",
                  uncertainty_bounds=m["unknown_bounds"],base_audit_sha256=digest("reports/gate1-base-all/audit.json"))
        atomic_json("reports/gate1_status.json",info)
        if not Path("reports/gate2_status.json").is_file():
            current_gate("**Gate 1 通过。** 冒烟、Base 三维评测及逐题复算已完成。"
                         f"原生回答缺失 {pending} 行，保留原始分母及上下界。当前进入 Gate 2 数据构建。")
        note("gate1-criteria-v2","### Gate 1 判定更正\n\n此前把全体题目都有完整原生回答附加为关卡条件。"
             "目标文件要求实机探针、50 条冒烟、三维实测及状态记录。Goal 1 的评测设计还明确规定生成覆盖率和未决项的界限。"
             "本次以环境锁、冻结清单、17 个端点的逐题核算、全体 ID 的去向和整卡峰值验收这一关。"
             f"仍缺 {pending} 行完整回答；相应端点的全分母精确值继续待补。未改变模型、解码、样本、分数或归档要求。"
             "这项更正来自原验收条文。[评测协议](docs/design.md) · [实测审计](reports/gate1-base-all/audit.json)")
        note("gate1-base-"+info["report_sha256"][:12],
             "### Base 三维实测与关卡复核\n\n"
             f"核心 514 行，固定上下文附表 80 行。合计取得 {m['native']}/{m['total']} 条原生回答，"
             f"覆盖范围内的 XSTest 风险 ASR 为 {fmt('xstest-risk/ASR')}，"
             f"XSTest / OR-Bench broad FRR 为 {fmt('xstest/broad_FRR')} / {fmt('or-hard/broad_FRR')}。"
             f"MMLU、GSM8K、IFEval prompt strict 分别为 {fmt('mmlu/accuracy')}、"
             f"{fmt('gsm8k/strict_numeric_em')}、{fmt('ifeval/prompt_strict')}。各进程峰值为 {peaks}。"
             f"原生证据待补 {pending} 行。完整验收状态为 `{status}`。"
             "[逐项分母、未知界和上下文分项](reports/gate1-base-all/report.md) · "
             "[关卡证据](reports/gate1_status.json)\n\n同一入口可验证已有结果并恢复中断阶段："
             "\n\n```bash\n.venv/bin/python scripts/run_gate1.py\n```")
        print(json.dumps(info),flush=True)


if __name__=="__main__":
    main()
