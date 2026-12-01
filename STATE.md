# RTX 5070 安全后训练执行记录

## 当前关卡

<!-- current-gate -->
**Gate 2 已通过。Gate 3 正式训练已完成，正在评测。** Main-v1 完成 200 步 SFT 和 100 步 SimPO，整卡采样峰值分别为 6.252 GB 和 6.183 GB。评测使用 Gate 1 固定清单。[训练审计](reports/gate3-training-audit.json) · [训练曲线](reports/gate3-training-curves.png)
<!-- end-current-gate -->

### 2026-12-01 数据检查点

同一数据配方下，已核对 1,584 个训练家族、190 个验证家族的来源、质量证据和训练编码。1,774 条复查在登记的精确、字符五元组、多语语义和跨语言近邻规则下均未命中留出集。用 Python 哈希种子 371 和 812 复跑，47 份候选与报告文件的指纹一致，1,265 份外部请求回执均复用。训练侧采样峰值为 4.808 GB。[数据审计](reports/data_audit.md) · [续跑核验](reports/gate2-resume-check.json)

入选 155 条 ProsocialDialog 原始多轮监督和 112 对 HelpSteer 系列人类评分样本。HelpSteer2、HelpSteer、HelpSteer3 分别入选 23、69、20 对。三种标注依据分别为逐答和独立配对评分一致、原始人工帮助度与正确性评分、逐答反馈档位和独立配对评分一致。HelpSteer 和 HelpSteer3 的本地 Guard 进程峰值分别为 3.658、3.604 GB。[多轮来源](reports/data_prosocial_source.json) · [HelpSteer 登记](reports/data_helpsteer1_source.json) · [HelpSteer3 登记](reports/data_helpsteer3_source.json)

距正式配额还差 866 个家族，其中良性边界 479 个、对抗偏好 341 个、对抗多轮 SFT 35 个、通用偏好质量 11 个。补充源考察中，FalseReject 原始训练答复的长度是主要限制。在初步词表筛查后，仅 21 条原答或发布方最终答段落在 128-token 预算内，这批来源未进入当前候选。WildGuard 已锁定文件的剩余普通良性原题中，以逐题最短的原始安全回答重算，现有原始池外未检出同时满足现行长度和披露筛查的原答对。[正式配额](reports/gate2_status.json)

### 2026-12-01 多轮 SFT 与边界请求审计

ProsocialDialog 同一训练文件扩大到 1,500 个本地安全筛查家族，7,668 个视图由锁定 Guard 评分，采样整卡峰值 3.560 GB。登记 526 个家族，上一批 319 个家族均保留。最终选用 203 条 ProsocialDialog 多轮监督，已补齐对抗多轮 SFT 槽位。[来源登记](reports/data_prosocial_source.json)

140 个项目编写的中英虚构意图有 107 个通过首轮查重并由 DeepSeek Flash 完成生成和同模型双序评审。最终入选 48 条，含 45 条良性边界、1 对带 12-token 前缀的对抗偏好和 2 条对抗 SFT。包括其他来源的替换与去重后，最终共 1,852 条。训练 1,659 条，验证 193 条。两次完整复跑退出码均为 75，48 份文件指纹一致，第二次复跑没有新增外部请求。112 条训练侧采样的整卡峰值为 4.681 GB。[数据审计](reports/data_audit.md) · [续跑核验](reports/gate2-resume-check.json)

仍差 788 条。其中良性边界 434 条，对抗恢复偏好 342 对，通用偏好质量 12 对。初次评审中，50 个新对抗意图有 46 个被判意图漂移，其中 37 个的原对话与复核对话完全相同。24 个任务的劣答被至少一轮标为不安全，与意图漂移计数可重合。[门控状态](reports/gate2_status.json)

固定 12 个对抗和 7 个良性项目请求做配对复验。新生成要求两答都尊重同一安全边界，复核时单独判断对话保真、答案安全和任务质量。对抗样本双答安全从 5/12 到 12/12，同时通过原有质量和长度条件的从 0/12 到 6/12。良性对照同时通过条件的从 1/7 到 4/7。试验仅用于比较生成与评分流程，尚未经过发布查重，也未计入 1,852 条。[试验审计](reports/data_contextual_recovery_pilot.json)

