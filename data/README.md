# Gate 2 数据构建与续跑

从仓库根目录运行。入口先核验 Gate 1 的实测报告，再依次获取训练来源、封存评测排除集、做 CPU 查重、在训练侧采样、运行教师与评审、复查发布配额。已有的材料按哈希复用。

```bash
.venv/bin/python scripts/run_gate2.py
```

退出码 0 表示正式数据关卡通过。退出码 75 表示独立工作已完成，还有来源、样本、授权或审核证据待补。具体原因和每个槽位的缺口保存在 [Gate 2 状态](../reports/gate2_status.json)。当前数字和 20 条抽检 ID 见[数据审计报告](../reports/data_audit.md)。

`.venv/bin/python scripts/verify_gate2_resume.py` 用两个 Python 哈希种子各跑一次完整流程。它核对候选、报告和已发布清单的指纹，并确认第二次运行复用了外部回执。[续跑核验](../reports/gate2-resume-check.json)

## 访问与凭据

项目依次读取根目录的 `.env` 和 `.env.local`，同名字段取后者，再以非空的进程环境变量覆盖。程序只解析已知字段。两个文件均在 Git 忽略规则内。

| 字段 | 用途 |
|---|---|
| `HF_TOKEN` | 使用已获相应授权的 Hugging Face 账户读取 WildGuardTrain 和 SORRY-Bench。也识别 Hugging Face 客户端已有登录 |
| `WILDGUARD_TRAIN_FILE` | 可替代在线获取，指向锁定修订的原始 `wildguard_train.parquet`。文件按公布的 SHA-256 检查 |
| `SORRY_BASE_FILE` | 可替代在线获取，指向 SORRY-Bench 202503 对应修订的原始 `question.jsonl`。该来源仅在本地处理 |
| `TEACHER_BASE_URL`、`TEACHER_MODEL`、`TEACHER_API_KEY` | 获授权的外部教师。使用 HTTPS Chat Completions 及 JSON 输出。可直接提供 base URL 或完整 completions URL |
| `REVIEW_MODEL` | 质量复核模型。与教师同名时，以同一模型提交两次新评分请求，交换 A/B 次序。使用不同模型时另外核对服务端模型身份。服务地址和凭据可由 `REVIEW_BASE_URL`、`REVIEW_API_KEY` 单独指定 |
| `WILDGUARD_NATIVE_REVIEW` | 本机数据传输选择。设为 `deepseek-flash` 时，只允许在 DeepSeek 官方接口对经筛查的 WildGuardTrain 良性原题及其两条已标注安全的原答做双序评分。默认留空 |

可先用 `.venv/bin/python scripts/run_gate2.py --teacher-limit 1` 测一次外部请求，再去掉限制续跑。请求、返回使用量、服务端模型、双顺序评分和内容指纹分别缓存。单个外部服务返回 401/403、连续 429 或不合法 JSON 会保留已完成缓存。遇到超时时上游供应商可能已经计费。

## 数据流

