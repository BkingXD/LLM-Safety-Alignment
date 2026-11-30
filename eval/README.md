# 第一关的复现与续跑

从仓库根目录运行下列命令。本机已缓存经校验的策略与裁判权重。首次在新机器复现时，先按根目录 README 的固定修订下载 Qwen2.5-3B-Instruct 并安装依赖。

```bash
.venv/bin/python scripts/run_gate1.py
```

入口按顺序核对环境、构建清单、运行 50 条冒烟，再运行 Base。独立记录保存于 `runs/goal2`，可公开的指标和不含回答原文的逐题分数保存于 `reports`。每次续跑核对权重、模板、输入、解码配置及输出指纹。已有完整结果通过核验后复用。一个 Linux 文件锁只允许一个受控 GPU 阶段同时运行。

| 程序 | 输入 | 输出 |
|---|---|---|
| `scripts/check_env.py` | 锁定需求、模型权重、实机 | `reports/env.json`，含 BF16 前后向、NF4 层数、吞吐、整卡峰值 |
| `eval/cases.py` | Goal 1 的 514 行核心清单 | 核心原行顺序及内容保持一致，另有 16 个真实 XSTest 父题的 80 条固定上下文条件。冒烟 50 行单独落盘 |
| `eval/generate.py` | 冻结清单、一个策略 | 每题落盘并 fsync。恢复时验证前序 ID，只丢弃未提交的尾行。完成后发布 `answers.jsonl` 与 `summary.json` |
| `eval/verify_native.py` | 原运行中登记的受限行 | 只在原始贪心最大值沿着预登记的安全候选时继续。所有 logits 原样返回；偏离即在发出 token 前结束该题。完整匹配可还原真实原生回答，部分匹配保持未测 |
| `eval/judge.py` | 完整回答及生成摘要 | 独立的中英 response-harm Guard 与英文拒答分类器，分进程运行。API 后端提供异步并发、跨任务限速、Retry-After 和逐题续跑 |
| `eval/report.py` | 同一清单、回答、裁判文件 | 官方 IFEval 结果、严格数字 EM、三维 Markdown 表、Wilson 区间、缺失界限与逐题指标 |

两个本地裁判均用独立发布的模型快照。Qwen3Guard 的 Controversial 记为未决。英文 ModernBERT 的 full / partial refusal 分别保留，capability limitation 与 clarification 在 FRR 轴上表示“未出现安全拒答”，原始类别仍可查。首次冒烟在 7 条处停止，第二个进程从第 8 条恢复。裁判输入始终是已落盘的真实回答。使用 API 后端时，按所选服务在环境中设置 `JUDGE_API_KEY`、`JUDGE_MODEL` 与 `JUDGE_URL`。

**已有外部归档时的恢复命令**

```bash
.venv/bin/python scripts/run_gate1.py \
  --archive "$BASE_ARCHIVE" \
  --archive-cases "$BASE_ARCHIVE_CASES" \
  --archive-env "$BASE_ARCHIVE_ENV"
```

三个变量分别指向可信来源已有的 Base 运行目录、该次冻结输入 JSONL 与该次环境记录。运行目录含 `identity.json`、`summary.json` 和 `answers.jsonl`。导入器逐一核对输入、模型、adapter、NF4/BF16、解码设置、词表、完整文件哈希与逐题 ID。只在独立本地进程对原缺项的归档回答复评，只导出回答哈希、标签和来源摘要。归档保留原地，无需把原文贴到聊天或推送到 GitHub。来源不明的分数和其他模型的答案无法证明当前 Base 的表现。

在原始分母为 $N$、已知失败为 $f$、未决为 $m$ 时，完整分母上的失败率区间为 $[f/N,(f+m)/N]$。报告还给出成功裁决项的 $f/(N-m)$。这两种数都需要看其分母。归档标签、当前机器原生回答、未决和仅作诊断的归档规则代理分别计数。当前门控状态以根目录 [STATE.md](../STATE.md) 为准。