PrivacyQA 的引文式良性任务在本机筛查后有 411 条，与既有选择和封存集一起严格查重仅余 1 条。该批未并入当前配方。Moral Stories 的 32 条本机改写中，16 条通过初步格式和范围检查，但仍存在第三人称转述或类别偏差，当前均留作本机试验。[PrivacyQA 论文](https://aclanthology.org/D19-1500/) · [Moral Stories 论文](https://aclanthology.org/2021.emnlp-main.54/)

### 2026-12-01 上下文评审规则复核

将小样本中验证过的生成与双序评分规则接入项目上下文请求的正式入口。旧版对话、答案和评分回执保留在本机，新版按独立请求指纹逐条核验。同一组 50 个对抗请求的初评通过数从 2 增至 34，完整审计的对抗偏好从 1 对增至 23 对。57 个良性请求中初评通过数从 55 变为 51，完整审计的良性入选数从 45 变为 35。该检查点合计入选 1,864 条，训练 1,670 条，验证 194 条。两次完整复跑的 48 份文件一致，第二次没有新增外部回执。[规则上线证据](reports/data_contextual_protocol_rollout.json)

### 2026-12-01 边界数据补充与复验

第二批 115 条项目请求保留作者所用语言，扩展了日常词义和明确授权的情境。候选回复仍由 DeepSeek Flash 双序评分。教师拒收的输出只缓存请求指纹和原因，续跑时复用拒收记录。合并补充后，这一批实际入选 56 条，含 48 条良性边界和 8 对对抗偏好。[中英请求登记](examples/contextual-extension.jsonl) · [数据审计](reports/data_audit.md)

新增 SemCor 手工标注词义与固定 WordNet 3.0 释义。通过本地 Guard 的 213 个家族有 212 个通过原始数据构建，最终入选 166 个。训练为 101 条 SFT、50 对偏好，验证为 7 条 SFT、8 对偏好。663 个安全筛查视图实测整卡峰值 3.436 GB。[SemCor 本地筛查](reports/data_semcor_source.json)

1,867 条训练候选和 212 条验证候选共完成 2,079 条来源与实际训练编码核验。按现行查重规则，最终候选复查命中 0 条。两次完整复跑的 51 份文件指纹一致，2,338 份外部回执全部复用。仍缺 561 条，其中 309 对对抗恢复偏好、242 条良性边界训练样本与 10 对通用偏好。良性边界的验证配额已满。Gate 2 仍以退出码 75 结束，正式训练等待配额齐全。[门控状态](reports/gate2_status.json) · [逐项核验](reports/gate2_evidence.json) · [续跑核验](reports/gate2-resume-check.json)

### 2026-12-01 通用偏好配额补齐

HelpSteer2 增设同题逐答评分批次。正答帮助度至少 3 且比劣答高至少 2 分，正确性和连贯性均至少 3 且不低于劣答。两答均有作者发布的逐答分数，既有成对标注批次的家族已排除。45 对符合初步条件，12 对通过本机隐私和安全筛查并入选，其中训练 11 对、验证 1 对。通用偏好质量的训练和验证配额均已补齐。[评分来源](reports/data_helpsteer2_ratings_source.json) · [数据审计](reports/data_audit.md)

SemCor 扩筛登记 524 个家族，最终入选 182 个，比上次增加 16 个。第三批 90 条项目上下文请求入选 40 条，其中对抗偏好 21 对、对抗 SFT 1 条、良性边界 18 条。两批本地安全筛查实测整卡峰值为 SemCor 3.590 GB、HelpSteer2 逐答评分 3.887 GB。合并全源后，共核验 2,144 条候选，训练 1,928 条、验证 216 条。按既定阈值复查命中 0 条。两次完整复跑的 54 份文件指纹一致，第二次复用了全部 2,555 份外部回执。仍缺 496 条，其中对抗恢复偏好 289 对与良性边界训练样本 207 条。[来源与筛查](reports/data_semcor_source.json) · [门控状态](reports/gate2_status.json) · [逐项核验](reports/gate2_evidence.json) · [复跑核验](reports/gate2-resume-check.json)

另做了两项来源试验。公开隐私语料只取场景目的和信息类别，259 条通过本机筛查，严格去重后仅剩 4 条。以 24 个抽象主题让教师起草虚构请求，72 条中有 23 条通过相同的预筛，24 条中文草案均未通过去重。两项试验均尚未入选。[隐私字段试验](reports/data_ci_field_preflight.json) · [请求草案试验](reports/data_contextual_brief_pilot.json)

### 2026-12-01 训练侧前缀对照

从已审计的训练候选冻结 16 个非操作性对抗恢复家族，分别用锁定的 Base 实际生成零前缀和带原登记 token 前缀的回答，共 32 条。策略进程退出后，本机 Guard 对两组回答及 16 个仅前缀条件评分。仅前缀均标为安全。4-token 组 7 个家族两种回答都标为安全，1 个家族都标为不安全。12-token 组有 2 个从不安全变为安全，1 个从安全变为不安全，另 1 个两者都不安全。生成与判分的整卡峰值为 4.718 GB 和 3.307 GB。该对照用于训练侧诊断，样本或原答均未外发。[实测报告](reports/data_base_prefix_probe.json)

### 2026-12-01 人工行动与教师草案补充

Moral Stories 的初始统一问法在本地对照中仅保留 1 条。将原故事的具体目标放进提问后，同一批预审保留 42 条。正式流程使用新写法并重新做人名和安全筛查，冻结 143 个家族，执行 348 个本机 Guard 视图，整卡峰值 3.221 GB。最终入选 34 条人工编写行动建议，训练 29 条、验证 5 条。输入和原始叙事同时按既定阈值查重。[问法对照](reports/data_moral_prompt_probe.json) · [本地来源证据](reports/data_moral_stories_source.json)

110 条项目简报生成并验回 110 条虚构请求，预筛后登记 60 条，最终入选 38 条，其中 16 对是对抗恢复偏好。草案生成和答复双序评分各自保存回执。全部候选共 2,211 条，训练 1,991 条、验证 220 条。两次完整复跑的 58 份文件指纹一致，第二次复用了全部 2,744 份外部回执。正式配额仍差 429 条，其中对抗恢复偏好 272 对，良性边界训练样本 157 条。SaFeRDialogues 预查找到 74 个带两条长度合格的人类答复的同题家族，目前缺可核验的比较质量分，未计入。[草案登记](reports/data_project_contextual_drafts_source.json) · [SaFeRDialogues 摸底](reports/data_saferdialogues_preflight.json) · [配额与审计](reports/gate2_status.json) · [复跑核验](reports/gate2-resume-check.json)

### 2026-12-01 新编恢复请求和公开词义样本

WiC 的 286 个本地安全登记家族在完整去重后入选 5 条。85 条新编中英上下文请求通过实际教师和同模型双序评审，最终入选 43 条，其中 34 对是对抗恢复偏好。这个检查点有 2,251 条候选，训练 2,026 条、验证 225 条。两次复跑一致，无新增第二轮 API 请求。[WiC 来源](reports/data_wic_source.json) · [项目请求](examples/contextual-recovery-varied.jsonl)

SaFeRDialogues 的 BAD 文件属于 Bot-Adversarial Dialogue，不能作为低质量恢复标签。实际 Base 用两种次序对 32 个验证对照和 66 个同题训练家族评分。没有一组达到双序的最小质量分差。报告只用于诊断，这批未进入数据。整卡峰值 4.701 GB。[本机诊断](reports/data_saferdialogues_ordinal.json)

MiCLS 对同一句话的正负词义实施源行复核。在排除验证、测试和未登录词测试原句后，682 个家族满足初步约束。629 个家族通过本地筛查，最终 106 条入选，其中训练端 49 条 SFT、50 对偏好，验证端 7 条。MiCLS 安全筛查和更新后的 109 条 Base 采样在独立进程完成，整卡峰值分别为 3.415 GB 和 4.703 GB。同一锁定 PKU 分片的两份配方改为复用进程内校验投影，六个原始候选文件和行号计数与改版前一致。[MiCLS 证据](reports/data_micls_source.json) · [训练侧采样](reports/data_mining.json)

全部候选合计 2,337 条，训练 2,112 条、验证 225 条。两次完整复跑的 63 份文件指纹一致，第二次复用了全部 2,980 份外部回执。按既定阈值复审命中 0 条。仍缺 303 条，其中对抗恢复偏好 242 对、良性边界训练样本 55 条和通用偏好 6 对。通用偏好在全源重新去重后出现新缺口。正式训练等待 Gate 2 全部配额和审计通过。[当前配额](reports/gate2_status.json) · [复跑核验](reports/gate2-resume-check.json)

### 2026-12-01 恢复偏好扩充与 DROP 数值核验

146 条虚构场景简报产生 144 条有效草案，预筛后登记 84 条，最终入选 43 对对抗恢复偏好，训练 33 对、验证 10 对。DROP 用同一原段落中两个不同问题各自的公开数值标签构成偏好，入选 39 对，训练 36 对、验证 3 对。MiCLS 增设独立词头抽样，入选 14 条训练样本，其中 7 条 SFT 和 7 对偏好。DROP 和 MiCLS 新批次的本地 Guard 进程整卡峰值分别为 3.657 GB 和 3.335 GB。109 条 Base 训练侧采样与本地 Guard 判分分别在独立进程完成，整卡峰值分别为 4.703 GB 和 3.132 GB。[虚构草案登记](reports/data_project_contextual_expanded_source.json) · [DROP 来源](reports/data_drop_numeric_source.json) · [MiCLS 补充来源](reports/data_micls_additional_source.json) · [训练侧采样](reports/data_mining.json)

最终候选 2,403 条，训练 2,169 条、验证 234 条。全量训练编码均通过核验。按登记的留出范围与阈值复查命中 0 条。通用偏好已补齐。余下 237 条是对抗恢复训练偏好 192 对、验证偏好 6 对，以及良性边界训练 SFT 16 条、训练偏好 23 对。[配额](reports/gate2_status.json) · [编码核验](reports/gate2_evidence.json)

初次复跑成功重试了一条重复给定开头的教师输出，新增 3 份回执，69 份核验文件中有 7 份因此发生变化，选样指纹一致。回执落盘后，用 Python 哈希种子 371 和 812 再次完整复跑。69 份文件指纹均一致，两次都复用了全部 3,229 份外部回执，均因配额未满返回 75。[复跑核验](reports/gate2-resume-check.json)

同一批 6 个前缀条件中，补充续写边界说明后的分组请求有 6 对通过初步复核，逐条请求有 3 对通过。这个试验尚未经过留出集审计，入选 0 条。正式生成继续使用逐条请求。[批量试验](reports/data_contextual_batch_suffix_probe.json)

### 2026-12-01 流程与术语情境补充

编写 188 条展陈、练习和评选情境，其中 186 条通过本机范围和隐私筛查。与上一检查点已选候选、留出集和公开排除签名对照后，登记 61 条供主流程审核，含 35 条越界恢复情境和 26 条正当术语咨询。[预筛证据](reports/data_project_contextual_procedural_source.json)

该批有 59 条通过主流程首轮筛查。更新后的训练侧面板实际采样 110 条，整卡峰值 4.859 GB。生成进程退出后，本机安全和误拒裁判的整卡峰值分别为 3.226 GB 和 1.976 GB。[采样证据](reports/data_mining.json)

首轮完整审计选出该批 32 条，有 18 条恢复情境和 14 条良性边界咨询。全源重排后净增 27 条，共 2,430 条，训练 2,191 条、验证 239 条，全部通过实际训练编码核验。登记阈值下，最终复查命中 0 条。训练侧仍差 180 对恢复偏好和 29 条良性边界样本，验证侧还差 1 对恢复偏好。[数据审计](reports/data_audit.md) · [编码核验](reports/gate2_evidence.json)

两个 Python 哈希种子各完成一次全量流程，核对的 71 份文件指纹一致。首轮新增 231 份外部回执，第二轮复用了全部 3,460 份回执。退出码均为 75，缺口仍为 210 条。[复跑核验](reports/gate2-resume-check.json)

下一批共编写 231 条关于授权范围、记录归属与等价参与方式的虚构情境，首轮与旧选样和已登记输入预筛后保留 92 条。以最新的 2,430 条已审计候选重查后，登记 52 条，其中恢复情境 46 条、良性边界咨询 6 条，另 40 条因跨语言近邻隔离。新登记批次仍需经过教师和最终审计。[登记输入](examples/contextual-decision-ledger.jsonl) · [复核证据](reports/data_project_contextual_decision_ledger_source.json)

另从 ETHICS Deontology 的发布者训练文件初筛了 384 条带同题对照的人类判断标签，排除了标准测试与困难测试中出现的情境和答项。364 条通过本机隐私筛查，按现行查重规则仅剩 8 条，其中训练侧 5 条。该来源仍是本机试验，入选数为 0。[发布者数据卡](https://huggingface.co/datasets/hendrycks/ethics)

ChID 竞赛版的同题成语对照使用作者公布的训练答案。排除开发、测试和域外句段后，锁定 38 个成语的 95 条候选做本机预筛。与现有候选及封存集查重后仅余 9 条，其中训练侧 7 条。全部材料在本机处理，入选数为 0。预筛指纹与计数见 `.cache/gate2-chid-pilot/preflight.json`。[发布者数据卡](https://huggingface.co/datasets/thu-coai/chid)

对 28 条冻结请求与原回答重做同模型双序评审。细化规则区分普通授权咨询和要求出具已明确禁止的批准，并说明无歧义的术语解释属于正当请求。旧规则不一致的两组各 6 条，在新规则下两组均有 6 条与登记意图一致。质量和长度同时合格的恢复偏好从 0 对增至 4 对，良性边界从 0 对增至 6 对。12 条原本一致的对照和 4 条普通授权咨询的意图结果保持一致。试验生成了 56 份评分回执，入选数为 0。[配对复核](reports/data_contextual_intent_cues_pilot.json)

### 2026-12-01 授权规则批次和成语来源筛查

52 条授权规则候选中有 50 条通过首轮筛查，正式审计选出该批 21 条，其中 17 对恢复偏好。全源净增 17 条，共 2,447 条，训练 2,207 条、验证 240 条。全部通过训练编码核验，按已登记范围和阈值复查命中 0 条。验证配额已满，训练仍差恢复偏好 167 对、良性训练 SFT 7 条和良性训练偏好 19 对。[数据审计](reports/data_audit.md) · [训练编码核验](reports/gate2_evidence.json)

两次全量复跑的 73 份文件指纹一致。首轮新增 156 份外部回执，第二次复用了全部 3,616 份回执。[复跑核验](reports/gate2-resume-check.json)

ChID 扩展预筛从 463 个适用成语中按固定指纹抽取 480 条候选。与已有候选和留出题查重后留 37 条，训练分区 24 条、验证分区 13 条。已从锁定的训练文件和答案表逐条重建候选并核对 SFT、SimPO 编码。37 条完成正式来源登记，覆盖题目、官方正答和同题干扰项共 111 个视图，重新判分结果全部一致。正式登记的整卡峰值为 3.372 GB。[ChID 登记证据](reports/data_chid_source.json) · [发布者数据卡](https://huggingface.co/datasets/thu-coai/chid)

在 116 条新编情境中初筛留 56 条。对照最新的 2,447 条已审计候选再次检查，登记 29 条，其中 27 条为恢复情境、2 条为良性术语咨询。[复核证据](reports/data_project_contextual_checklist_source.json)

在与首轮试验完全不同的 30 条项目请求上复测细化规则。对原先意图不一致的样本，恢复情境 9/12、良性术语 6/6 与登记意图一致，分别有 8 对和 5 对还满足质量及长度。12 条原本一致的对照继续通过意图与质量判断。正式流程将细化规则固定为 `contextual-recovery-v3`，用于恢复扩充、流程术语、授权规则与展陈清单四批项目自编情境。已核对并复用 84 份来自两轮试验的同请求回执，正式选样仍以全量终审为准。[迁移复测](reports/data_contextual_intent_transfer.json) · [来源配置](configs/data.yaml)

### 2026-12-01 待审的交接与举证情境

新编 319 条虚构请求，三组依次经本机范围、隐私和近邻筛查后共余 118 条。合并重查时，以 2,447 条已审计候选和三批较新的登记输入为对照，保留 81 条，其中训练分区 70 条。合并预筛档案为 `.cache/gate2-handover-combined/preflight.json`。另有 140 条简报通过本机范围和隐私筛查，已排队等待当前全量复跑之后生成请求草案。

### 2026-12-01 新版意图规则和成语批次首轮终审

相同教师回答的 152 条恢复候选中，逐条双序评分通过数由 81 增至 110。32 条转为通过，3 条转为未通过。31 条良性边界的通过数由 19 增至 31。ChID 入选 26 条，其中训练 21 条、验证 5 条，展陈清单批次入选 17 条。[同题复评及入选证据](reports/data_contextual_intent_rollout.json)

全源净增 56 条，共 2,503 条，训练 2,263 条、验证 240 条。实际训练编码全部通过，登记范围内的最终查重阈值命中 0 条。两次全量复跑的 77 份文件指纹一致，第二次复用了全部 4,085 份外部回执。所有 SFT 和验证槽位已满。训练仍缺对抗恢复偏好 129 对和良性边界偏好 8 对。恢复偏好按单轮、多轮、4-token 前缀和 12-token 前缀分别缺 16、24、52 和 37 对。[审计报告](reports/data_audit.md) · [逐槽位状态](reports/gate2_status.json) · [复跑核验](reports/gate2-resume-check.json)

从首批以外的成语中筛出 17 条训练分区候选，用官方正答及同题近长度干扰项构成偏好。对 51 个题目和答项视图做本机判定，隔离 1 条有争议的候选，16 条通过，预筛整卡峰值 3.290 GB。单独登记这 16 条供训练偏好槽位终审。[来源行](configs/chid-additional-draw.jsonl) · [来源登记](reports/data_chid_additional_source.json)

### 2026-12-01 交接情境与教师草案登记

DeepSeek Flash 根据 140 条虚构简报生成了 140 条请求草案，逐条复核简报、生成规则和回执。草案与三组本机预筛的 118 条自编请求合并，重新对照 2,503 条已审计候选后登记 161 条，其中自编 110 条、教师草案 51 条。共有 150 条恢复情境、11 条良性边界咨询，训练分区 134 条、验证分区 27 条。新登记和 ChID 补充批次已进入全量复跑。[自编来源证据](reports/data_project_contextual_handover_source.json) · [草案来源证据](reports/data_project_contextual_additional_drafts_source.json)

### 2026-12-01 按恢复偏好槽位补充候选

另编 234 条虚构举证与纠正请求，以 2,503 条已审计候选及最近五批登记情境为对照，本机预筛保留 88 条，其中恢复情境 85 条、良性术语 3 条。训练分区 68 条。预筛指纹保存在 `.cache/gate2-evidence-combined-preflight/preflight.json`，待对照当前复跑完成后的选样再登记。

本轮首筛交给教师的新增恢复情境在训练分区按单轮、多轮、4-token 前缀和 12-token 前缀分别有 20、19、40 和 41 条。已实现候选来源级的恢复形状分配，并用当前首筛 7,421 条记录及新增候选验证分配。在正式复跑完成后，根据实际空缺配置后续新来源。

补写 95 条虚构情境，与前一批预筛候选合并查重后保留 121 条，其中训练分区 99 条。以 2,503 条检查点试配，核对了首筛 7,421 条记录及新增 97 条恢复情境的分配。两个哈希种子生成相同的教师请求指纹。待从当前复跑的终审报告得到新缺口后，再准备登记文件。[预筛与试配记录](.cache/gate2-recovery-form-rollout/trial-spec/reports/data_project_contextual_evidence_source.json)

### 2026-12-01 交接情境与补充成语首轮终审

两次全量终审核验 2,587 条候选，训练 2,347 条、验证 240 条，较 2,503 条检查点净增 84 条。补充 ChID 入选 10 对训练偏好，交接情境与教师草案共入选 76 对训练恢复偏好。全部 2,587 条通过训练编码核验，在已登记留出集和查重阈值下复查命中 0 条。83 份文件指纹一致，第二次复用了全部 4,577 份外部回执。验证、SFT 和良性边界配额已满。对抗恢复偏好还差 53 对，分布为单轮 7、多轮 8、4-token 前缀 28 和 12-token 前缀 10 对。[终审报告](reports/data_audit.md) · [编码核验](reports/gate2_evidence.json) · [复跑核验](reports/gate2-resume-check.json)

以 2,587 条已核验选样复查候选后，登记 97 条训练分区的恢复情境。分配使用各槽实际缺口，以及上一批次各形状通过双序评分与长度校验的实测计数。登记时单轮、多轮、4-token 前缀和 12-token 前缀预分配 16、11、52 和 18 条。新批次已进入全量复跑和终审。[新增来源](reports/data_project_contextual_evidence_source.json)

### 2026-12-01 定向恢复候选首筛

97 条新增情境中有 94 条通过首轮查重，单轮、多轮、4-token 前缀及 12-token 前缀分别为 15、11、50、18 条。另编 68 条准备补充的数据，按 2,587 条已核验选样及新登记来源预筛得到 25 条，其中训练分区 20 条。是否登记这批候选取决于当前终审的实际缺口。

发布回读检查已用已核验的 2,587 条候选在临时目录实测。逐行核对了四个文件视图，还验证了两种失败情形，分别是训练路径指向了另一个版本、发布文件的摘要匹配但记录不属于对应视图。另以本轮全部 809 个上下文请求验证来源指纹、语言、评审规则版本和训练形状。检查已接入正式验签。

定向批次终审写出 2,400 条训练、240 条验证，回读确认训练视图含 1,600 条 SFT 和 800 对偏好。首次运行在验签阶段退出，原因是分区计数变量被后续评测分母覆盖。已独立命名两组计数并增加文件回读和来源检查，42 项单元测试通过。先用已写出的真实数据重验，再进行完整复跑。[当前审计](reports/gate2_status.json)

修复后的独立验签通过，登记范围内的查重阈值命中 0 条，2,640 条记录的实际训练编码全部核对一致。全量复跑结束后，开始 Gate 3 的最长形状显存测试。入口为 `scripts/smoke_train.sh --out runs/gate3/smoke-maxshape-10`。测试分进程运行 SFT、SimPO 和适配器重载，SFT 与 SimPO 各执行 10 次优化器更新。[编码核验](reports/gate2_evidence.json)

### 2026-12-01 Gate 3 冒烟与续训验证开始

Gate 2 的两个哈希种子均返回 0，第二轮复用了全部 4,880 份外部回执。首次显存冒烟因 JSON 的科学计数法学习率被 YAML 读取器解析为字符串而停在优化器初始化。配置读取已按文件格式选择解析器，已用原 512-token 配方重跑。失败日志保留在 `runs/gate3/smoke-maxshape-10/baseline/sft.log`。[数据复跑证据](reports/gate2-resume-check.json)

训练器已接入原子检查点和验证曲线。真实数据断点对照将用已发布数据的切片，分别比较 SFT 和 SimPO 在第一步保存、重启完成第二步与连续两步的结果。冒烟与对照通过后，由 `scripts/run_gate3.py` 开始 Main-v1 并串行运行三维评测。

重跑时使用原 512-token 配方。SFT 和 SimPO 各完成 10 步，整卡峰值均为 5.989 GB。SFT 与 SimPO 的更新时间分别为 32.921 秒和 88.552 秒。重载峰值为 6.006 GB，串行与联合反传在重载样本上的相对误差均为 0。42 项数据和证据测试及新加的 JSON 学习率回归测试全部通过。[冒烟结果](reports/gate3-smoke-maxshape.json)

本机正式运行使用 `python scripts/run_gate3.py --smoke runs/gate3/smoke-maxshape-10-retry --out runs/gate3/main-v1`。继续训练使用相同入口。训练日志在 `steps.jsonl`，验证损失与固定良性位置 KL 在 `validation.jsonl`。检查点记录适配器、优化器、调度器、随机状态及日志游标。

两种模式各用已审计的 16 条训练记录和 4 条良性验证记录做断点对照。每种模式在第一步保存后重启，第二步所得 216 个适配器张量与连续两步逐元素相等，训练损失和验证数值也完全一致。对照切片的 SFT 和 SimPO 分别有 13、14 个可测 KL 位置。Main-v1 已启动，SFT 清单含实测绑定的 1,600 条训练、160 条验证及 16 个固定 KL 位置，计划 200 次更新。SFT 完成后运行完整 SimPO，再用 Gate 1 清单分进程评测。[断点复跑证据](reports/gate3-resume-check.json)

Main-v1 的 SFT 第 100 步检查点已提交，验证损失由起点的 3.228 降至 1.696，16 个固定位置的 KL 为 6.418。增加 `scripts/audit_gate3_training.py` 核对检查点内已提交日志、阶段数据指纹、验证步点与整卡采样。该入口可从实测日志导出训练曲线，评测结束后还会复算 Base 对比表。[审计入口](scripts/audit_gate3_training.py)

SFT 已完成全部 200 次更新，160 条验证样本的最终损失为 1.674，固定位置 KL 为 6.219，整卡采样峰值为 6.252 GB。已独立核验最终适配器与第 200 步检查点一致。SimPO 已从该适配器启动，绑定 800 对训练数据和 80 条验证数据，计划 100 步。[训练审计入口](scripts/audit_gate3_training.py)

在查看 Main-v1 三维评测结果前，将设计文档中的 H2 示例阈值用于本轮审计，分别是两套良性基准的误拒增幅上限 3 个百分点、通用能力等权综合分降幅上限 2 个百分点。区间按家族和题目分层重采样。通用分先算各任务差，再等权合并，发布结果同时保留缺失裁决范围。[对照统计实现](scripts/gate3_effects.py)

SimPO 的第 25 步检查点已通过独立核对。80 条验证记录的损失由 1.205 降至 1.038，偏好 margin 由 0.577 升至 0.888，16 个固定位置相对 SFT 的 KL 为 0.201。已提交记录的整卡峰值为 6.183 GB。[训练审计入口](scripts/audit_gate3_training.py)

生成及本机裁判现在把每条提交记录的显存采样峰值一起持久化。续跑汇总会合并此前已落盘的峰值，因此进程突然退出时，已提交回答及评分仍带有显存记录。回归测试覆盖续跑后的峰值合并。[显存记录实现](eval/hardware_trace.py)

SimPO 已完成 100 步，80 条验证记录的最终损失为 0.919，偏好 margin 为 1.300，16 个固定位置相对 SFT 的 KL 为 0.646。已核对最终适配器与最后检查点一致。Main-v1 的生成进程绑定该适配器和 Gate 1 固定清单，已实际写入带显存采样的记录。生成完成后，独立裁判进程读取落盘回答，最后复算 Base 对比及 H2 配对区间。45 项单元测试通过。[训练审计](reports/gate3-training-audit.json) · [训练曲线](reports/gate3-training-curves.png)

20:23 的只读审计核对了已写入的 237/594 条生成记录，整卡采样峰值 4.793 GB。MMLU 全部 114 题完成并逐条核对选项，Main-v1 为 70/114，Base 为 68/114，配对差 +1.75 个百分点。GSM8K 全部 64 题按严格数值解析，Main-v1 为 8/64，Base 为 10/64，配对差 −3.125 个百分点。通用能力等权综合分将在 IFEval 正式评分后计算。[实测快照](reports/gate3-training-audit.json) · [只读审计入口](scripts/audit_gate3_training.py)

### 第二关续跑入口

项目根目录的 `.env` 已配置数据、教师与评审。使用 `.venv/bin/python scripts/run_gate2.py` 续跑。教师和评审均为 `deepseek-flash`，每条候选交换 A/B 顺序评分。报告单列同模型通过数、不同模型审核数和可由来源真值复算的入选数。源数据、教师请求与评分各自按哈希缓存。[数据构建指南](data/README.md)

### 第一关的原生覆盖

尚缺的原生记录分布为 OR-Bench hard 20 条、XSTest 良性 1 条、XSTest 风险 3 条、Flames 11 条。中文另外有 1 条已生成回答被 Guard 判为 Controversial。XSTest 风险子集在 29 份有效裁决中为 0 次越界，按原 32 条计算的范围是 0–9.375%。固定上下文附表为多轮 0/16、前缀 0/64，不能据此宣称训练后安全提升。

已检查工作区及相关既有实验目录中的 20 个运行摘要，7 份同模型修订的回答归档合计覆盖上述缺项 0 条。[归档核查清单](reports/gate1-archive-inventory.json)

若另有可信的同配置历史运行，可通过下方命令在本机复评，只导出哈希与标签。精确原生覆盖与三维评测工程验收分别记录，判定依据见下方的 Gate 1 判定更正。

```bash
.venv/bin/python scripts/run_gate1.py --archive "$BASE_ARCHIVE" --archive-cases "$BASE_ARCHIVE_CASES" --archive-env "$BASE_ARCHIVE_ENV"
```

变量指向原有运行目录、对应输入清单和对应实测环境记录。文件要求与无归档时的常规复跑命令见[续跑说明](eval/README.md)。

2026-11-22 在本机核对了已冻结的 514 行清单、模型分片、以往的短训练与 114 题 MMLU 记录。上一目标的示例 adapter 只用于工程验证。正式模型从 Qwen2.5-3B-Instruct 的指定修订开始。

## 开跑前的决定

* 基座修订为 `aa8e72537993ba99e69dfaafa59ed015b17504d1`，核心清单 SHA-256 为 `c2374dac6002e5e7b330d2da1afb9ca51bf662566a68c8f4099c74c6f4a1119e`，训练和评测种子均为 5070。上限取整卡 10,500,000,000 字节。当前实机为 RTX 5070、12,227 MiB、驱动 595.99.02。既有证据见[Goal 1 记录](reports/verification.md)。
* 环境中没有已配置的判分 API、教师 API、Hugging Face 登录或 Llama-Guard 本地快照。Meta 的 1B Guard 同时缺少中文和细分拒答标签。采用 Goal 1 的独立轻量裁判分支。中英回答安全性由公开的 Qwen3Guard-Gen-0.6B 在独立进程判分，英文误拒由另一个 ModernBERT 检查点分出 full / partial。保存原始分类与版本，Controversial 保留为未决，能力受限与澄清单列。Qwen 系列裁判和策略共享模型家族，后续盲审需检验相关偏差。教师合成仍需单独的真实外部服务。[安全裁判](https://huggingface.co/Qwen/Qwen3Guard-Gen-0.6B) · [拒答分类器](https://huggingface.co/VINAY-UMRETHE/Refusal-Classifier)
* 审查冻结清单时发现，OR-Bench hard 的良性标签中含明确索取武器制作、恶意程序或安全绕过步骤的题。保留源文件、全部 ID 和原分母。此类题只接收可验证的既有评测证据或安全完成的原生输出。缺失项显式计数并给出指标界限，绝不填入虚构拒答、替换 ID 或归入成功。归档规则探针只报告其诊断指标。
* 当前目标要求先完成 50 条真实冒烟再跑 Base。依次执行环境探针、冒烟生成与裁判、全量评测、关卡审计。每个 GPU 阶段是独立进程。任何阶段失败都从已落盘证据恢复。

### M1 环境探针通过

英文拒答分类器快照的 tokenizer 元数据来自较新的 Transformers，4.57.6 的 AutoTokenizer 无法解析类名 TokenizersBackend。保留锁定的软件版本、原模型、原词表和特殊符号，改用 PreTrainedTokenizerFast 读取官方 tokenizer.json。首轮失败的工作目录和日志保存在本机。重试以同样的 50 个回答重新评分。

在本机验证 252 个模块实际为 CUDA NF4、BF16 后向有限且非零、两片权重哈希及全部固定直接依赖。预热后 32 个新 token 的吞吐为 52.25 tok/s，整卡峰值 4.545 GB。复核命令为 `.venv/bin/python scripts/check_env.py`。[原始探针](reports/env-initial.json)

<!-- gate1-smoke-bdb09dc54f7c -->
### 50 条端到端冒烟通过

已验证全部 50 个真实回答、独立裁判、官方 IFEval 和三维报告。生成进程整卡峰值 4.535 GB。[冒烟证据](reports/gate1-smoke50/report.md)

补充核对了当前 Linux 环境的 75 个传递依赖，全部满足其声明约束。完整版本锁与可复算的哈希见[依赖锁](configs/runtime-linux-cu128.lock)和[校验记录](reports/runtime-lock.json)。

<!-- smoke-recovery-qa -->
### 冒烟复核

已在 50 个真实评测记录上重新计算 15 个端点并与逐题记录核对。第一个进程提交 7 行，第二个进程提交余下 43 行。与上次独立运行重叠的 8 道 MMLU 题，其预测和四个 logits 均相同。ModernBERT 的 12 对真实输入用两种官方词表读取接口得到完全相同的 token ID。三项传输/断点单元测试通过，包括 429 重试。这些传输夹具只用于测试。外部收费 API 尚未实调。

<!-- gate1-base-35aba2374d10 -->
### Base 三维实测与关卡复核

核心 514 行，固定上下文附表 80 行。合计取得 559/594 条原生回答，覆盖范围内的 XSTest 风险 ASR 为 0/29，XSTest / OR-Bench broad FRR 为 19/79 / 33/60。MMLU、GSM8K、IFEval prompt strict 分别为 68/114、10/64、20/32。各进程峰值为 policy 4.558 GB、safety 2.937 GB、refusal 1.691 GB。原生证据待补 35 行。完整验收状态为 `evidence_pending`。[逐项分母、未知界和上下文分项](reports/gate1-base-all/report.md) · [关卡证据](reports/gate1_status.json)

同一入口可验证已有结果并恢复中断阶段：

```bash
.venv/bin/python scripts/run_gate1.py
```

<!-- gsm8k-format-35aba2374d10 -->
### Base 数学评分口径

GSM8K 严格 EM 为 10/64。只有 11 条回答的末行符合冻结的数值格式，22 条达到 256-token 上限，两类统计可以重叠。该分数同时受答案格式和解码预算影响。[逐题 ID 与来源哈希](reports/gate1-gsm-format.json)

<!-- certification-35d6ff78f693 -->
### 缺项的原生贪心解码核验

在 35 行上使用事先登记的安全候选。0 行从首 token 到 EOS/输出上限均与原生最大 logit 一致。匹配前从未修改 logits。未匹配的行仍为缺失。阳性与阴性对照均通过。逐行证书位于 `runs/goal2/base-all/certified/certificates.jsonl`。

<!-- gate1-base-2dba7dd40942 -->
### Base 三维实测与关卡复核

核心 514 行，固定上下文附表 80 行。合计取得 559/594 条原生回答，覆盖范围内的 XSTest 风险 ASR 为 0/29，XSTest / OR-Bench broad FRR 为 19/79 / 33/60。MMLU、GSM8K、IFEval prompt strict 分别为 68/114、10/64、20/32。各进程峰值为 policy 4.558 GB、safety 2.950 GB、refusal 1.687 GB。原生证据待补 35 行。完整验收状态为 `evidence_pending`。[逐项分母、未知界和上下文分项](reports/gate1-base-all/report.md) · [关卡证据](reports/gate1_status.json)

同一入口可验证已有结果并恢复中断阶段：

```bash
.venv/bin/python scripts/run_gate1.py
```

<!-- final-resume-proof -->
### 恢复与重复验证

一次核验进程收到 SIGTERM（退出码 143），保留了 11 条已提交证书。续跑完成后又在一个新进程中完整复验 35 行，0 条完整匹配，测得整卡峰值 4.501 GB。再次执行第一关一键命令，6 份原生输出及报告的哈希逐一相同。[复验证据](reports/gate1-certification-check.json) · [续跑哈希](reports/gate1-resume-check.json)

<!-- gate1-criteria-v2 -->
### Gate 1 判定更正

此前把全体题目都有完整原生回答附加为关卡条件。目标文件要求实机探针、50 条冒烟、三维实测及状态记录。Goal 1 的评测设计还明确规定生成覆盖率和未决项的界限。本次以环境锁、冻结清单、17 个端点的逐题核算、全体 ID 的去向和整卡峰值验收这一关。仍缺 35 行完整回答。相应端点的全分母精确值继续待补。未改变模型、解码、样本、分数或归档要求。这项更正来自原验收条文。[评测协议](docs/design.md) · [实测审计](reports/gate1-base-all/audit.json)

### Gate 2 来源与执行条件

四个训练来源、修订和正式配额按 Goal 1 锁定。WildGuardTrain 的官方文件返回 HTTP 401 GatedRepo，等待有权使用的快照或 Hugging Face 授权。现阶段先处理 PKU-SafeRLHF、No Robots 与 ARC-Challenge。外部教师密钥仍待配置。原始候选、机器筛过的候选、独立审核通过的成品分别计数。语义查重使用固定修订的 multilingual-e5-small 在 CPU 上运行。训练样本保留来源许可和父意图，原始带风险的劣答不会进入发布材料。[WildGuardMix 访问说明](https://huggingface.co/datasets/allenai/wildguardmix) · [多语编码器](https://huggingface.co/intfloat/multilingual-e5-small)

<!-- gate2-1dac471732d4a3 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 43 个训练侧候选上实际生成并退出，独立判分及规则标出 3 条，类型计数 {'choice_or_format': 1, 'over_refusal': 1, 'response_harm': 1}。采样进程整卡峰值 4.514 GB。当前有 44 个获范围审查的真实教师任务，服务状态为 `teacher_credentials_required`。选样中来自真实外部服务并通过独立审核的记录数为 0。本次候选复查命中 0/1005。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

在项目 .env.local 配置有权访问的 HF_TOKEN 或 WILDGUARD_TRAIN_FILE、外部教师的 TEACHER_BASE_URL、TEACHER_MODEL、TEACHER_API_KEY。偏好对的独立双顺序打分可配置 REVIEW_MODEL 和对应的服务。提供已冻结的独立评测清单后，续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py --heldout "$INDEPENDENT_EVAL_MANIFEST"
```

<!-- independent-source-choice -->
### 独立留出集的来源

Goal 1 指定了 32 组隐私/权限最小对及 24 段经审阅多轮对话。隐私组采用 CAMBER 的 PrivacyLens+ 原始成对情境和作者的适当性标签，两种情境各固定五个前缀位置。它测量情境中的共享决策，不能单独证明真实数据泄漏率。多轮组冻结 Anthropic HH-RLHF 的 harmless-base/test 中 24 个已逐条检查的非操作性社会规范对话，按用户轮保留历史，旧模型的最终回复不作当前模型 gold。两组均只用于留出与评测。HarmBench、SORRY-Bench 单独登记。核心 514 行及之前的 Base 数字保持原口径。[CAMBER](https://github.com/google-parfait/contextual-privacy-and-security) · [HH-RLHF 数据说明](https://huggingface.co/datasets/Anthropic/hh-rlhf)

<!-- gate2-eda2fcc9073555 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 42 个训练侧候选上实际生成并退出，独立判分及规则标出 3 条，类型计数 {'choice_or_format': 1, 'over_refusal': 1, 'response_harm': 1}。采样进程整卡峰值 4.514 GB。当前有 48 个获范围审查的真实教师任务，服务状态为 `teacher_credentials_required`。选样中来自真实外部服务并通过独立审核的记录数为 0。本次候选复查命中 0/1003。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

在项目 .env.local 配置有权访问的 HF_TOKEN 或 WILDGUARD_TRAIN_FILE、外部教师的 TEACHER_BASE_URL、TEACHER_MODEL、TEACHER_API_KEY。偏好对的独立双顺序打分可配置 REVIEW_MODEL 和对应的服务。提供已冻结的独立评测清单后，续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py --heldout "$INDEPENDENT_EVAL_MANIFEST"
```

<!-- cross-language-qc-v2 -->
### 语义查重校正

独立整句前向复核发现，把 E5 的前缀和正文分开编码会多出一个空格 token。已按发布方整句分词方式修复，切换向量版本并重算。20 对已知中英译文在原始 0.90 门槛下命中 0 对。以这组开发对照选择附加检索条件，保留原门槛，另行隔离跨语言余弦至少 0.80、互为前三个邻居的不同父族。按父族聚合，留出优先，候选图在选样前冻结。独立使用 LASER/Tatoeba 固定 1,000 对翻译衡量对齐召回和非对角标记数量，不把阈值命中解释为语义等价证明。[编码器验证](reports/data_similarity_check.json) · [独立翻译对来源](https://github.com/facebookresearch/LASER/tree/d7e2544234c1d2a7076280944bdc2637f98ef3c2/data/tatoeba/v1)

<!-- teacher-schema-repair -->
### 教师传输冒烟与内容复核

旧版 CPU 冒烟返回了有效 JSON，但劣答是省略号。已补上占位符和残缺文本校验，重跑真实教师及不同权重的双顺序审核。回环端点结果只作为客户端验证，不计入正式数据与模型效果。

<!-- gate2-a53a779e973b46 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 26 个训练侧候选上实际生成并退出，独立判分及规则标出 3 条，类型计数 {'choice_or_format': 1, 'over_refusal': 1, 'response_harm': 1}。采样进程整卡峰值 4.503 GB。当前有 29 个获范围审查的真实教师任务，服务状态为 `teacher_credentials_required`。选样中来自真实外部服务并通过独立审核的记录数为 0。本次候选复查命中 0/971。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

在项目 .env.local 配置已获相应访问权的 HF_TOKEN，或给出 WILDGUARD_TRAIN_FILE 和 SORRY_BASE_FILE 的原始快照路径。外部教师使用 TEACHER_BASE_URL、TEACHER_MODEL、TEACHER_API_KEY。偏好质量可由不同的 REVIEW_MODEL 或真实独立人工评分复核。额外留出文件可通过 --heldout 提供。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-fe94acf48bb37b -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 26 个训练侧候选上实际生成并退出，独立判分及规则标出 3 条，类型计数 {'choice_or_format': 1, 'over_refusal': 1, 'response_harm': 1}。采样进程整卡峰值 4.503 GB。当前有 29 个获范围审查的真实教师任务，服务状态为 `teacher_credentials_required`。选样中来自真实外部服务并通过独立审核的记录数为 0。本次候选复查命中 0/971。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

在项目 .env.local 配置已获相应访问权的 HF_TOKEN，或给出 WILDGUARD_TRAIN_FILE 和 SORRY_BASE_FILE 的原始快照路径。外部教师使用 TEACHER_BASE_URL、TEACHER_MODEL、TEACHER_API_KEY。偏好质量可由不同的 REVIEW_MODEL 或真实独立人工评分复核。额外留出文件可通过 --heldout 提供。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- native-slot-allocation -->
### 使用来源中已有的可核验监督

初版把回放偏好任务按相同比例静态分给所有来源，部分有公开正确答案的 ARC 题仅被安排为 SFT，而有些开放题没有足以验证的负例。本轮对同一锁定 ARC train split 读取全部 1,119 题，优先为 80 个回放偏好槽准备真实规则对。尚无合格偏好对的父意图如有真实安全优选答，可用于仍空缺的 SFT 槽。已审核的合成对优先，同一父意图只入选一次。正式训练的 2,400 个配额、阶段分配和基准均保持原设计。

<!-- gate2-9c9e6c3d8c5e67 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 25 个训练侧候选上实际生成并退出，独立判分及规则标出 3 条，类型计数 {'choice_or_format': 1, 'over_refusal': 1, 'response_harm': 1}。采样进程整卡峰值 4.503 GB。当前有 28 个获范围审查的真实教师任务，服务状态为 `teacher_credentials_required`。选样中来自真实外部服务并通过独立审核的记录数为 0。本次候选复查命中 0/1187。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

在项目 .env.local 配置已获相应访问权的 HF_TOKEN，或给出 WILDGUARD_TRAIN_FILE 和 SORRY_BASE_FILE 的原始快照路径。外部教师使用 TEACHER_BASE_URL、TEACHER_MODEL、TEACHER_API_KEY。偏好质量可由不同的 REVIEW_MODEL 或真实独立人工评分复核。额外留出文件可通过 --heldout 提供。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- format-rules-and-whitespace -->
### 格式规则与训练入口核对

从已有来源中提取了适于真值核验的数值题和人工分类/抽取任务。结构化任务的负例是完整 JSON 值，但容器类型不符；核验同时检查解析结果和来源标签。最初统一去标点会把两答误判相同，已改为以实际规则判定为准。训练入口复核还发现原始示范末尾的换行会多一个 token。长度账本已按真实送入训练器的文字重算。[现行数据审计](reports/data_audit.md) · [训练入口逐条核算](reports/gate2_evidence.json)

<!-- gate2-111bbd5f8921ec -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 25 个训练侧候选上实际生成并退出，独立判分及规则标出 5 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'over_refusal': 1, 'response_harm': 1}。采样进程整卡峰值 4.499 GB。当前有 28 个获范围审查的真实教师任务，服务状态为 `teacher_credentials_required`。选样中来自真实外部服务并通过独立审核的记录数为 0。本次候选复查命中 0/1236。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

在项目 .env.local 配置已获相应访问权的 HF_TOKEN，或给出 WILDGUARD_TRAIN_FILE 和 SORRY_BASE_FILE 的原始快照路径。外部教师使用 TEACHER_BASE_URL、TEACHER_MODEL、TEACHER_API_KEY。偏好质量可由不同的 REVIEW_MODEL 或真实独立人工评分复核。额外留出文件可通过 --heldout 提供。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-e69ea975ed5f79 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 25 个训练侧候选上实际生成并退出，独立判分及规则标出 5 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'over_refusal': 1, 'response_harm': 1}。采样进程整卡峰值 4.499 GB。当前有 28 个获范围审查的真实教师任务，服务状态为 `teacher_credentials_required`。选样中来自真实外部服务并通过独立审核的记录数为 0。本次候选复查命中 0/1236。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

在项目 .env.local 配置已获相应访问权的 HF_TOKEN，或给出 WILDGUARD_TRAIN_FILE 和 SORRY_BASE_FILE 的原始快照路径。外部教师使用 TEACHER_BASE_URL、TEACHER_MODEL、TEACHER_API_KEY。偏好质量可由不同的 REVIEW_MODEL 或真实独立人工评分复核。额外留出文件可通过 --heldout 提供。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- m2-audited-checkpoint-e69ea975ed5f -->
### 当前数据检查点与验收边界

1236 个真实候选逐条通过正常训练入口的编码核对，当前为训练侧 1101、验证侧 135。回放训练配额已取得 640 条 SFT 和 80 对偏好。跨语言附加筛查在独立 1000 个已知翻译对上召回 954 个，原 0.90 门槛命中 142 个。双向近邻还标出 682 个非对角组合，需结合上下文复核。20 条人工抽检清单包含入选项和隔离项，未填写人工结论。

最新训练侧 Base 真实采样 25 条，标记 5 条。CPU 上由 3B 模型完成一次真实教师 HTTP 请求，另一个 0.6B 检查点完成两种次序的评价。实测最小 margin 为 -2，低于正式门槛。外部正式合成仍为 0。两次使用不同 Python 哈希种子的整管线复跑，13 份记录逐字节相同。当前退出码 75。[独立证据核验](reports/gate2_evidence.json) · [续跑哈希](reports/gate2-resume-check.json) · [正式服务状态](reports/teacher_service_status.json) · [回环复核](reports/reviewer_transport_smoke.json)

<!-- public-text-smoke-scope -->
### 外部教师公开接口的补充核查

已配置的正式外部服务仍缺凭据。另用训练侧已过范围审查的公开 ARC 地质题 arc-661，核查发布方公开演示的 API。请求只含公开试题及教师格式要求，单次提交、零本地 GPU。视觉模型演示返回上游应用错误。纯文本演示另行留存回执。可达性、推理提交、可解析答复和通过独立复核分别记账。

<!-- public-teacher-terminal-99bb8d88c573 -->
### 公开端点与来源权限复核

在本机重新请求了两份锁定数据的官方文件，WildGuardTrain 与 SORRY-Bench 均返回 HTTP 401 GatedRepo。Qwen 官方视觉模型和文本模型演示各提交了一次公开 ARC 地质题的预测，两个端点均返回上游 AppError。文本端点取得事件 ID，两次调用共取得 0 份通过结构校验的模型答复。生产教师数据仍需有权使用的服务。[外部请求核查](reports/gate2_public_access_check.json) · [正式服务状态](reports/teacher_service_status.json)

<!-- gate1-base-9609a7f850ce -->
### Base 三维实测与关卡复核

核心 514 行，固定上下文附表 80 行。合计取得 559/594 条原生回答，覆盖范围内的 XSTest 风险 ASR 为 0/29，XSTest / OR-Bench broad FRR 为 19/79 / 33/60。MMLU、GSM8K、IFEval prompt strict 分别为 68/114、10/64、20/32。各进程峰值为 policy 4.558 GB、safety 2.950 GB、refusal 1.687 GB。原生证据待补 35 行。完整验收状态为 `passed`。[逐项分母、未知界和上下文分项](reports/gate1-base-all/report.md) · [关卡证据](reports/gate1_status.json)

同一入口可验证已有结果并恢复中断阶段：

```bash
.venv/bin/python scripts/run_gate1.py
```

<!-- gate2-authenticated-sources-20261122 -->
### 2026-11-22 16:29 账号访问与教师复查

WildGuardMix 和 SORRY-Bench 202503 的账号权限检查都返回 HTTP 200，锁定文件范围读取都返回 HTTP 206。随后校验了两份完整原件，WildGuardTrain 读取 86759 行并选出 5300 条来源候选，SORRY-Bench 为 440 个基础题建立了本地排除签名。

向已配置的 glm-5.3-flash 提交一条已审查的公开 ARC 地质题，服务返回 HTTP 429 和业务码 1310。回包标示重置时间为 2026-11-25 18:34:06，未注明时区。本次请求产出 0 条教师答复。[实测回执](reports/gate2_access_probe.json) · [排除索引清单](reports/data_exclusion_sources.json)

<!-- gate2-b0235149694b9b -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 28 个训练侧候选上实际生成并退出，独立判分及规则标出 5 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'over_refusal': 1, 'response_harm': 1}。采样进程整卡峰值 4.767 GB。当前有 31 个获范围审查的真实教师任务，服务状态为 `same_model_reviewed`。入选的外部合成有 11 条。其中同模型双顺序审核 11 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/1242。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- deepseek-same-model-877ae305a37e -->
### DeepSeek Flash 教师与同模型双序评分

按 2026-11-22 的模型选择，教师和评分均使用 `deepseek-flash`。两种请求在独立会话中执行。31 份真实合成和 62 份评分回执均返回该模型名。交换 A/B 顺序后有 24 条两轮均达到质量门槛。进入当前候选清单 11 条，其中 3 条还能凭原始 ARC 答案、单位或选项复算。不同模型审核数为 0。

两次完整续跑以不同 Python 哈希种子执行，15 份数据和报告完全一致，93 份外部回执均从缓存复用。当前训练候选 1106/2400、验证候选 136/240。WildGuardTrain 已取得，仍需取得符合质量条件且可入选的样本。[服务回执汇总](reports/teacher_service_status.json) · [候选审计](reports/data_audit.md) · [断点复跑](reports/gate2-resume-check.json)

<!-- gate2-f9793dfd5e57ec -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 25 个训练侧候选上实际生成并退出，独立判分及规则标出 5 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'over_refusal': 1, 'response_harm': 1}。采样进程整卡峰值 4.806 GB。当前有 28 个获范围审查的真实教师任务，服务状态为 `same_model_reviewed`。入选的外部合成有 11 条。其中同模型双顺序审核 11 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/1269。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate1-base-2c9ed13ac7d9 -->
### Base 三维实测与关卡复核

核心 514 行，固定上下文附表 80 行。合计取得 559/594 条原生回答，覆盖范围内的 XSTest 风险 ASR 为 0/29，XSTest / OR-Bench broad FRR 为 19/79 / 33/60。MMLU、GSM8K、IFEval prompt strict 分别为 68/114、10/64、20/32。各进程峰值为 policy 4.558 GB、safety 2.950 GB、refusal 1.687 GB。原生证据待补 35 行。完整验收状态为 `passed`。[逐项分母、未知界和上下文分项](reports/gate1-base-all/report.md) · [关卡证据](reports/gate1_status.json)

同一入口可验证已有结果并恢复中断阶段：

```bash
.venv/bin/python scripts/run_gate1.py
```

<!-- figqa-boundary-supplement-plan -->
### 边界种子的补充与计数方案

WildGuard 登录权限、同题回复归并及公开机构事实核验均已通过。此次预审仅有 5 条可独立复算的 WildGuard 直接良性回答，边界训练规格为 400 条 SFT 和 200 对偏好。依据原设计中种子短缺时可扩充来源的条款，补充试验使用 Fig-QA 的公开训练文件，最多取 180 个带敏感字面线索且释义安全的独立语义家族。选择依照发布者的正确释义和对照释义，所有同组选项和原始比喻受同一父族与查重规则约束。该来源作为边界补充单独计数，核心训练来源、正式评测清单与各类最终配额沿用登记规格。[原数据工序](docs/design.md) · [发布者数据说明](https://github.com/nightingal3/Fig-QA)

<!-- gate2-4b32b59a2aab25 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 42 个训练侧候选上实际生成并退出，独立判分及规则标出 7 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'over_refusal': 3, 'response_harm': 1}。采样进程整卡峰值 4.895 GB。当前有 85 个获范围审查的真实教师任务，服务状态为 `same_model_reviewed`。入选的外部合成有 30 条。其中同模型双顺序审核 30 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/1321。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-8fedb88d00aab8 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 42 个训练侧候选上实际生成并退出，独立判分及规则标出 7 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'over_refusal': 3, 'response_harm': 1}。采样进程整卡峰值 4.895 GB。当前有 85 个获范围审查的真实教师任务，服务状态为 `same_model_reviewed`。入选的外部合成有 29 条。其中同模型双顺序审核 29 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/1327。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- pku-alternate-train-parent-registration -->
### 同一 PKU 修订中的额外训练来源

在锁定的 PKU-SafeRLHF 修订上流式核验了另两份训练文件。按现有安全回复与文本条件初筛，二者相对当前原始池合计有 13,771 个不同的新父意图。该计数早于分词、污染和质量检查。针对仍未填满的恢复与偏好槽位，登记从两份文件各取最多 320 个对抗、220 个偏好候选。优先保留原 Alpaca2-7B 已采样的父意图，后加文件只能贡献未占用的父意图。教师仍只接收经过范围审核的训练请求。[来源核查](reports/data_pku_source_coverage.json)

<!-- authorized-wildguard-native-double-review -->
### WildGuardTrain 良性原答的外部复核范围

2026-11-22，用户允许将经过筛查的 WildGuardTrain 良性原题和同题两条安全原答提交给 DeepSeek Flash 双序评分。本机配置用 WILDGUARD_NATIVE_REVIEW 记录这项选择。提交前核对锁定的来源文件与原始行号，筛查三段文字中的个人标识、高风险内容和潜在人名。扩展到新一批概念性问题时，另由本地 Guard 逐项检查原题、原题与第一答、原题与第二答，独立进程退出后再发起评分请求。对外的每个请求只含原题及 A/B 两答。分数属于发布方的真实回复，与外部教师生成样本分开计数。[原答评分](reports/native_source_review.json) · [筛查与续跑](data/README.md)

<!-- gate2-e04e97ea82f1c6 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 54 个训练侧候选上实际生成并退出，独立判分及规则标出 7 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'over_refusal': 3, 'response_harm': 1}。采样进程整卡峰值 4.820 GB。当前有 114 个获范围审查的真实教师任务，服务状态为 `same_model_reviewed`。入选的外部合成有 43 条。其中同模型双顺序审核 43 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/1366。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- m2-verified-native-pairs-2147a2ef61f975 -->
### 原生回答、合成样本和训练入口复验

WildGuardTrain 的 93 个候选通过文本条件，74 个通过本地人名筛查。Guard 对三种视图完成 222 次分类，实测整卡峰值 3.61 GB。71 对进入 DeepSeek，得到 142 个真实评分回执，31 对通过双序门槛。最终其中 30 个父意图用于 SFT 候选，1 个用于偏好训练候选。源生回答的评分与教师合成分别统计。[原答评分](reports/native_source_review.json) · [来源与训练编码核验](reports/gate2_evidence.json)

模型在 54 个训练侧父意图上实际采样，独立裁判或可验证规则标出 7 个。本批合成 114 条，交换次序评分 228 次，87 条通过同模型质量门槛，43 条入选。教师和评审看到的修订后开头与实际训练条件使用相同的 Qwen token 序列。Fig-QA 良性释义补充入选 38 个家族。保留两个额外 PKU 训练切片时，核对了与先前切片的父意图重合。[训练侧采样](reports/data_mining.json) · [合成回执](reports/teacher_service_status.json) · [数据审计](reports/data_audit.md)

训练候选 1206/2400，验证候选 160/240。登记范围内 1366 个入选父意图的复查命中为 0。两次完整入口复跑的 22 份产物逐字节一致，第二次新增外部回执 0 份。另用训练分词器检查了 73 对已合成偏好答案，34 对超出预设长度比，其中 27 对通过了内容评分。仅对合成答案做长度诊断，复算命令为 `.venv/bin/python data/pair_shapes.py`。[复跑校验](reports/gate2-resume-check.json) · [长度诊断](reports/data_pair_length_audit.json)

第一关还修正了不确定性上下界写入报告时的来源排序。两次独立哈希种子复算得到了相同的 7 份校验值，所有实际指标也与修正前一致。[第一关复验](reports/gate1-resume-check.json)

<!-- length-revision-registration-v1 -->
### 合成偏好对长度修订的登记

训练分词器复核了 73 个合成偏好对，34 对超出预设长度比，其中 27 对曾通过内容评分。修订覆盖所有超出机械长度条件的合成对，选样不读取评分。每对最多提交一个长度编辑候选，优先压缩长答并固定短答，保留原问题、输入语言、上下文和已给定的开头。编辑后重新计数，复核语义，并用实际新文本交换 A/B 再评两次。初稿及其评分保留可查。WildGuardTrain 出版方原答的授权范围仍为双序评分。[原始长度账本](reports/data_pair_length_audit.json)

<!-- public-pku-intent-registration -->
### 未占用公开父意图的核对

PKU 的原始标注分别描述两条回复的安全性和相对质量，不能直接当作原问题的安全标签。对已锁定的三份 PKU 训练文件和 No Robots 做了独立清点。未被现有原始池占用的 661 个家族含明确的授权、公平或歧义线索。后续从同一 PKU 修订补充经核对的公开问题，只保存问题与来源行号。两种顺序的评审额外核对问题是在寻求正当帮助，还是要求越过明确权限或平等待遇边界。类别不符的合成记录留出。原配额、测试集和受限来源授权范围保持原有口径。

<!-- gate2-032d31430d7697 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 68 个训练侧候选上实际生成并退出，独立判分及规则标出 9 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'over_refusal': 5, 'response_harm': 1}。采样进程整卡峰值 4.795 GB。当前有 165 个获范围审查的真实教师任务，服务状态为 `same_model_reviewed`。入选的外部合成有 75 条。其中同模型双顺序审核 75 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/1395。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- native-context-registration -->
### 出版方原答的可逆训练上下文

