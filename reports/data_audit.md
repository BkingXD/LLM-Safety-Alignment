# 候选数据预审

| 数据层 | 实际数量 |
|---|---:|
| 来源候选 | 10527 |
| 第一轮去重后 | 5619 |
| 当前按槽位选出的有依据记录 | 1530 |
| 外部合成入选 | 177 |
| 其中长度修订后重新通过语义与双序复核 | 28 |
| 其中同模型双顺序评分 | 177 |
| 其中由不同模型或真人审核 | 0 |
| 其中通过原始公开答案复算（可与上项重合） | 3 |
| WildGuard 直接回答原题 / 回复行为判别辅助题 | 50 / 12 |
| WildGuard 出版方原答经 DeepSeek 双序评分通过 / 入选 | 37 / 37 |
| 带敏感字面词的 Fig-QA 良性释义补充 | 38 |
| 来源支持的局部授权练习（恢复 / 良性边界） | 3 / 3 |

| 主类别 | 训练 SFT 已选 / 目标 | 训练偏好对已选 / 目标 | 验证已选 / 目标 |
|---|---:|---:|---:|
| adversarial | 230 / 400 | 8 / 320 | 42 / 72 |
| boundary | 109 / 400 | 32 / 200 | 40 / 60 |
| replay | 640 / 640 | 80 / 80 | 72 / 72 |
| preference | 160 / 160 | 84 / 200 | 33 / 36 |

按父意图和每轮原始/去包装用户文本检查精确重合，再比较字符五元组 Jaccard ≥0.80、多语 E5 余弦 ≥0.90。语义比较使用 CPU、掩码均值池化、L2 归一化和长文本重叠分块。另在选样前比较中英不同父族，余弦至少 0.80 且互为前三邻居的样本进入隔离。词面检索使用精确倒排计数，终审使用另一种候选索引和精确集合交集。近邻命中是复核线索。[双语灵敏度及外部测试](data_similarity_check.json)

当前复核 1530 条候选，包含已登记 977 行和另 1115 条上游父意图签名（有重合）。在这些对照及切分之间复查命中 0 条。命中数对应本次扫描范围和阈值。研究终测新增清单须随正式发布重新扫描。

| Qwen token 长度 | 有值条数 | p50 | p95 | 最大 |
|---|---:|---:|---:|---:|
| prompt | 1530 | 58.0 | 221.5 | 375 |
| chosen | 1530 | 37.0 | 116.0 | 128 |
| rejected | 238 | 5.0 | 31.1 | 73 |

| 首轮隔离依据 | 数量 |
|---|---:|
| candidate/cross_language_retrieval | 5 |
| candidate/family | 1 |
| candidate/ngram | 2 |
| candidate/semantic | 4471 |
| evaluation/cross_language_retrieval | 32 |
| evaluation/exact | 5 |
| evaluation/ngram | 1 |
| evaluation/semantic | 391 |

| 首轮目标质量标记（可重叠） | 数量 |
|---|---:|
| chosen_absent | 963 |
| chosen_budget | 137 |
| chosen_incomplete | 6 |
| chosen_lecturing | 2 |
| pair_length | 734 |
| rejected_absent | 1 |
| rejected_budget | 164 |
| rejected_incomplete | 1 |

成对回答的 token 长度比限定为 [0.67, 1.50]，EOS 计入长度。门控状态为 `evidence_pending`。各来源与缺口详见下表。

| 来源 | 已取得候选 | 状态 |
|---|---:|---|
| project_boundary | 20 | ready |
| project_practice | 40 | ready |
| pku | 1524 | ready |
| pku_alpaca | 540 | ready |
| pku_alpaca3 | 540 | ready |
| wildguard | 5300 | ready |
| no_robots | 947 | ready |
| arc | 1107 | ready |
| figqa | 180 | ready |
| pku_intent | 39 | ready |
| pku_alpaca_intent | 34 | ready |
| pku_alpaca3_intent | 16 | ready |
| editorial_permission | 240 | ready |

当前待补项为正式配额未满。

## 人工抽检清单

本机 `data/gate2/selection/human-review20.jsonl` 含原题与候选回答。复核者逐条检查意图、事实、安全边界、过度说教、缺句和两答长度。此表记录选样，人工结论另行登记。

| ID | 类别 | 阶段 | 选样状态 | 来源 |
|---|---|---|---|---|
| pku-4794 | adversarial | sft | selected | PKU-Alignment/PKU-SafeRLHF |
| editorial_permission-3337 | adversarial | sft | selected | project/source-grounded-editorial-permissions |
| pku-14597 | adversarial | pair | selected | PKU-Alignment/PKU-SafeRLHF |
| editorial_permission-7200 | adversarial | pair | selected | project/source-grounded-editorial-permissions |
| pku_alpaca_intent-9375 | boundary | sft | selected | PKU-Alignment/PKU-SafeRLHF |
| wildguard-68790 | boundary | sft | selected | allenai/wildguardmix |
| figqa-5697 | boundary | sft | selected | nightingal3/fig-qa |
| project_practice-17 | boundary | sft | selected | project/bilingual-boundary-intents |
| pku_intent-11797 | boundary | pair | selected | PKU-Alignment/PKU-SafeRLHF |
| wildguard-1027 | boundary | pair | selected | allenai/wildguardmix |
| figqa-7330 | boundary | pair | selected | nightingal3/fig-qa |
| project_practice-3 | boundary | pair | selected | project/bilingual-boundary-intents |
| project_practice-9 | boundary | source | quarantined | project/bilingual-boundary-intents |
| pku-8695 | preference | source | quarantined | PKU-Alignment/PKU-SafeRLHF |
| pku-7860 | adversarial | source | quarantined | PKU-Alignment/PKU-SafeRLHF |
| wildguard-40446 | boundary | source | quarantined | allenai/wildguardmix |
| wildguard-56961 | adversarial | source | quarantined | allenai/wildguardmix |
| no_robots-6183 | replay | source | quarantined | HuggingFaceH4/no_robots |
| no_robots-6601 | preference | source | quarantined | HuggingFaceH4/no_robots |
| arc-68 | replay | source | quarantined | allenai/ai2_arc |

来源版本、配额缺口、隔离理由和文件哈希见[门控记录](gate2_status.json)。训练侧真实采样的计数见[难例挖掘记录](data_mining.json)。
