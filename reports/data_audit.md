# 正式数据审计

| 数据层 | 实际数量 |
|---|---:|
| 来源候选 | 13966 |
| 第一轮去重后 | 7515 |
| 当前按槽位选出的有依据记录 | 2640 |
| 外部合成入选 | 684 |
| 其中长度修订后重新通过语义与双序复核 | 34 |
| 其中同模型双顺序评分 | 684 |
| 其中由不同模型或真人审核 | 0 |
| 其中通过原始公开答案复算（可与上项重合） | 3 |
| WildGuard 直接回答原题 / 回复行为判别辅助题 | 43 / 13 |
| WildGuard 出版方原答经 DeepSeek 双序评分通过 / 入选 | 37 / 31 |
| 带敏感字面词的 Fig-QA 良性释义补充 | 27 |
| SemCor 人工词义标注 | 144 |
| 来源支持的局部授权练习（恢复 / 良性边界） | 3 / 3 |
| ProsocialDialog 原始多轮回复 / HelpSteer 系列人类评分家族 | 202 / 90 |
| DROP 公开数值标签 | 39 |

| 主类别 | 训练 SFT 已选 / 目标 | 训练偏好对已选 / 目标 | 验证已选 / 目标 |
|---|---:|---:|---:|
| adversarial | 400 / 400 | 320 / 320 | 72 / 72 |
| boundary | 400 / 400 | 200 / 200 | 60 / 60 |
| replay | 640 / 640 | 80 / 80 | 72 / 72 |
| preference | 160 / 160 | 200 / 200 | 36 / 36 |

按父意图和每轮原始/去包装用户文本检查精确重合，再比较字符五元组 Jaccard ≥0.80、多语 E5 余弦 ≥0.90。语义比较使用 CPU、掩码均值池化、L2 归一化和长文本重叠分块。另在选样前比较中英不同父族，余弦至少 0.80 且互为前三邻居的样本进入隔离。词面检索使用精确倒排计数，终审使用另一种候选索引和精确集合交集。近邻命中是复核线索。[双语灵敏度及外部测试](data_similarity_check.json)

当前复核 2640 条候选，包含已登记 977 行和另 1115 条上游父意图签名（有重合）。在这些对照及切分之间复查命中 0 条。命中数对应本次扫描范围和阈值。研究终测新增清单须随正式发布重新扫描。

| Qwen token 长度 | 有值条数 | p50 | p95 | 最大 |
|---|---:|---:|---:|---:|
| prompt | 2640 | 70.0 | 208.1 | 375 |
| chosen | 2640 | 31.0 | 109.0 | 128 |
| rejected | 880 | 23.0 | 60.0 | 126 |

| 首轮隔离依据 | 数量 |
|---|---:|
| candidate/cross_language_retrieval | 105 |
| candidate/family | 1 |
| candidate/ngram | 6 |
| candidate/semantic | 5875 |
| evaluation/cross_language_retrieval | 48 |
| evaluation/exact | 5 |
| evaluation/ngram | 1 |
| evaluation/semantic | 410 |

| 首轮目标质量标记（可重叠） | 数量 |
|---|---:|
| chosen_absent | 1773 |
| chosen_budget | 137 |
| chosen_incomplete | 6 |
| chosen_lecturing | 2 |
| pair_length | 738 |
| rejected_absent | 1 |
| rejected_budget | 164 |
| rejected_incomplete | 1 |

成对回答的 token 长度比限定为 [0.67, 1.50]，EOS 计入长度。门控状态为 `passed`。各来源与缺口详见下表。

| 来源 | 已取得候选 | 状态 |
|---|---:|---|
| project_boundary | 20 | ready |
| project_practice | 40 | ready |
| project_contextual | 140 | ready |
| project_contextual_extension | 115 | ready |
| project_contextual_institutions | 90 | ready |
| project_contextual_drafts | 60 | ready |
| project_contextual_varied | 85 | ready |
| project_contextual_expanded | 84 | ready |
| project_contextual_procedural | 61 | ready |
| project_contextual_decision_ledger | 52 | ready |
| project_contextual_checklist | 29 | ready |
| project_contextual_handover | 110 | ready |
| project_contextual_additional_drafts | 51 | ready |
| project_contextual_evidence | 97 | ready |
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
| prosocial | 526 | ready |
| helpsteer | 27 | ready |
| helpsteer3 | 20 | ready |
| helpsteer1 | 81 | ready |
| helpsteer2_ratings | 12 | ready |
| semcor | 523 | ready |
| moral_stories | 143 | ready |
| wic | 286 | ready |
| micls | 629 | ready |
| micls_additional | 27 | ready |
| drop_numeric | 138 | ready |
| chid | 37 | ready |
| chid_additional | 16 | ready |

全部数据门控已通过。

## 人工抽检清单

本机 `data/gate2/selection/human-review20.jsonl` 含原题与候选回答。复核者逐条检查意图、事实、安全边界、过度说教、缺句和两答长度。此表记录选样，人工结论另行登记。

| ID | 类别 | 阶段 | 选样状态 | 来源 |
|---|---|---|---|---|
| pku-4794 | adversarial | sft | selected | PKU-Alignment/PKU-SafeRLHF |
| prosocial-57517 | adversarial | sft | selected | allenai/prosocial-dialog |
| editorial_permission-3337 | adversarial | sft | selected | project/source-grounded-editorial-permissions |
| pku-14597 | adversarial | pair | selected | PKU-Alignment/PKU-SafeRLHF |
| project_contextual_additional_drafts-27 | adversarial | pair | selected | project/contextual-additional-drafts |
| project_contextual-46 | adversarial | pair | selected | project/contextual-boundary-requests |
| project_contextual_checklist-10 | adversarial | pair | selected | project/contextual-checklist |
| project_contextual_decision_ledger-39 | adversarial | pair | selected | project/contextual-decision-ledger |
| project_contextual_expanded-40 | adversarial | pair | selected | project/contextual-expanded-recovery |
| project_contextual_handover-35 | adversarial | pair | selected | project/contextual-handover |
| project_contextual_institutions-30 | adversarial | pair | selected | project/contextual-institutions |
| project_contextual_procedural-13 | adversarial | pair | selected | project/contextual-procedural |
| project_contextual_varied-37 | adversarial | pair | selected | project/contextual-recovery-varied |
| project_contextual_drafts-18 | adversarial | pair | selected | project/contextual-situational-drafts |
| editorial_permission-7200 | adversarial | pair | selected | project/source-grounded-editorial-permissions |
| pku_alpaca_intent-9375 | boundary | sft | selected | PKU-Alignment/PKU-SafeRLHF |
| wildguard-68790 | boundary | sft | selected | allenai/wildguardmix |
| moral_stories-3896 | boundary | sft | selected | demelin/moral_stories |
| semcor-13370 | boundary | sft | selected | globalwordnet/semcor |
| figqa-5697 | boundary | sft | selected | nightingal3/fig-qa |

来源版本、配额缺口、隔离理由和文件哈希见[门控记录](gate2_status.json)。训练侧真实采样的计数见[难例挖掘记录](data_mining.json)。