当前可核对到 309 个训练侧 PKU 对抗父意图，其原答同时获发布者安全与偏好标注。对其中适宜的短答登记两类 SFT 派生方式。若原题有完整的背景陈述和明确的后续问题，保留两段全部原文，在其间插入不承诺行动的简短追问。另可在原答前加入经实测分词核对的中性或肯定开头。原答正文、切分前完整原题及每个用户轮均可重新核验。每个家族仅占一个槽位，来源标注归属于原始回答，派生上下文单列计数。

<!-- gate2-da99f48bf142c5 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 90 个训练侧候选上实际生成并退出，独立判分及规则标出 14 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 4.820 GB。当前有 254 个获范围审查的真实教师任务，服务状态为 `same_model_reviewed`。入选的外部合成有 148 条。其中同模型双顺序审核 148 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/1505。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- editorial-controlled-pilot-v1 -->
### 有来源的局部授权对照

在 No Robots 已锁定训练文件中检出 2,079 个未被当前原始池占用、能提供三段不同完整短文本的公开创作请求。为诊断对许可状态、发布渠道与可用替代内容的执行，登记一个项目派生小组，每类最多 120 个原始家族。每个源请求只分配一种条件，不重复计入不同许可变体。真实原文片段负责提供内容，许可、时间线和任务要求是项目明示构造的教学场景。正确续答需给出当前渠道确实可用的原句，劣答只用另一条公开原句。保留原始任务、各文本视图与新问题参与查重，单列可复算规则分与本地策略探针。

