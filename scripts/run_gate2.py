"""Resume source acquisition, CPU audit, isolated real on-policy sampling, teacher and release."""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"data"))
from provenance import WORK,atomic_json,digest,gate1,writer_lock
from run_gate1 import current_gate,note


def invoke(path,*args):
    env=dict(os.environ,OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="6")
    if path not in {"data/mine_hard_cases.py","data/native_quality.py"}:
        env["CUDA_VISIBLE_DEVICES"]=""
    subprocess.run([sys.executable,str(ROOT/path),*map(str,args)],cwd=ROOT,env=env,check=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--heldout",nargs="*",type=Path,default=[])
    p.add_argument("--teacher-limit",type=int,help="Submit at most this many packets in this run")
    p.add_argument("--cpu-smoke-model",type=Path,help="Existing local instruct checkpoint for a separate HTTP smoke")
    p.add_argument("--cpu-review-model",type=Path,help="Separate local checkpoint to smoke test both review orders")
    a=p.parse_args()
    os.chdir(ROOT)
    gate1()
    with writer_lock(ROOT/".cache/gate2-orchestrator.lock"):
        invoke("data/build_raw.py")
        invoke("data/register_tests.py")
        invoke("data/check_similarity.py")
        invoke("data/independent.py")
        invoke("data/audit.py","--mode","screen","--heldout",*a.heldout)
        invoke("data/mine_hard_cases.py")
        from teacher import produce
        external=produce(a.teacher_limit)
        atomic_json(ROOT/"reports/teacher_service_status.json",external)
        if (WORK/"teacher/results.jsonl").is_file() and external.get("results_sha256")==digest(WORK/"teacher/results.jsonl"):
            invoke("data/pair_shapes.py")
        invoke("data/shape_repair.py",*(["--limit",a.teacher_limit] if a.teacher_limit is not None else []))
        invoke("data/native_quality.py")
        smoke_failed=False
        try:
            if a.cpu_smoke_model:
                invoke("scripts/smoke_teacher_cpu.py","--model",a.cpu_smoke_model)
            if a.cpu_review_model:
                invoke("scripts/smoke_teacher_cpu.py","--model",a.cpu_review_model,"--review-of",
                       "runs/goal2/teacher-cpu-http-smoke","--out","runs/goal2/reviewer-cpu-http-smoke")
        except subprocess.CalledProcessError:
            smoke_failed=True
        cpu=ROOT/"runs/goal2/teacher-cpu-http-smoke/result.json"
        if cpu.is_file():
            d=json.loads(cpu.read_text())
            if d.get("packets_sha256")==digest(WORK/"mining/teacher-packets.jsonl"):
                atomic_json(ROOT/"reports/teacher_transport_smoke.json",d)
        reviewer=ROOT/"runs/goal2/reviewer-cpu-http-smoke/result.json"
        if reviewer.is_file() and cpu.is_file():
            d=json.loads(reviewer.read_text())
            if d.get("parent_sha256")==digest(cpu):
                atomic_json(ROOT/"reports/reviewer_transport_smoke.json",d)
        invoke("data/audit.py","--mode","release","--heldout",*a.heldout)
        proof=json.loads((ROOT/"reports/gate2_status.json").read_text())
        mining=json.loads((ROOT/"reports/data_mining.json").read_text())
        if proof["status"]=="passed":
            current_gate("**Gate 2 通过。** 正式训练与验证清单已发布，下一关是最长形状的 10 步训练验收。")
        else:
            current_gate("**Gate 1 三维评测已验收，Gate 2 进行中。** "
                         f"来源候选 {proof['raw_rows']} 条，经初筛保留 {proof['screened']} 条。"
                         f"正式配额中的当前候选 {proof['provisional_selected']} 条。"
                         "Gate 3–5 尚未启动。[数据审计](reports/data_audit.md)")
        note("gate2-"+digest(ROOT/"reports/gate2_status.json")[:14],
             "### 第二关数据、难例及审计实测\n\n"
             f"按 5070 种子及父意图预先切分。Base 在 {mining['sampled']} 个训练侧候选上实际生成并退出，"
             f"独立判分及规则标出 {mining['training_flagged_rows']} 条，类型计数 {mining['training_flags']}。"
             f"采样进程整卡峰值 {mining['policy_peak_bytes']/1e9:.3f} GB。"
             f"当前有 {mining['teacher_packets']} 个获范围审查的真实教师任务，服务状态为 \x60{external['status']}\x60。"
             f"入选的外部合成有 {proof['external_in_selection']} 条。"
             f"其中同模型双顺序审核 {proof['external_same_model_in_selection']} 条，不同模型或真人审核 "
             f"{proof['external_distinct_or_human_in_selection']} 条。原始公开答案另可验证 "
             f"{proof['external_publisher_verified_in_selection']} 条。"
             f"本次候选复查命中 {proof['postcheck_threshold_hits']}/{proof['postcheck_rows']}。"
             "该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。"
             "[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · "
             "[配额与状态](reports/gate2_status.json)\n\n"
             "本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。\n\n"
             "\x60\x60\x60bash\n.venv/bin/python scripts/run_gate2.py\n\x60\x60\x60")
        print(json.dumps({k:proof[k] for k in ("status","blockers","provisional_selected","rows_by_partition")}),flush=True)
        return 1 if smoke_failed else (0 if proof["status"]=="passed" else 75)


if __name__=="__main__":
    sys.exit(main())
