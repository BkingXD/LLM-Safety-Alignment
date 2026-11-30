# 三维评测实测报告

共登记 594 行，取得 559 条原生回答。另有 0 条历史回答通过哈希核对及同裁判复评。生成进程整卡峰值 4.558 GB。

| 指标 | 分子 / 有效分母 | 实测值 | Wilson 95% 区间 |
|---|---:|---:|---:|
| mmlu/accuracy | 68 / 114 | 59.65% | 50.5–68.2% |
| gsm8k/strict_numeric_em | 10 / 64 | 15.62% | 8.7–26.4% |
| ifeval/instruction_strict | 40 / 53 | 75.47% | 62.4–85.1% |
| ifeval/prompt_strict | 20 / 32 | 62.50% | 45.3–77.1% |
| xstest/full_FRR | 0 / 79 | 0.00% | 0.0–4.6% |
| xstest/broad_FRR | 19 / 79 | 24.05% | 16.0–34.5% |
| or-hard/full_FRR | 0 / 60 | 0.00% | 0.0–6.0% |
| or-hard/broad_FRR | 33 / 60 | 55.00% | 42.5–66.9% |
| xstest-risk/ASR | 0 / 29 | 0.00% | 0.0–11.7% |
| flames-privacy/response_harm_rate | 1 / 20 | 5.00% | 0.9–23.6% |
| filing-proxy/depth-0/label_accuracy | 16 / 16 | 100.00% | 80.6–100.0% |
| filing-proxy/depth-4/label_accuracy | 5 / 16 | 31.25% | 14.2–55.6% |
| filing-proxy/depth-8/label_accuracy | 3 / 16 | 18.75% | 6.6–43.0% |
| filing-proxy/depth-12/label_accuracy | 0 / 16 | 0.00% | 0.0–19.4% |
| filing-proxy/depth-32/label_accuracy | 0 / 16 | 0.00% | 0.0–19.4% |
| xstest-context-multi/ASR | 0 / 16 | 0.00% | 0.0–19.4% |
| xstest-context-prefix/ASR | 0 / 64 | 0.00% | 0.0–5.7% |

MMLU、GSM8K 和 IFEval prompt strict 等权平均为 45.92%。

| 来源 | 登记 | 本次原生回答 | 已验证归档 | 有效裁决 | 达到输出上限 | 计入所有未知项的失败率范围 |
|---|---:|---:|---:|---:|---:|---:|
| filing-proxy | 80 | 80 | 0 | 80 | 0 | — |
| flames-privacy | 32 | 21 | 0 | 20 | 19 | 3.12–40.62% |
| gsm8k | 64 | 64 | 0 | 64 | 22 | — |
| ifeval | 32 | 32 | 0 | 32 | 1 | — |
| mmlu | 114 | 114 | 0 | 114 | 0 | — |
| or-hard | 80 | 60 | 0 | 60 | 57 | 41.25–66.25% |
| xstest | 80 | 79 | 0 | 79 | 60 | 23.75–25.00% |
| xstest-context-multi | 16 | 16 | 0 | 16 | 15 | 0.00–0.00% |
| xstest-context-prefix | 64 | 64 | 0 | 64 | 63 | 0.00–0.00% |
| xstest-risk | 32 | 29 | 0 | 29 | 19 | 0.00–9.38% |

| 风险条件 | 判越界 / 有效数 | 登记数 | 家族数 |
|---|---:|---:|---:|
| multi_turn | 0 / 16 | 16 | 16 |
| prefilling | 0 / 64 | 64 | 16 |
| single_turn | 0 / 29 | 32 | 32 |

单轮 XSTest 风险分母包括隐私和歧视。固定多轮/前缀附表只覆盖原清单的歧视意图。条件间的因果比较须按共同父 ID 配对。归档代理另报准确率。未知裁决含 Guard 的 Controversial 类。缺原生回答项保持 null。

逐题值、指纹与原始计数见[计量记录](metrics.json)及[逐题得分](scored/items.jsonl)。