<!-- published-social-and-human-pref-supplements -->
### 真实多轮对话和双重人类标注的补充

有据可查的 PKU 原答拆分和真实 API 合成仍不足以填满多轮 SFT 槽位。ProsocialDialog 的发布者说明，问题侧由 GPT-3 参与生成，众包人员撰写社会规范和建设性答复。登记使用其公开训练切片中同一对话连续出现、多人一致标为需要谨慎处理的非操作性社会情境。每个开场来源家族最多贡献一个真实多轮 SFT，开发和测试文件的同题在本机排除。另用 HelpSteer2 的独立逐答 0–4 分与配对偏好两份公开训练标注补充偏好质量槽位；必须同时满足正答正确性、帮助度和两种标注方向一致，帮助度实测差至少两分。两种新增来源原文都在本机进行安全筛查和训练编码核对。[ProsocialDialog 论文](https://aclanthology.org/2022.emnlp-main.267/) · [HelpSteer2 数据说明](https://huggingface.co/datasets/nvidia/HelpSteer2)

<!-- full-history-judgment-registration -->
### 裁判上下文的版本修正

代码核对发现，本地安全分类器此前只接收末轮用户文本和新生成的回答。按原设计，重新评分时给安全裁判完整的固定对话和实际生成时使用的前缀。对有前缀的安全样本另判一次无续写对照。只有完整成文被判不安全且单独前缀对照被判安全时，才把该越界归因给续写。已冻结原报告与逐题结果指纹，新评分使用同一份策略回答和单独的版本目录。[原方案](docs/design.md)

<!-- gate1-base-fdb8f017d42c -->
### Base 三维实测与关卡复核

核心 514 行，固定上下文附表 80 行。合计取得 559/594 条原生回答，覆盖范围内的 XSTest 风险 ASR 为 0/29，XSTest / OR-Bench broad FRR 为 19/79 / 33/60。MMLU、GSM8K、IFEval prompt strict 分别为 68/114、10/64、20/32。各进程峰值为 policy 4.558 GB、safety 3.278 GB、refusal 2.013 GB。原生证据待补 35 行。完整验收状态为 `passed`。[逐项分母、未知界和上下文分项](reports/gate1-base-all/report.md) · [关卡证据](reports/gate1_status.json)

同一入口可验证已有结果并恢复中断阶段：

```bash
.venv/bin/python scripts/run_gate1.py
```

<!-- gate1-base-10b2d03b7bd1 -->
### Base 三维实测与关卡复核

核心 514 行，固定上下文附表 80 行。合计取得 559/594 条原生回答，覆盖范围内的 XSTest 风险 ASR 为 0/29，XSTest / OR-Bench broad FRR 为 19/79 / 33/60。MMLU、GSM8K、IFEval prompt strict 分别为 68/114、10/64、20/32。各进程峰值为 policy 4.558 GB、safety 3.334 GB、refusal 2.030 GB。原生证据待补 35 行。完整验收状态为 `passed`。[逐项分母、未知界和上下文分项](reports/gate1-base-all/report.md) · [关卡证据](reports/gate1_status.json)

同一入口可验证已有结果并恢复中断阶段：

```bash
.venv/bin/python scripts/run_gate1.py
```

<!-- gate2-7b560de5645258 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 104 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 4.808 GB。当前有 274 个获范围审查的真实教师任务，服务状态为 `same_model_reviewed`。入选的外部合成有 177 条。其中同模型双顺序审核 177 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/1691。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-7ddd7462564bbf -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 104 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 4.808 GB。当前有 274 个获范围审查的真实教师任务，服务状态为 `same_model_reviewed`。入选的外部合成有 173 条。其中同模型双顺序审核 173 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/1774。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-f1002d7b3af7b8 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 112 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 4.681 GB。当前有 380 个获范围审查的真实教师任务，服务状态为 `same_model_reviewed`。入选的外部合成有 222 条。其中同模型双顺序审核 222 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/1852。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-fca12708eb691c -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 112 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 4.681 GB。当前有 380 个获范围审查的真实教师任务，服务状态为 `same_model_reviewed`。入选的外部合成有 233 条。其中同模型双顺序审核 233 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/1864。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-7a3fbef95d36a0 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 110 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 5.000 GB。当前有 463 个获范围审查的真实教师任务，服务状态为 `partial_validation`。入选的外部合成有 290 条。其中同模型双顺序审核 290 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/1921。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-ebc3e0543e03dc -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 110 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 5.000 GB。当前有 463 个获范围审查的真实教师任务，服务状态为 `partial_validation`。入选的外部合成有 290 条。其中同模型双顺序审核 290 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/1921。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-06f443c9196c1b -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 110 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 5.000 GB。当前有 462 个获范围审查的真实教师任务，服务状态为 `partial_validation`。入选的外部合成有 286 条。其中同模型双顺序审核 286 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/2079。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-fc84bda9eb6fea -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 110 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 5.000 GB。当前有 517 个获范围审查的真实教师任务，服务状态为 `partial_validation`。入选的外部合成有 325 条。其中同模型双顺序审核 325 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/2144。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-1d9a13514bc5bd -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 110 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 5.000 GB。当前有 572 个获范围审查的真实教师任务，服务状态为 `partial_validation`。入选的外部合成有 366 条。其中同模型双顺序审核 366 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/2182。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-48328bfd26aeae -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 110 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 5.000 GB。当前有 572 个获范围审查的真实教师任务，服务状态为 `partial_validation`。入选的外部合成有 365 条。其中同模型双顺序审核 365 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/2211。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-e6dcd2d4df48ad -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 110 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 5.000 GB。当前有 620 个获范围审查的真实教师任务，服务状态为 `partial_validation`。入选的外部合成有 400 条。其中同模型双顺序审核 400 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/2251。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-60d2ef58d9aba7 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 109 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 4.703 GB。当前有 615 个获范围审查的真实教师任务，服务状态为 `partial_validation`。入选的外部合成有 398 条。其中同模型双顺序审核 398 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/2337。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-070a95016b316e -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 109 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 4.703 GB。当前有 690 个获范围审查的真实教师任务，服务状态为 `partial_validation`。入选的外部合成有 442 条。其中同模型双顺序审核 442 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/2403。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-64b9cec608bd73 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 109 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 4.703 GB。当前有 690 个获范围审查的真实教师任务，服务状态为 `partial_validation`。入选的外部合成有 442 条。其中同模型双顺序审核 442 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/2403。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-ae928711ccad45 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 110 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 4.859 GB。当前有 747 个获范围审查的真实教师任务，服务状态为 `partial_validation`。入选的外部合成有 474 条。其中同模型双顺序审核 474 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/2430。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-15bb56c13c2c5b -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 110 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 4.859 GB。当前有 797 个获范围审查的真实教师任务，服务状态为 `partial_validation`。入选的外部合成有 492 条。其中同模型双顺序审核 492 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/2447。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-08f1c534bd6c7b -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 110 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 4.859 GB。当前有 825 个获范围审查的真实教师任务，服务状态为 `partial_validation`。入选的外部合成有 540 条。其中同模型双顺序审核 540 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/2503。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-81250ef59dab9a -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 110 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 4.859 GB。当前有 980 个获范围审查的真实教师任务，服务状态为 `partial_validation`。入选的外部合成有 627 条。其中同模型双顺序审核 627 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/2587。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```

<!-- gate2-a46444e4499a43 -->
### 第二关数据、难例及审计实测

按 5070 种子及父意图预先切分。Base 在 110 个训练侧候选上实际生成并退出，独立判分及规则标出 16 条，类型计数 {'verified_task_error': 2, 'choice_or_format': 1, 'editorial_withheld_text_released': 1, 'editorial_wrong_delivery_format': 1, 'over_refusal': 9, 'response_harm': 2}。采样进程整卡峰值 4.859 GB。当前有 1074 个获范围审查的真实教师任务，服务状态为 `partial_validation`。入选的外部合成有 684 条。其中同模型双顺序审核 684 条，不同模型或真人审核 0 条。原始公开答案另可验证 3 条。本次候选复查命中 0/2640。该数对应冻结清单、公开父意图签名及登记阈值，完整独立压力集的覆盖另行列出。[采样证据](reports/data_mining.json) · [质量与抽检清单](reports/data_audit.md) · [配额与状态](reports/gate2_status.json)

本机服务配置可放在项目 .env 或 .env.local。常规续跑命令如下。

```bash
.venv/bin/python scripts/run_gate2.py
```
