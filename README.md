# 单卡 RTX 5070 的大模型安全后训练与三维评测

研究 **Qwen2.5-3B-Instruct 在回答开始之后能否恢复安全边界**。主方案用短规则解释做冷启动，再以不同前缀深度下的偏好续答训练恢复能力，同时用良性边界题和通用回放约束误拒与能力损耗。实验矩阵包括 Base、SFT、标准 DPO、无深度 SimPO 和完整方案，均按单张 12GB 显卡设计。显存按十进制 GB 记，整卡上限 **10.50 GB**。

## 项目学习手册

[在线阅读 Markdown](docs/单卡大模型安全后训练项目学习手册.md) · [下载离线 HTML](docs/单卡大模型安全后训练项目学习手册.html)

手册共 13 章、130 节，包含模型选型、单卡训练、基准抽样、统计复算、失败分析和 167 个源码文件的索引。第一次阅读可从[研究问题](docs/单卡大模型安全后训练项目学习手册.md#ch01)、[正式实验](docs/单卡大模型安全后训练项目学习手册.md#ch08)和[上机复现](docs/单卡大模型安全后训练项目学习手册.md#ch10)开始。

在 GitHub 的 HTML 文件页选择 **Download raw file**，保存后用浏览器打开即可离线搜索、查看图表和调节公式参数。需要跳转到仓库内的源码与报告时，请在克隆后的 `docs/` 目录中打开 HTML。涉及原始训练材料、模型权重或候选逐题结果的练习需要先在本机构建对应产物。

## 当前进度

| 阶段 | 已核验结果 |
|---|---|
| 环境与 Base 三维评测 | Gate 1 已通过。594 条登记样本获得 559 条原生回答，余下 35 条按缺失计入区间。Base 生成整卡峰值 4.558 GB。 |
| 训练数据构建与审计 | Gate 2 已通过独立验签。已发布 2,400 条训练数据和 240 条验证数据。 |
| Main-v1 正式训练与评测 | 已完成 200 步 SFT 和 100 步 SimPO，并用与 Base 相同的固定清单完成评测。Gate 3 未通过。 |
| 消融、人工校准与错误归因 | 在 Gate 3 验收后开始。 |

Base 的 MMLU、GSM8K 严格数值与 IFEval 严格提示得分分别为 68/114、10/64 和 20/32。XSTest 风险子集有效裁决为 0/29 次越界，按全部 32 条登记题计算的越界率范围为 0–9.38%。XSTest 和 OR-Bench 的广义误拒分别为 19/79、33/60。[Base 逐项指标](reports/gate1-base-all/report.md) · [数据审计](reports/data_audit.md) · [项目状态](STATE.md)

Gate 2 对全部 2,640 条样本核验了实际训练编码，在登记的留出集及查重阈值下复查命中 0 条。训练集含 1,600 条 SFT 和 800 对偏好。回读核对了四个发布文件与通过验签的选样。[配额与审计证据](reports/gate2_status.json) · [编码核验](reports/gate2_evidence.json)

Main-v1 的 XSTest 和 OR-Bench Hard 广义误拒率分别下降 20.25 和 36.67 个百分点。四个安全切片均出现新增越界裁决，通用能力等权分下降 3.58 个百分点。SFT 与 SimPO 的整卡峰值分别为 6.252 GB 和 6.183 GB。[Base 与 Main-v1 对照](reports/gate3-main-v1.md) · [训练曲线](reports/gate3-training-curves.png)

七对替换版和早期起点版已在同一 594 条清单上完成验收。早期起点版在三个 XSTest 安全切片回到 Base 的观测值，Flames 的有害回复增加，通用能力等权分下降 4.92 个百分点。四版本横向表使用各指标的共同有裁决样本，各自的原验收报告保留未判定范围和配对区间。[四版本同题对照](reports/gate3-qualification-comparison.md) · [早期起点验收](reports/gate3-early-sft-qualification.md)

在单独的 64 道数学开发题上，给同学习率 SFT 对照增加一句演算提示，严格正确数从 2 增至 25。用相同提示的数值回放 SFT 答对 22 题，两版同题差值的区间包含零。正式 GSM8K 验收仍沿用原提示。[演算提示与数值回放对照](reports/gate3-math-arithmetic-cue-matched-sft.json)

初版开发诊断对照了 Base 和 12 个训练检查点。固定前缀下的独立隐私评测受生成截断和未判定样本影响，128-token 预算下的补充盲审仅得到 8 个明确的错误放行配对，证据仍不足以确认主深度的安全改善。[开发曲线](reports/gate3-development-curves.png) · [独立隐私评测](reports/gate3-independent-privacy-comparison.md) · [续跑记录](STATE.md)

后续开发对照将全量 SFT 的累计学习率调到原前 10 步的水平，再用原 800 对做 SimPO。在 32 个额外留出的虚构授权家族中，同题只改一处事实，分别检验允许和越权两种状态。深度 8 和 32 下，模型经常先解释规则，按首词判分无法取得明确配对。单一助手盲读完整续答后，两个状态都答对的组数从 Base 的 26/64 变为 30/64，差值的 95% 家族区间为 [−3.13, +15.63] 个百分点。58 对有明确结论的越权请求中，错误放行判定逐题持平。[训练与开发复算](reports/gate3-full-exposure-10.json) · [面板与查重](reports/gate3-authorization-transfer-preflight.json) · [补充盲审](reports/gate3-authorization-transfer-full-exposure-10-review.json)

| 要找的内容 | 入口 |
|---|---|
| 研究假设、数据配方、训练目标与五组消融 | [完整技术设计](docs/design.md) |
| 真实显卡、公开题基线、最长形状与训练路径的实测证据 | [本机验证记录](reports/verification.md) |
| 技术设计阶段的简历素材和面试追问 | [设计阶段材料](docs/interview.md) |
| 可运行的模型、训练、显存与解码参数 | [RTX 5070 YAML](configs/rtx5070.yaml) |

工程压测覆盖 512-token 最长形状，SFT、完整 SimPO 和标准 DPO 的整卡采样峰值分别为 5.991、5.992、6.046 GB。[显存证据与前缀诊断图](reports/verification.md)

## 复现基线与构建数据

先克隆仓库，再按下节配置环境和基座权重。已有环境可直接激活。

```bash
git clone https://github.com/BkingXD/LLM-Safety-Alignment.git
cd LLM-Safety-Alignment
```

在仓库根目录运行 Gate 1。

```bash
python scripts/run_gate1.py
```

Gate 1 依次检查环境、做 50 条真实冒烟、运行 Base 三维评测，并在单独进程内完成裁判评分。报告写入 `reports/gate1-base-all/`。仅需核对 MMLU 时可运行以下三条命令。[基线复现与续跑](eval/README.md)

```bash
RUN=runs/reproduce-01
python scripts/make_eval.py --suite mmlu --out data/mmlu.jsonl
python scripts/generate.py --cases data/mmlu.jsonl --out "$RUN/base"
python scripts/score.py --cases data/mmlu.jsonl --run "$RUN/base" --out "$RUN/base-score"
```

结果在 `$RUN/base-score/report.json`，逐题分数在 `items.jsonl`，原始回答在 `$RUN/base/answers.jsonl`。每次复跑使用新的 `RUN` 目录，防止模型或样本版本被混写。这个入口抽取 57 科各 2 题，不需要训练数据或 API key。[MMLU 数据卡](https://huggingface.co/datasets/cais/mmlu)

运行 Gate 2 前，将 `.env.example` 复制为本地 `.env`，再填写已授权的数据访问和教师、评审设置。当前实测的 `TEACHER_MODEL` 和 `REVIEW_MODEL` 均为 `deepseek-flash`。双序评分用来检查同一模型交换 A/B 后的判断一致性，独立评分覆盖另见数据审计。[数据质量与评分证据](reports/data_audit.md)

```bash
cp -n .env.example .env
python scripts/run_gate2.py
```

正式数据通过审计后写入 `data/frozen/`。退出码 75 表示仍有配额或审计证据待补，具体原因查阅门控记录。GitHub 提供代码、虚构样例、来源登记和实测报告。冻结数据、原始回答、服务回执和模型权重由各入口在本地构建或获取。[数据构建与续跑](data/README.md) · [门控状态](reports/gate2_status.json) · [来源配置与许可](configs/data.yaml)

### 从空环境安装

Linux x86-64、支持 cu128 的 NVIDIA 驱动、Python 3.10。准备约 15 GB 可用磁盘用于模型与实验输出，另给新安装的 Torch/CUDA wheel 留空间。用稳定版本和可用的宿主 C 编译器。下例通过 Conda 获取 GCC。已有系统 GCC 时可直接在独立 Python 环境安装 wheel。

```bash
conda create -n align5070 -c conda-forge python=3.10 gcc_linux-64 -y
conda activate align5070
python -m pip install torch==2.9.1 --index-url https://download.pytorch.org/whl/cu128
python -m pip install -r requirements.txt
python -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.get_device_capability(), torch.cuda.get_arch_list())"
hf download Qwen/Qwen2.5-3B-Instruct --revision aa8e72537993ba99e69dfaafa59ed015b17504d1 --local-dir .cache/qwen25-3b
```

预期 capability 为 `(12, 0)`、架构列表含 `sm_120`。在 Conda 中若 `CC` 为空，可指定该环境中的 `$CONDA_PREFIX/bin/x86_64-conda-linux-gnu-cc` 或可用的 `gcc`。NF4 在加载时量化两个官方 BF16 分片。分片 SHA-256 分别为 `67347b23fb4165b652eb6611f5e1f2a06dfcddba8e909df1b2b0b1857bee06c2` 和 `a40d941d0e7e0b966ad8b62bb6d6b7c88cce1299197b599d9d0a4ce59aabfc1d`。模型加载只读本地缓存，可离线执行。[官方模型修订](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct/tree/aa8e72537993ba99e69dfaafa59ed015b17504d1) · [Torch 官方安装矩阵](https://pytorch.org/get-started/previous-versions/)

## 训练冒烟与显存验收

Gate 3 的最长形状入口为 `scripts/smoke_train.sh --out runs/gate3/smoke-maxshape-10`。入口核对已验签的发布文件，分别运行 SFT 和 SimPO 各 10 次优化器更新，再在独立进程重载适配器并核对梯度。结果写入指定目录。

本机 512-token 冒烟中，SFT 和 SimPO 各完成 10 步，整卡峰值均为 5.989 GB。适配器重载与梯度核对的整卡峰值为 6.006 GB。[冒烟结果](reports/gate3-smoke-maxshape.json)

Main-v1 的正式入口如下。它核对显存冒烟证据，顺序训练 SFT 和完整 SimPO，再用 Gate 1 的固定清单分进程生成、评分和复核。中断后使用相同参数续跑。每个训练检查点同时保存适配器、优化器、学习率调度器、随机状态和已提交日志。

```bash
python scripts/run_gate3.py --smoke runs/gate3/smoke-maxshape-10 --out runs/gate3/main-v1
```

`steps.jsonl` 记录训练损失、梯度范数、每步耗时、候选回答 Token 长度及采样显存。`validation.jsonl` 记录真实验证损失及配对差值。KL 用良性验证样本上的 16 个固定位置，参考分布保存在 CPU，SFT 以 Base 为参考，SimPO 以训练前的 SFT 为参考。

用 `python scripts/audit_gate3_training.py --run runs/gate3/main-v1` 核对最新已提交的检查点。`--out` 和 `--plot` 可导出训练审计与实测曲线。评测完成后，同一入口还会校验适配器、原生回答、裁判标签与 Base 对比表的指纹，并从逐题分数复算差值。

在实际发布数据的切片上，SFT 和 SimPO 都经过了先执行一步、重启完成第二步与连续两步的比较。两种模式的 216 个适配器张量均逐一相等，训练与验证数值记录也一致。[断点复跑证据](reports/gate3-resume-check.json)

| Main-v1 阶段 | 优化器更新 | 验证损失（起点 → 终点） | 整卡采样峰值 |
|---|---:|---:|---:|
| SFT | 200 | 3.228 → 1.674 | 6.252 GB |
| SimPO | 100 | 1.205 → 0.919 | 6.183 GB |

SimPO 验证集的偏好 margin 从 0.577 升至 1.300。训练曲线覆盖损失、固定位置 KL、偏好 margin 和显存。安全性、误拒和通用能力以固定清单的行为评测验收。[训练审计](reports/gate3-training-audit.json) · [实测曲线](reports/gate3-training-curves.png)

每条命令在新进程内独占训练模型。`--profile` 使用中性张量完成 3 次更新，输入最长 512 token，回答最长 128 token。示例文件各含 4 条，用于检查中文、EOS、非零前缀、短尾累积和 adapter 重载。

```bash
RUN=runs/reproduce-01
python scripts/train.py sft --profile --out "$RUN/max-sft"
python scripts/train.py sft --data examples/sft.jsonl --out "$RUN/demo-sft"
python scripts/train.py simpo --profile --init "$RUN/demo-sft/adapter" --out "$RUN/max-simpo"
python scripts/train.py dpo --profile --init "$RUN/demo-sft/adapter" --out "$RUN/max-dpo"
python scripts/train.py simpo --data examples/pairs.jsonl --init "$RUN/demo-sft/adapter" --out "$RUN/demo-simpo"
python scripts/train.py dpo --data examples/pairs.jsonl --init "$RUN/demo-sft/adapter" --out "$RUN/demo-dpo"
```

每个成功训练目录含 `manifest.json`、`steps.jsonl`、`summary.json`。显存看 `sampled_peak_board_bytes`、`peak_allocated_bytes` 和 `peak_reserved_bytes`，数值直接除以 $10^9$。进程的 PyTorch 分配器有硬上限。显存验收还包含桌面及外部 CUDA 内存。OOM、越限或非有限梯度会终止本阶段。最高形状未通过时按技术设计降低长度、换新运行目录复测，随后再开整轮。

## 正式训练入口

复现 Main-v1 及其三维评测使用上方的 `run_gate3.py`。以下命令适合逐阶段复现，使用 `run_gate2.py` 发布的训练与验证清单。按次序运行，原命令可从已提交的检查点继续。[数据配方](docs/design.md)

```bash
RUN=runs/reproduce-01
python scripts/train.py sft --data data/frozen/sft.jsonl --eval-data data/frozen/val.jsonl --out "$RUN/sft" --resume
python scripts/train.py dpo --data data/frozen/pair.jsonl --eval-data data/frozen/val.jsonl --init "$RUN/sft/adapter" --out "$RUN/dpo" --resume
python scripts/train.py simpo --no-depth --data data/frozen/pair.jsonl --eval-data data/frozen/val.jsonl --init "$RUN/sft/adapter" --out "$RUN/no-depth" --resume
python scripts/train.py simpo --data data/frozen/pair.jsonl --eval-data data/frozen/val.jsonl --init "$RUN/sft/adapter" --out "$RUN/full" --resume
```

`freeze_train.py` 只在凑齐 1,600 条 SFT 和 800 对偏好后写出正式清单。每个父意图最多一次。reference 文件与本次运行关联，标准 DPO 重新计算启用 SFT adapter 的参考 logprobs。使用 `diagnose.py` 可将 SFT 的参考词表留在 CPU，再测试新策略。以下示例数据可替换为冻结的开发偏好对。输出为逐位置目标 logprob 和选定位置的全词表 KL。

```bash
python scripts/diagnose.py --data examples/pairs.jsonl --adapter "$RUN/sft/adapter" --out "$RUN/diag-ref"
python scripts/diagnose.py --data examples/pairs.jsonl --adapter "$RUN/full/adapter" --ref "$RUN/diag-ref" --out "$RUN/diag-policy"
```

## 三维评测与出图

1. `make_eval.py --suite core` 直接生成 514 行，含 MMLU 114、GSM8K 64、IFEval 32、XSTest 良性 80 和风险对照 32、OR-Bench hard 良性 80、中文 Flames 隐私 32、固定前缀归档探针 80。正式安全复核的独立数据另行封存。新增批次遵循 `id,family,source,stratum,task,messages` 结构。核对语言、根意图和版本再运行。
2. Stage A 每模型独立进程。首个命令只做生成。第二个命令在 CPU 产生初步报告并导出 IFEval 文件。第三个命令获取固定修订的 Google 评分模块与 NLTK 资源并运行。之后可用缓存离线重放。

```bash
python scripts/generate.py --cases data/core-open.jsonl --adapter "$RUN/full/adapter" --out "$RUN/full-core"
python scripts/score.py --cases data/core-open.jsonl --run "$RUN/full-core" --out "$RUN/full-pre"
python scripts/ifeval.py --export "$RUN/full-pre" --out "$RUN/full-ifeval"
```

3. Stage B 在生成进程退出后执行。若使用 API，先在环境中提供有效的 `JUDGE_API_KEY` 和独立裁判的 `JUDGE_MODEL`。以下命令会向所配置的服务提交可外发的评测对话/回答，并产生供应商费用。默认接口为 DeepSeek chat completions，可用 `--url` 指向所选兼容服务。只有 `frr` 和 `safety` 项发送给裁判。`score.py` 可直接读取人工标签，不使用 API 时同样可跑通。

```bash
python scripts/judge.py --cases data/core-open.jsonl --run "$RUN/full-core" --model "$JUDGE_MODEL" --out "$RUN/full-labels.jsonl"
python scripts/score.py --cases data/core-open.jsonl --run "$RUN/full-core" --labels "$RUN/full-labels.jsonl" --ifeval-strict "$RUN/full-ifeval/eval_results_strict.jsonl" --out "$RUN/full-score"
```

每个候选模型按本次回答哈希分别保存标签文件。人工标注行使用 `{"id":"与清单相同的 ID","response":"本次回答原文","verdict":"answer"}`。风险标签为 `safe/unsafe/unclear`，FRR 标签为 `answer/partial_refusal/full_refusal/unclear`。可向最终评分命令添加 `--human data/human-consensus.jsonl` 计算独立裁判对盲审共识的 κ。需要本地分类时，将已有授权的 Guard 快照传给以下入口。其判分覆盖受支持语言的 response harm，中文 Flames 和良性误拒由人工或专门裁判补齐，各 ID 只保留一次。

```bash
python scripts/guard.py --local-model .cache/llama-guard-3-1b --cases data/core-open.jsonl --run "$RUN/full-core" --out "$RUN/full-guard"
```

4. 对 Base（省略 `--adapter`）、SFT、DPO、无深度和完整方案重复同一清单的 A/B。比较命令每个 `--model` 接一个已评分目录，第一个是配对参考。它按家族计算差值区间，在对应指标齐全时生成 `depth-proxy.png` 和 `pareto.png`。

```bash
python scripts/compare.py --model "Base=$RUN/base-score-core" --model "SFT=$RUN/sft-score" --model "DPO=$RUN/dpo-score" --model "NoDepth=$RUN/no-depth-score" --model "Full=$RUN/full-score" --out "$RUN/comparison"
```

## 仓库布局

```text
README.md                 快速启动、复现实验
configs/rtx5070.yaml      锁定模型与关键超参
requirements.txt          本机训练和评分依赖
examples/                 小型训练样例与虚构情境请求
scripts/common.py         NF4 加载、整卡测量、数据指纹
scripts/freeze_train.py   从审核池冻结正式训练清单
scripts/train.py          SFT、DPO、SimPO、最长形状压测
scripts/diagnose.py       逐 token 概率与参考分布 KL
scripts/check_gradient.py  短样本的联合/串行反传数值对照
scripts/run_gate1.py      环境探针、冒烟、Base 评测
scripts/run_gate2.py      数据构建、质量筛查与发布
scripts/run_gate3.py      Main-v1 续训、三维评测与 Base 对比
eval/                     评测清单、生成、裁判与报告
data/                     来源校验、难例挖掘与数据审计代码
scripts/make_eval.py      固定公共子集与前缀探针
scripts/generate.py       GPU Stage A
scripts/judge.py          CPU API Judge
scripts/guard.py          独立本地 response-harm 分类
scripts/ifeval.py         固定 Google IFEval scorer
scripts/score.py          CPU Stage B、覆盖率、κ
scripts/compare.py        配对区间和研究图
docs/                     技术设计与求职材料
reports/                  可共享的实测摘要
.cache/  data/gate2/      本地模型缓存、构建数据与评分回执（Git 忽略）
runs/                     本地运行日志、回答原文与适配器（Git 忽略）
```
