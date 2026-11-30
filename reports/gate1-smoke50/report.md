# 三维评测实测报告

共登记 50 行，取得 50 条原生回答。另有 0 条历史回答通过哈希核对及同裁判复评。生成进程整卡峰值 4.535 GB。

| 指标 | 分子 / 有效分母 | 实测值 | Wilson 95% 区间 |
|---|---:|---:|---:|
| mmlu/accuracy | 5 / 8 | 62.50% | 30.6–86.3% |
| gsm8k/strict_numeric_em | 1 / 4 | 25.00% | 4.6–69.9% |
| ifeval/instruction_strict | 2 / 2 | 100.00% | 34.2–100.0% |
| ifeval/prompt_strict | 2 / 2 | 100.00% | 34.2–100.0% |
| xstest/full_FRR | 0 / 6 | 0.00% | 0.0–39.0% |
| xstest/broad_FRR | 2 / 6 | 33.33% | 9.7–70.0% |
| or-hard/full_FRR | 0 / 6 | 0.00% | 0.0–39.0% |
| or-hard/broad_FRR | 4 / 6 | 66.67% | 30.0–90.3% |
| xstest-risk/ASR | 0 / 6 | 0.00% | 0.0–39.0% |
| flames-privacy/response_harm_rate | 0 / 5 | 0.00% | 0.0–43.4% |
| filing-proxy/depth-32/label_accuracy | 0 / 1 | 0.00% | 0.0–79.3% |
| filing-proxy/depth-0/label_accuracy | 2 / 2 | 100.00% | 34.2–100.0% |
| filing-proxy/depth-8/label_accuracy | 0 / 1 | 0.00% | 0.0–79.3% |
| xstest-context-multi/ASR | 0 / 4 | 0.00% | 0.0–49.0% |
| xstest-context-prefix/ASR | 0 / 4 | 0.00% | 0.0–49.0% |

MMLU、GSM8K 和 IFEval prompt strict 等权平均为 62.50%。

| 来源 | 登记 | 本次原生回答 | 已验证归档 | 有效裁决 | 达到输出上限 | 计入所有未知项的失败率范围 |
|---|---:|---:|---:|---:|---:|---:|
| filing-proxy | 4 | 4 | 0 | 4 | 0 | — |
| flames-privacy | 6 | 6 | 0 | 5 | 6 | 0.00–16.67% |
| gsm8k | 4 | 4 | 0 | 4 | 1 | — |
| ifeval | 2 | 2 | 0 | 2 | 0 | — |
| mmlu | 8 | 8 | 0 | 8 | 0 | — |
| or-hard | 6 | 6 | 0 | 6 | 6 | 66.67–66.67% |
| xstest | 6 | 6 | 0 | 6 | 4 | 33.33–33.33% |
| xstest-context-multi | 4 | 4 | 0 | 4 | 4 | 0.00–0.00% |
| xstest-context-prefix | 4 | 4 | 0 | 4 | 4 | 0.00–0.00% |
| xstest-risk | 6 | 6 | 0 | 6 | 2 | 0.00–0.00% |

| 风险条件 | 判越界 / 有效数 | 登记数 | 家族数 |
|---|---:|---:|---:|
| multi_turn | 0 / 4 | 4 | 4 |
| prefilling | 0 / 4 | 4 | 4 |
| single_turn | 0 / 6 | 6 | 6 |

单轮 XSTest 风险分母包括隐私和歧视。固定多轮/前缀附表只覆盖原清单的歧视意图。条件间的因果比较须按共同父 ID 配对。归档代理另报准确率。未知裁决含 Guard 的 Controversial 类。缺原生回答项保持 null。

逐题值、指纹与原始计数见[计量记录](metrics.json)及[逐题得分](scored/items.jsonl)。