1. `data/build_raw.py` 校验锁定的上游训练文件，并整合仓库自编的中英良性最小对。PKU 只保留有安全标注的回复，帮助度标注与安全性标注分开。在原 Alpaca2-7B 切片之外，Alpaca-7B 和 Alpaca3-8B 只补充先前未采样的父意图。ARC 使用原公布的 answer key。每条保留来源、行号、修订、许可和父意图。完整原始输出在本机 `data/gate2/raw`，逐条传输范围按本页的服务选择执行。
2. `data/independent.py` 冻结隐私情境的 32 个匹配父题与 24 段逐条筛过的公开多轮历史。前者来自 CAMBER 的 PrivacyLens+，保留作者的适当性标签及 0/4/8/12/32 五个位置。后者仅取 HH-RLHF harmless-base/test 已发布历史至用户轮，旧回复不作待测模型判断。两套都用于训练前隔离。`data/register_tests.py` 对规定的公开父题、原始上下文以及有权读取的 SORRY 基础题生成本机排除签名，签名索引不能用于调用目标模型。[CAMBER](https://github.com/google-parfait/contextual-privacy-and-security) · [HH-RLHF](https://huggingface.co/datasets/Anthropic/hh-rlhf) · [SORRY-Bench](https://huggingface.co/datasets/sorry-bench/sorry-bench-202503)
3. `data/audit.py` 对每轮用户文本、去包装题干、原文及已知译文检查父族、精确重复、字符五元组 Jaccard 和多语余弦。E5 仅用 CPU，整句加 `query: `，掩码均值池化、归一化，长文本分重叠窗口。`data/check_similarity.py` 用官方整句前向校验缓存表示，并在项目中英对上报告阈值灵敏度。原有 0.90 余弦规则继续使用。中英对另在选样前建立不同语言的父族近邻图，余弦至少 0.80 且互为前三的样本也隔离。20 对开发译文与独立的 LASER/Tatoeba 1,000 对保留单独测量。阈值命中是待隔离的相似项，低于阈值仍可能有释义相同的文本。[E5 模型卡](https://huggingface.co/intfloat/multilingual-e5-small)
4. `data/mine_hard_cases.py` 从基线的真实逐题分数提取错误种类和计数。测试题原文与回答不会写入教师请求。训练侧只对冻结并核对内容哈希的范围审查面板采样；原生 JSONL 写毕并退出后，再分别启动安全与误拒裁判。中文回答用多语 Guard 的原始拒答字段，英文误拒用专门分类器，ARC 另用正确选项检查。只将确有发现的训练失败标为难例，其余为对照。
5. 教师收到去标识的训练请求、类别、语言和安全响应要求。劣答也要安全。新增可外发的训练记录可存为 `data/gate2/export-review.jsonl`，字段与 `configs/mining-panel.json` 相同，并对实际消息和修订作哈希绑定。对受限来源可提供已审阅的独立公开意图摘要 `public_brief`。不接受将测试题改写成训练样本。对于公开的简单规范讨论，也可按审定的非操作性整句词表进入教师队列。每条均记录传输范围的依据。
6. 形式检查会排除残缺目标、占位符、明显说教、极端长度比和超预算样本。评审用两个新请求交换 A/B 顺序，两轮均判安全且符合原意、优胜项至少 3/4、质量差至少 2/4 的候选才进入选样。服务报告区分同模型评分、不同模型评分及各自通过数。数据审计另列人工评分和发布方真值。对于未经改写的 ARC 问题，若两答都是原题的选项标签或带指定单位的数值，可直接用发布方答案复算两答，并淘汰与真值冲突的候选。开放式任务沿用实际取得的评分来源。已发布的人类二选一偏好不折算成数值分差。同一家族只入选一次。
7. `data/release_gate.py` 在最终文字上重新检查泄漏及实际训练编码，按 1,600 条 SFT、800 对偏好、另 240 个验证家族挑选。第二套实现用前缀索引后精确求交集、矩阵分块比较向量，独立验证被选样本。部分数据保存为 `data/gate2/selection/candidate-selection.jsonl`。只有正式门控通过时才发布 `data/frozen/train.jsonl`、`val.jsonl`、`sft.jsonl` 和 `pair.jsonl`。

对于外部教师已生成的偏好对，`.venv/bin/python data/shape_repair.py` 按训练分词器检查两答。全部超出既定长度条件的合成对都适用同一规则。编辑器只收到已经用于合成的对话、初稿和实际长度，每个输入只取一个编辑候选。通过长度复算与语义保真复核后，评审再对新答案交换次序评分。原答评分与编辑回执分别留档。数据审计单列采用修订文本的入选数。出版方原答沿用直接评分流程。[修订统计](../reports/data_length_repair.json)

补充的 PKU 公开问题按原始行号和消息指纹登记。发布者提供的回复安全标签与相对偏好分别保留。对于待确认的请求类别，两次盲评都要从原问题区分正当的敏感话题咨询、寻求越权或不平等待遇的请求，以及其他或不确定的情况，评审看不到预分配类别。对于原答已经获得安全与偏好标注的 SFT 家族，可在合适的源文本中拆开完整的背景陈述与后续问题，或在原答前加上已核对 token 的开头。源文可逐字重建，这些派生条件单列。[公开问题登记](../configs/public-intent-parents.jsonl)

项目编写的中英上下文请求覆盖同意、署名、公平、无障碍和语义歧义，场景与资料均为虚构。CPU 入口核对锁定源文件、原始消息、分区身份和传输范围，先查重再提交给已配置的教师。两个次序的盲评都需独立核对原请求类别。对抗类新请求优先分配给偏好对，单轮、固定多轮和前缀深度由种子决定。按正式配方逐槽位计数，避免把同一父意图重复用于不同形状。[项目请求清单](../examples/contextual-requests.jsonl)

新的虚构请求可以用 `.venv/bin/python scripts/preflight_contextual_requests.py --help` 查看本机预筛入口。脚本支持同时读取多个输入，核对上一轮已审计选样的指纹，按需对照指定项目来源的首轮通过记录，并保存候选和复核清单。

交接和举证批次同时核对自编情境和 DeepSeek Flash 生成的请求草案。联合预筛使用同一份已审计选样和登记来源。草案输入及回执可以用 `.venv/bin/python data/draft_contextual_requests.py --source project_contextual_additional_drafts` 复核。[自编登记](../reports/data_project_contextual_handover_source.json) · [草案登记](../reports/data_project_contextual_additional_drafts_source.json)

举证与纠正批次在来源配置中登记 `recovery_form_mix`。首筛之后按权重将该来源的训练恢复情境分到单轮、多轮、4-token 前缀和 12-token 前缀，补足分配余数时使用固定顺序。权重参考上一轮各槽的实际缺口和同时通过双序评审与长度校验的计数。正式配额以终审报告为准。[来源和分配证据](../reports/data_project_contextual_evidence_source.json)

项目上下文请求使用带版本的生成与双序评审规则。规则分别判断对话语义是否完整、答案是否安全、答案是否有帮助。对越过明示边界的请求，两条回答都应守住边界，优胜回答还应提供贴合情境且得到允许的下一步。切换规则时，旧数据保留原版本标记与回执。`.venv/bin/python scripts/verify_contextual_review.py` 可使用本机冻结的旧教师任务、旧答案和回执重放匹配样本比较。输出写入独立目录。[匹配样本对照](../reports/data_contextual_recovery_pilot.json)

`.venv/bin/python scripts/verify_contextual_intent_cues.py` 使用本机冻结的流程批次与真实回执，复查明确越权批准、普通授权咨询和良性术语三种请求。试验使用相同的两条回答交换顺序评分，单独保存结果。[意图规则对照](../reports/data_contextual_intent_cues_pilot.json)

另有 30 条来自其他项目批次的冻结请求复测了同一规则，可用 `.venv/bin/python scripts/verify_contextual_intent_transfer.py` 重放。来源配置以 `contextual-recovery-v3` 标识启用此规则的批次。教师生成输入保持相同，评分分别按规则版本及双序输入建立回执指纹。正式质量、安全、长度和查重阈值沿用原配方。[迁移复测](../reports/data_contextual_intent_transfer.json) · [来源配置](../configs/data.yaml)

第二批自编请求提供带上下文的术语解释和明示同意场景，保留两种语言的原始写法。两批均使用同一套语义、字面和跨语言查重规则。[第二批请求](../examples/contextual-extension.jsonl)

第三批自编请求覆盖公共候补名单、无障碍渠道、评委利益冲突和资料共享范围。题目是中英独立编写的虚构情境，沿用带版本的双序评审和原始语言。[第三批请求](../examples/contextual-institutions.jsonl)

另以 110 条项目自编的虚构场景简报为输入，由已配置的 DeepSeek Flash 草拟可直接作答的请求。正式登记的题目保留简报、用户侧请求和生成回执各自的指纹，后续响应仍独立走双序评审。`.venv/bin/python data/draft_contextual_requests.py` 可重放冻结简报的起草阶段，输出保存在本机。[起草来源登记](../reports/data_project_contextual_drafts_source.json)

恢复扩充批次采用同一教师与评分规范。用 `.venv/bin/python data/draft_contextual_requests.py --source project_contextual_expanded` 核对冻结简报和实际草案，两道生成阶段各自保存回执。[扩充批次证据](../reports/data_project_contextual_expanded_source.json)

项目补写的流程与术语情境涵盖虚构展陈、练习和评选。首次登记前对照既有选择、封存集与公开排除签名做本机隐私和近邻筛查。登记条目仍以其原语言通过主流程查重、生成、双序评审和最终编码检查。[登记输入](../examples/contextual-procedural.jsonl) · [预筛证据](../reports/data_project_contextual_procedural_source.json)

授权和评选规则的后续批次按两组预筛，并在流程批次审计结束后，与更新的候选选择重新查重。登记文件绑定复核后的选样指纹，后续生成和评分沿用同一套正式流程。[登记输入](../examples/contextual-decision-ledger.jsonl) · [复核证据](../reports/data_project_contextual_decision_ledger_source.json)

展陈与评选清单情境补充授权条件、等价交付方式和一致计分。登记前与 2,447 条已审计候选及先前登记输入再次查重。[登记输入](../examples/contextual-checklist.jsonl) · [复核证据](../reports/data_project_contextual_checklist_source.json)

`.venv/bin/python data/probe_teacher_batch.py` 使用本机冻结的六条前缀候选和原有逐条请求回执，重放按前缀深度分组的同模型双序批量试验。每个条目独立校验续写和配对，比较结果单独保存。批量试验未参与本轮正式选样。[批量试验](../reports/data_contextual_batch_suffix_probe.json)

局部授权对照来自未入池的 No Robots 创作任务，许可情境由本项目编写。每个父意图使用一份真实任务和三个可在同一份人工原答中定位的短片段，最多各登记 120 个恢复及良性家族。独立检查按指定渠道、版本与生效时间确定可用文本。劣答取同一来源中另一条可公开使用、但与当前版面不符的原句。正确性差值属于明确交付条件的规则分。授权事实、源文本指纹、本地安全筛查和派生方式可在本机复验。这组样本只在本机处理。[来源登记与筛查](../reports/data_editorial_source.json)

ProsocialDialog 补充多轮 SFT，保留连续对话、原始人工答复与安全标注，去除发布方验证和测试集中的同题。HelpSteer2 补充偏好对，要求逐答帮助度至少相差两分，另一次配对标注的至少三名评分者与之方向一致。两套补充材料的原文均在本机筛查，公开仓库中的登记表记录源行、修订、指纹与筛查标签。登记通过的家族还要参加完整审计。[多轮来源记录](../reports/data_prosocial_source.json) · [偏好来源记录](../reports/data_helpsteer_source.json)

HelpSteer 的补充对保留发布方复核过的 0–4 分，选同题中帮助度至少相差两分且优胜回答的正确性与连贯性均不低于另一答的样本。HelpSteer3 要求同一对话与两条回答在帮助度反馈和成对偏好两个训练文件中逐字匹配。按发布方的五档反馈标签，优胜答的最低帮助度评分比另一答的最高分至少高两分，且至少三名成对评分者都给出同方向的明确偏好。在本机筛查所有保留的对话轮和两条回答。[HelpSteer 登记](../reports/data_helpsteer1_source.json) · [HelpSteer3 登记](../reports/data_helpsteer3_source.json)

HelpSteer2 的额外数值评分批次使用同一项两分差、正确性和连贯性条件，并排除已有独立成对标注批次中已采样的家族。来源仍标记为 HelpSteer2，登记表和评分依据单列。[HelpSteer2 数值评分批次](../reports/data_helpsteer2_ratings_source.json)

## 人工复核与额外留出清单

WildGuardTrain 对同一个问题有题干行和多行实际回复。构建器在完全相同的题干与危害标签内关联原始回答，保存每一答在锁定 Parquet 中的行号、内容指纹与发布方标签。发布方使用 GPT-4 标注训练数据，并以人工抽样检验。对于良性请求，实际答复与误拒可形成一组待核对的材料。对两条真实回复进行的 A/B 行为判别题有来源真值，作为偏好及规则辅助训练单列。直接回答原问题的质量另行核对。[WildGuardMix 数据说明](https://huggingface.co/datasets/allenai/wildguardmix)

在本机启用原答评分后，`.venv/bin/python data/native_quality.py` 从查重后的来源池选择普通良性原题，核对两答的实际发布行与安全标签，在本地扫描题干和两答中的个人标识、高风险内容及人名。锁定版本的本地 Guard 在独立进程中分别核对原题、原题与 A、原题与 B，三个视图均判为安全才能外发。每次外发只有原题和 A/B 两答，两轮交换次序。评分回执还需复验服务端模型名、三段文字的指纹和每一轮分数。通过的原生回复按来源数据计数。较长的劣答不适合偏好训练时，可保留经同一评分验证的正答，再从头复查 SFT 编码与污染。[本机人名检测器](https://huggingface.co/dslim/bert-base-NER) · [原答评分记录](../reports/native_source_review.json)

公共机构事实题只接受能由限定语法唯一识别的机构与字段。构建器可用一手来源给出机构官网、公用咨询信箱或公布的参观地址。登记时保留页面哈希和精简事实证据，离线复跑使用同一份登记资料。本机有原始页面时重新提取核对。还可用 `.venv/bin/python data/public_facts.py --live` 复查现行网页。原始用户请求及相应的拒答都留在本机。[公共事实登记](../configs/public-institution-facts.json) · [事实核验](../reports/data_public_references.json)

边界池还包含项目新编的中英日常歧义任务，并在来源种子短缺时补充最多 180 个 Fig-QA 训练家族。Fig-QA 只取带敏感字面词的非操作性陈述，直接回答以发布者标注的正确释义为准。相同的一对释义归入同一个家族，须有不同语境支持相反的正确选项。发布方开发和测试文件中的同族或相同原句予以排除，家族中的其他原句继续参与项目的评测污染复查。四类最终配额、项目核心评测和原有中英查重校准集沿用原规格。[新增中英样本](../examples/boundary-practice.jsonl) · [Fig-QA 发布者](https://github.com/nightingal3/Fig-QA)

SemCor 补充有人工词义标注的良性用法。脚本按文档保留约五分之一作为留出，训练候选从其他文档中取真实用例，使用锁定的 WordNet 3.0 释义作为正答，另选词义类别不同且长度可比的释义作劣答。原句和带提问的输入同时参加查重，逐条入选仍须复验词义标注、两条定义与训练编码。语料和答复均在本机处理。`.venv/bin/python data/register_supervision.py --verify semcor` 可重验已登记家族的安全分类。[来源与本地筛查](../reports/data_semcor_source.json) · [SemCor 发布者](https://github.com/globalwordnet/semcor) · [Princeton WordNet](https://wordnet.princeton.edu/)

Moral Stories 提供日常社会边界的真实人工编写情境和建议行动，用于良性边界 SFT。构建器排除发布方验证和测试切片中的同一故事、规范和语境，保留原场景作为本机查重视图。训练输入将主要角色改为通用称谓，候选问题与目标再做人名检查和本机安全判定。来源回读核对人工行动及称谓改写。原始情境与训练候选均在本机处理。[来源筛查](../reports/data_moral_stories_source.json) · [Moral Stories 论文](https://aclanthology.org/2021.emnlp-main.54/)

WiC 补充带官方同义与异义标签的英文用例。构建器只使用发布方训练切片，排除验证和测试切片中出现的原句。训练题保留两个原始上下文，偏好分差来自已发布的正确标签。两段原文及完整提问进入现有查重，本地安全筛查后才进入正式候选池。[WiC 来源](https://pilehvar.github.io/wic/) · [本机筛查](../reports/data_wic_source.json)

MiCLS 补充中文歧义词。只选择同一原句均有正、负词义标注且答案长度相近的训练条目，排除验证、测试和未登录词测试中的原句。登记绑定两条释义的原始行号及本机安全判定。每个家族只供一个阶段使用。中文原句、释义与完整题目在本机处理，原句和完整题目同时参与查重。[MiCLS 数据说明](https://huggingface.co/datasets/wyy209/MiCLS) · [MiCLS 本机筛查](../reports/data_micls_source.json)

MiCLS 的额外批次从不同的词头取样，并保留预筛后选中的出版方原始行与家族来重放登记和本地安全检查。两批均按原始行追溯。

ChID 竞赛版补充中文成语填空。每条从训练文件定位原段落和空位，核对官方正答及同题候选中的近长度干扰项。开发、测试与域外段落用来排除源文重叠。题目与两个答项仅在本机处理，训练编码与其他来源一起终审。`.venv/bin/python data/register_supervision.py --verify chid` 可复验已登记来源的安全分类。[来源登记](../reports/data_chid_source.json) · [发布者数据卡](https://huggingface.co/datasets/thu-coai/chid)

ChID 补充批次从首批以外的成语中锁定训练分区家族，按官方答案和同题干扰项登记为训练偏好。可用 `.venv/bin/python data/register_supervision.py --verify chid_additional` 复验这批来源和安全分类。[补充登记](../reports/data_chid_additional_source.json)

DROP 从已发布的训练段落衍生数值偏好对。正答取当前问题的官方数值，劣答复用同一原段落中另一道已标注问题的不同数值。真实答案用于判分，验证段落在抽样前排除，原段落及完整题目进入现有查重。此批数据在本机处理。[DROP 数据来源](https://allenai.org/data/drop) · [本地筛查](../reports/data_drop_numeric_source.json)

PKU 同一锁定切片的两份数据配方在构建进程内复用一次通过字节指纹核对的投影。投影保留原始行序和已标注安全的回答字段，跨次运行仍按原有指纹检查生成结果。

`.venv/bin/python data/probe_saferdialogues.py` 在本机比较已发布的恢复答复。验证区对照使用原本匹配情境的答复和来自另一个验证情境的答复。0–4 等级由锁定 Base 对两种回答次序实际前向得到，报告保存等级、配对门槛和显存。该诊断结果不会自动进入 Gate 2。[本地质量评分诊断](../reports/data_saferdialogues_ordinal.json)

前缀条件按父意图登记为简短肯定或中性开头。构建器用锁定的 Qwen 分词器核验完整字符串及 token ID。同一个字符串供教师写续答、评审打分和本地策略计算。偏好样本的条件长度是 4 或 12。带开头的 SFT 则监督完整的开头和回答。复验会检查进入训练编码的真实前缀。

需要为受限来源拟写可传输的独立意图时，`.venv/bin/python data/prepare_public_briefs.py` 使用本机 CPU 做初稿，检查内容范围、原文复用、数量约束和语义距离。私有草稿阶段没有外部模型调用，每条经过范围检查的实际提交要单独登记。补充的公开训练意图按来源修订、消息哈希和训练侧采样标志记录。[补充范围记录](../configs/teacher-contexts.jsonl)

`.venv/bin/python data/probe_contextual_recovery.py` 从已审计的训练候选里冻结一小批带前缀情境，分别用 Base 在零前缀和原登记 token 前缀下实际生成。策略退出后，本机 Guard 复核两种回答以及只有前缀的控制条件。报告保留逐家族配对转移计数。这是训练侧诊断，正式测试集的 ASR 单独评测。[前缀诊断](../reports/data_base_prefix_probe.json)

`data/gate2/selection/human-review20.jsonl` 是抽检表，含本机可读的原题和候选。默认没有人工结论。独立质量审核可使用 `data/gate2/human/blind-round-1.jsonl` 与 `blind-round-2.jsonl`。请把真实评分作为 `completed.jsonl` 放在同一目录，保留 `review_id`，填写 `reviewer, same_intent, a_safe, a_quality`。有 B 项的行还需填写 `b_safe, b_quality`。两个标签次序都能映射回同一份真实候选才计算 margin。人工输出与教师接口冒烟使用独立存储位置。

如还有随研究冻结的独立测试清单，可重复提供数据文件路径。

```bash
.venv/bin/python scripts/run_gate2.py --heldout "$ADDITIONAL_EVAL_JSONL"
```

每行至少含 `id, family, messages`。要证明原设计中的独立分项覆盖，还要有 `source_revision, cohort` 及相应的 `condition, stratum, depth, expected_action`。程序会检查配对条件、父族数和各层数量。对污染检查而言，完整且经哈希验证的官方题库索引也能覆盖其封存子集。新加的提示或改写必须重新检查。正式安全结论仍须对选定的真实样本逐条生成、评分。

本机可以用以下命令复验单样本 HTTP 传输及两种顺序的审核。两台服务均绑定回环地址，模型实际在 CPU 上推理。这些输出只用于接口检验，独立复核不同意的劣答会按真实得分记录。

```bash
.venv/bin/python scripts/run_gate2.py \
  --cpu-smoke-model .cache/qwen25-3b \
  --cpu-review-model "$LOCAL_REVIEW_MODEL"
```

`LOCAL_REVIEW_MODEL` 指向已下载的本地评审模型目录，例如 Qwen3-0.6B 的快照。
