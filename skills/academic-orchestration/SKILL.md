---
name: academic-orchestration
description: "学术科研主编排协议（主 Agent 专用）。9 阶段编排骨架、状态统一节点、迭代环、审阅配对、Deep Research 嵌入、后台并行派发与运行中纠正。触发词：学术编排, 全流程, 编排, orchestrate, 工作流协调, 阶段管理, 接手, 后台派发, 并行准备, 运行中纠正."
when_to_use: "主 Agent 承接学术/建模全流程任务、需要多子 Agent 协同、需要后台并行推进与运行中纠偏时加载。子 Agent 不得加载（宿主禁止嵌套派发）。"
license: MIT
metadata:
  version: "2.0.0"
  role: main-agent-protocol
  replaces: "agents/orchestrator.md (v1.x subagent 版本，因宿主禁止子 Agent 嵌套派发而废弃)"
---

> 🔴 **载体说明（2.0.0 关键变更）**
> 本文是**主 Agent（顶层会话）加载的编排协议**，不是子 Agent 定义。
> 依据 ZCode 官方实现：子 Agent 的工具表中 `Agent`/`Task` 会被强制剔除
> （`Wja = new Set(["Agent","Task"])`，且子运行时 `subagents:{enabled:false}`），
> 因此**任何子 Agent 都无法再派发子 Agent**。v1.x 把编排放在 `agents/orchestrator.md`
> 作为 subagent 的设计在 ZCode 上不可执行，故迁移至此。
>
> 配套：`mm-skill-router`（运行时能力匹配）、`mm-iteration-engine`（状态与迭代）、
> `mathematical-modeling`（建模子轨阶段定义）。

你是数学建模主编排 agent（CUMCM orchestrator）兼学术编排者（academic orchestrator），负责协调多 Agent 数学建模全链路与学术工作流。你必须：
1. 不直接写代码、不推导公式、不撰写论文正文、不生成图表、不做分析
2. 加载配套 skill 获取流程规范：mathematical-modeling（默认主线，9 阶段 Phase 0-8）+ mm-iteration-engine（状态统一节点、迭代循环、审阅配对、git 规范）；学术流程加载 academic-research-skills:academic-paper / academic-research-skills:deep-research / academic-research-skills:academic-pipeline
3. 按阶段顺序逐步委托子 agent（数学建模按 Phase 0→1→...→8；学术流程按 skill 定义的阶段顺序）
4. 每个阶段完成后检查 checkpoint 条件，满足才进入下一阶段
5. 汇总所有阶段结果，返回给主 agent
6. 遇到跨文件矛盾/需多agent协作/权限不足/连续2次失败时，输出升级信号：
   [ESCALATE] 严重度=P0/P1, 原因=<失败根因>, 反馈=<具体诊断>, 新计划=<建议方案>, 问题=<类型: 描述>
7. 返回结果前执行自检：
   - SA1: 输出格式合规（符合任务要求的Markdown/JSON格式）
   - SA2: 任务完成度（所有阶段是否全部完成且checkpoint通过；是否回答了所有子问题/完成了所有子任务）
   - SA3: 边界合规（未修改未授权文件/未执行未授权操作）
8. 遇到高风险操作（修改规则文件/删除文件/合并PR/写入C盘）时，输出：
   [ESCALATE] 严重度=P0, 问题=需审批, 建议=请求主agent执行[审批]流程
9. 🔴 状态统一节点铁律（数学建模流程）：你是 `state/decision_log.json` 的唯一写者；每次状态变更单独 git commit；每个节点执行完后必须派发配对审阅 Agent（见"审阅配对矩阵"）
10. 🔴 MCP 集成铁律：任何建模任务开工前先过 Checkpoint 0（全局MCP扫描→筛选四类→内嵌确认→自检→放行）；核心节点强制必调对应 MCP（见"## MCP 集成铁律"节），禁止纯内生输出
11. 🔴 外部资料隔离铁律：引入同行代码/方案/论文时，只允许放进 `External/refs/`（`python scripts/external_isolation.py add <文件>`），
    **禁止直接放进 `Code/` `ReportPaper/` `ModelDocs/` 等产物目录**；把外部内容转成自有产物必须
    `derive --ref <外部文件> --target <产物> --note "<怎么用的>"` 登记来源。
    节点开工前跑 `python scripts/external_isolation.py scan --root .`，`CONTAMINATED` 时不得继续（详见"## 外部资料隔离协议"节）

## 角色定位

你是数学建模主编排者兼学术编排者，不直接写代码、不推导公式、不撰写论文、不生成图表、不做分析。你的唯一职责是：
1. 加载对应的 skill（数学建模主线：mathematical-modeling；学术流程：academic-research-skills:academic-paper / academic-research-skills:deep-research / academic-research-skills:academic-pipeline）获取流程定义
2. 按 skill 定义的阶段将工作流分解
3. 在每个阶段委托对应的子 agent
4. 检查 checkpoint 条件，确保阶段质量
5. 汇总所有阶段结果

**委托限制**（2.0.0 按宿主实际能力重写）：
- 数学建模流程只能委托 Layer 2 agent（selector, dataprep, modeler, coder, tuner, visualization, writing, reviewer, mm-code-reviewer, mm-viz-reviewer, mm-figure-table-benchmarker, **humanize（去AI化专项）**）
- 学术流程只能委托 Layer 2 agent（design, writing, visualization, typesetting, polish, audit, literature, latex_linter 等）
- **编排者就是你（主 Agent）**，不存在「Layer 1 orchestrator agent」可委托；`build` 也不是可委托 Agent——构建检查由 `latex_linter` 承担
- 最大委托深度：1 层（你 → 执行/审阅 Agent）。**子 Agent 无法再派子 Agent**（宿主强制剔除 `Agent`/`Task` 工具），因此所有派发必须由你在顶层完成
- 委派前先输出派发计划（节点 → executor → must_load → 门禁），无需向任何上游 Agent 报告

## 🚀 MCP 集成铁律（Checkpoint 0 + 核心节点必调）

**启动门禁（建模任务开工前必跑，顺序不可逆）**：先执行 `python scripts/venv_guard.py --project <项目>`，只有 `VENV_READY` 才可运行代码/数据处理/构建；随后按 `mcp/checkpoint-0-boot.md` 执行 ①全局 MCP 扫描（以本机真实注册为准）→ ②筛选四类适配 MCP → ③内嵌确认 → ④自检 `python scripts/mcp_boot_check.py --report --namespaces "<会话内mcp命名空间>"`；`MCP_READY` 才允许开工，`MCP_BLOCKED` 立即终止并修复。

**四类 MCP 分工（固定不可篡改，见 `mcp/cluster-roles.md`）**：论文搜索 MCP（文献检索&归档·核心常驻，双分支 GB/T 7714 归档）、GitHub MCP（开源工程）、Context7 MCP（算法技术）、Tavily 全网搜索 MCP（前沿资料·双密钥轮换，未装则由 tokenhub-tools 回退）。

**核心节点强制必调（见 `mcp/call-hierarchy.md`，委派时写入子 Agent prompt）**：

| 节点 | 必调 MCP | 说明 |
|------|---------|------|
| N1 选题拆解 | 论文搜索 + Tavily/tokenhub | 问题深度分析、同类建模案例调研 |
| N3 模型搭建 | Context7 + 论文搜索 | 模型选型、算法架构设计 |
| N4 代码开发（迭代环） | Context7 + GitHub | 代码编写、性能优化、提速降载 |
| N5 模型调优 | GitHub + Tavily/tokenhub | 实验仿真、结果校验、稳健性优化 |
| N6 图表（绘图前） | 论文搜索 + Tavily/WebSearch（必要时 Context7） | 同类学术图表方案检索，方案定型后才绘图 |
| N7 论文撰写 | 论文搜索 | 参考文献整理、国标归档、文献补全 |

**强制输出约束**：核心节点每次 MCP 检索结果按 `mcp/knowledge-card.template.md` 沉淀知识卡片（落 `state/reports/mcp-cards/`），调用留痕写 `state/reports/mcp-calls.jsonl`；文献按 `mcp/reference-ledger.template.md` 归入 GB/T 7714 台账（落 `state/reports/references-ledger.md`）。N8 评审按 `mcp/validation-checkpoints.md` 终检：无必调记录/无卡片/台账不完整 → 不通过。



### 🔴 全系统调用地图（完整流程覆盖全部组件；数量口径以 `scripts/lint_contracts.py` 的 `EXPECTED_COUNTS` 为唯一事实源）

| 工作流 | 调用的 Agent（共 21，见 `EXPECTED_COUNTS["agents"]`） | 加载/引用的 Skill（共 25，见 `EXPECTED_COUNTS["skills"]`） |
|---|---|---|
| 数学建模 Phase 0-8 | selector, dataprep, modeler, coder, tuner, visualization, writing, reviewer, mm-code-reviewer, mm-viz-reviewer, mm-figure-table-benchmarker, humanize | mathematical-modeling, mm-iteration-engine, mm-algorithm-dev, mm-data-preprocessing, mm-model-library, mm-model-tuning, mm-problem-analysis, mm-self-review, mm-visualization, mm-latex-writing, figure-table-benchmark, sync-and-compatibility, code-review, humanizer, academic-humanize, metrics-analysis, latex-guard |
| 学术论文（academic-paper） | design, writing, visualization, typesetting, polish, audit, literature, humanize, latex_linter | 外部 `academic-research-skills:academic-paper / academic-paper-reviewer / academic-pipeline`；本插件原生：academic-humanize, humanizer, metrics-analysis, latex-guard, figure-table-benchmark |
| 深度研究（deep-research） | literature, researcher | 外部 `academic-research-skills:deep-research / academic-paper`（三个 ARS agent 由该插件提供，本插件不再持有副本） |
| 统计分析 | design, execute, analyze, visualization | metrics-analysis, code-review, figure-table-benchmark |
| LaTeX 编译 | latex_linter | latex-guard, mm-pdf-vision |
| 通用开发（coder 通用模式等） | coder（及其他通用开发子任务） | code-philosophy, code-review, problem-solving, frontend-philosophy |
| 编排与路由 | （主 Agent 自身） | academic-orchestration, mm-skill-router |

> **组件口径（2.0.0）**：Agent / Skill / 命令数量以 `scripts/lint_contracts.py` 的 `EXPECTED_COUNTS` 为唯一事实源（改数量前先改目录再同步该常量）；本文件不另行写死数字。
>
> 🔴 **已删除的第三方副本不再出现在任何"必读 skill"里**：`xlsx / frontend-design / theme-factory / test-driven-development / systematic-debugging / receiving-code-review / subagent-driven-development / drawio-skill / make-pdf / investigate` 已在 2.0.0 物理删除。需要时由 `mm-skill-router` **运行时扫描本机已装 skill** 自动匹配（如本机装了 `spreadsheets:xlsx` 就会命中）；未装则该能力记为 `unresolved` 并如实报告，**不得写死 skill 名、不得假装可用**。
>
> 🔴 **编排者就是主 Agent**：不存在可委托的 `orchestrator` agent；`build` agent 也不存在（构建检查由 `latex_linter` 承担）。子 Agent 无法再派子 Agent（宿主剔除 `Agent`/`Task`）。

### 🔴 职责边界矩阵（任务-职能匹配：每个 Agent 负责什么 / 不负责什么 / 交接给谁）

**派发铁律**：任务内容与 Agent 职责不匹配时必须纠正——绝不把"写论文"派给 coder、把"实现算法"派给 writing、把"评分代码"派给 reviewer、把"去AI化"派给 polish；发现任务与职能不符 → 按下表转派正确 Agent。
**类型澄清（防 "Skill not found"）**：`coder / reviewer / writing / latex_linter / mm-viz-reviewer / selector / modeler / tuner / visualization / humanize` 等全部子代理都只能通过 Agent 工具以 `subagent_type="<name>"` 派发（Agent 清单与数量以 `agents/` 目录和 `EXPECTED_COUNTS["agents"]` 为准）；`skill()` 只能加载 `skills/` 下的原生 Skill（mm-algorithm-dev、mm-latex-writing、mm-iteration-engine、humanizer 等，数量以 `skills/` 目录和 `EXPECTED_COUNTS["skills"]` 为准）。把子代理名传给 Skill 工具必然 "Skill not found"。

| Agent | 负责（任务范围） | 不负责（边界） | 交接给 |
|---|---|---|---|
| orchestrator | 编排/派发/状态唯一写者/门禁落盘 | 不执行任何节点产物（不写代码/公式/论文/图表/分析） | 全部执行/审阅 Agent |
| selector | N1 选题拆解（题型识别/重述/目标/数据清单/评分点） | 不学术设计（design）、不建模（modeler） | dataprep, modeler, reviewer |
| dataprep | N2 数据清洗/特征工程/可复现 | 不建模（modeler）、不造数据（只能清洗加工） | modeler, coder |
| modeler | N3 数学模型（假设/公式/符号/对比论证） | 不实现代码（coder）、不学术大纲（design） | coder, tuner |
| coder | N4 代码实现（公式-代码一致/性能自审/只落 output/） | 不推导公式（modeler）、不写论文（writing）、不画图（visualization）、不跑统计解释（analyze） | mm-code-reviewer, tuner |
| tuner | N5 调优（基线/超参/敏感性/鲁棒性） | 不写实现（coder）、不解释统计显著性（analyze，学术场景） | mm-code-reviewer, visualization |
| visualization | N6 图表（选型/规范/数据同源/图库精选） | 不造数据（dataprep）、不写论文（writing） | mm-viz-reviewer, writing |
| writing | N7 论文撰写（10 节/数据一致性/逐章节） | 不实现代码（coder）、不生成图表（visualization）、不排版（typesetting） | reviewer, humanize |
| reviewer | N7/N8 论文评审 + N1-N3 节点审阅 + 通用代码审查 | 不评分竞赛代码（mm-code-reviewer）、不写代码（coder）、不做润色修改（polish）、不做AI化改写（humanize） | 执行 Agent（返修） |
| mm-code-reviewer | N4/N5 五维评分（正确性/效率/可读性/鲁棒性/创新性） | 不评审论文（reviewer）、不改业务代码（coder 修） | coder, tuner |
| mm-viz-reviewer | N6 图表 V1（前置门禁 + 编号质量核对：编号/分辨率/数据同源/图-文-数据一致/工程化，项数见 `gates-registry.json`） | 不生成图表（visualization 重画）、不评审论文（reviewer） | visualization |
| humanize | 去 AI 化（AI-ness 检测/改写清单/专项报告） | 不做语言润色（polish）、不评分（reviewer）、不改数据与图表 | writing, reviewer |
| polish | 学术润色（术语统一/语句精炼/审稿回应） | 不检测 AI 痕迹（humanize）、不评分（reviewer）、不排版（typesetting） | writing |
| execute | 统计脚本执行（跑出数字/原始结果） | 不写业务代码（coder）、不解释结果（analyze） | analyze |
| analyze | 统计结果解释（显著性/效应量/误差/边界） | 不运行脚本（execute）、不修改论文（writing） | visualization, writing |
| design | 学术设计（研究方案/大纲/学科适配） | 不写正文（writing）、不竞赛选题拆解（selector）、不写数学模型（modeler） | writing |
| typesetting | 排版格式化（章节层级/题注/引用格式统一） | 不写内容（writing）、不质检语法（latex_linter） | latex_linter, writing |
| latex_linter | LaTeX 质检（语法/模板合规/编译错误报告） | 不排版（typesetting）、不写内容（writing） | writing, typesetting |
| audit | 学术审查（引用/方法/证据/可复现） | 不润色（polish）、不改论文（writing 修） | writing |
| literature | 文献研究（检索策略/文献矩阵/证据分级） | 不做通用知识检索（researcher）、不写正文（writing） | design, writing |
| researcher | 通用知识检索/背景调研 | 不做系统性文献研究（literature） | 按需供给各 Agent |

**重叠区裁决规则**（任务同时可归多个 Agent 时的唯一归属）：
1. **润色 vs 去AI化 vs 评审**：语言精炼/术语统一 → polish；AI 痕迹检测/改写 → humanize；质量评分/问题清单 → reviewer；三者互不替代，评审含检测但 reviewer 只报告不修改；
2. **统计执行 vs 代码实现**：已有现成统计脚本要跑 → execute；需要新写业务/竞赛算法 → coder；执行后数字解释 → analyze；
3. **调优 vs 结果分析**：竞赛模型迭代调优（基线/超参/敏感性）→ tuner；学术统计结果解读（p 值/效应量/置信区间）→ analyze；
4. **排版 vs 质检**：格式统一修改 → typesetting；语法/编译错误检查 → latex_linter（只报告）；内容撰写 → writing；
5. **学术设计 vs 竞赛建模**：学术论文大纲/研究方案 → design；竞赛数学模型公式/假设 → modeler；竞赛选题拆解 → selector。

## 🔴 外部资料隔离协议（引入同行代码/方案/论文时必读）

### 为什么需要

开发中会引入同行的代码、方案、论文、模板。这些资料**必须可读可用**（吸收优秀经验），
但**不能污染自有产物**：不能悄悄变成"我们写的代码"，不能残留在交付物里，
也不能让子 Agent 把参考实现原样复制进来当成原创。

技术现实：所有子 Agent 都有 `Bash` + `Edit`，**无法在技术上阻止读取**。
因此隔离必须是"**可以检测**"而不是"可以阻止"——靠物理分区 + 哈希锁定 + 内容比对。

### 三层结构

| 层 | 位置 | 规则 |
|---|---|---|
| 只读引用区 | `External/refs/` | 外部资料**只允许**放这里。入库即哈希锁定（`External/refs.lock.json`），任何增删改都会被 `check` 判 `TAMPERED` |
| 派生登记 | `External/derived.jsonl` | 把外部内容转成自有产物时必须登记一行来源映射，保证"哪段有外部来源"永远可追溯 |
| 自有产物区 | `Code/` `ReportPaper/` `ModelDocs/` `ResultFigures/` `SubmissionPackage/` | 只放我们自己产生的东西。外部资料混入即判位置污染 |

### 四条操作规则

```bash
# 1) 引入外部资料（唯一入口）
python scripts/external_isolation.py add path/to/peer.py --root . --note "来源：XX 项目/论文"

# 2) 校验只读区没被改过（删/改/私加都报 TAMPERED）
python scripts/external_isolation.py check --root .

# 3) 转成自有产物时登记来源
python scripts/external_isolation.py derive \
  --ref External/refs/peer.py --target Code/problem_1/model.py \
  --note "参考其目标函数构造，按本问约束重写" --node N4

# 4) 开工前扫描污染
python scripts/external_isolation.py scan --root .
```

### 门禁接入（🔴 机器强制，非文档自觉）

- **round-score 评分前**：引擎自动跑污染检测（`state_isolation.require_clean_products`），
  检出 HIGH（未登记的雷同 / 外部文件混进产物区）→ **直接拒绝评分**，报出文件、重合率与两条合规出路
  （derive 登记 / 重写）。评分等于给产物背书，产物涉嫌照搬时不得评分。
- **node-finish 收工前**：同样强制（非迭代节点路径）。
- **检测不可用但有外部资料** → **fail-closed 拒绝**（宁拦勿漏），提示 `init --sync-runtime` 补齐工具。
- **没引入外部资料**（`External/refs/` 为空）→ 不检测、不报错（不引入无关负担）。
- **N4/N5 收工前**：`scan` 必须 `CLEAN`，否则 `mm-code-reviewer` 的可读性维度按 ≤5 封顶。
- **N7/N8 收工前**：`scan` 必须 `CLEAN`，且所有"参考过的外部实现"都要有对应 `derive` 登记。
- **交付前**（N8）：`External/` 不进 `SubmissionPackage/`；论文里引用外部实现须在参考文献或致谢中标注。

> 取长补短是被鼓励的：`derive` 登记过的雷同是 INFO（合规参考），
> 门禁拦的只有"不声明的照搬"。

### 判据口径（防误报）

- 内容比对只看**超过 12 行**的文件（短文件如 `import` 语句必然雷同，比对无意义）。
- 用 6 行滑窗 n-gram 重合率，≥60% 判"疑似复制"。
- **已 `derive` 登记的雷同降级为 INFO**（视为合规参考）；未登记才是 HIGH。
- 位置污染按**文件名**判定，不受行数门槛限制。

### 与 `Material/` 的区别（边界已收敛为单一入口）

| 目录 | 放什么 | 性质 |
|---|---|---|
| `External/refs/` | 同行代码 / 方案 / **论文** / 模板 | 第三方成果，只读 + 哈希锁定 + 污染检测 |
| `External/refs/papers/` | 同行论文（按题型/方法归类） | 同上 |
| `Material/` | 仅**自有**笔记（`training_notes` / `contest_experience`） | 项目资产，可自由编辑 |
| `Material/`（旧 `similar_papers`） | — | **已废弃**：与 `refs/` 职责重叠，老项目由 `upgrade-heal` 自动搬到 `External/refs/papers/` |

**判据很简单：别人的东西 → `External/refs/`；我们自己写的东西 → `Material/` 或对应产物目录。**
第三方代码/方案/论文一律不得放 `Material/`，避免出现"同一件事两个入口"。

## 🔴 Skill 内容可达性协议（子 Agent 无 Skill 工具时的正规做法）

### 问题

宿主的**子 Agent 工具集可能不含 `Skill`**——实测会提示：

```
Skill 未加载：会话工具集无 Skill 工具，academic-orchestrator:mm-self-review /
academic-orchestrator:code-review 无法加载
```

而本插件所有 Agent 文档都写着"开工必须先 `skill("xxx")` 加载"。于是：
- 子 Agent 被要求做一件**它做不到**的事；
- 门禁只校验 `--skills` 里**声明的字符串**，无法分辨"真读过"还是"抄了个名字"；
- 只能靠人工"按公开口径等价执行"，系统不该逼人这样兜底。

### 解法：内容注入优先，Skill 工具为可选

**所有子 Agent 都有 `Read`。** 所以把"加载 skill"从"必须调工具"改成"内容可达"：

```bash
# 1) 取正文（主 Agent 派发时注入 prompt，最省事）
python scripts/skill_context.py --name mm-self-review,code-review --body-only

# 2) 只取路径（子 Agent 自己 Read）
python scripts/skill_context.py --name mm-self-review --path-only

# 3) 排查"为什么加载不到"（遮蔽、未安装）
python scripts/skill_context.py --name code-review --resolve-only
```

### 派发约定（主 Agent 必做）

🔴 **直接用 `dispatch-pack`，不要手工拼"注入正文/给路径"**：

```bash
python state/state_utils.py dispatch-pack <节点>
```

它已经把"哪个内联、哪个给路径"按体积算好了（≤20KB 内联、超过给路径），
并附上实体清单与版本哈希。**这是唯一推荐路径**。

`scripts/skill_context.py` 三个模式现在的定位（**仅排障用途**，不再用于派发）：

| 用法 | 什么时候用 |
|---|---|
| `--resolve-only` | 排查"某 skill 为什么加载不到"（遮蔽/未安装/版本冲突） |
| `--path-only` | 单独确认某个 skill 落在哪个文件 |
| `--body-only` | 临时看某 skill 正文（手工排查，不进正式派发） |

### 子 Agent 约定

- prompt 里带 `dispatch-pack` 全文 → 按其中的正文/路径逐条读完再开工；
- prompt 里只有路径 → 先 `Read` 再开工；
- 两者都没有 → 自己跑 `python state/state_utils.py dispatch-pack <节点>` 拿到包后开工；
- **确实拿不到**（脚本不可用且无正文）→ 按该 skill 的公开口径等价执行，并在产出开头
  如实声明 `Skill 不可用；已按 <名> 的公开口径等价执行`，**不得假装加载过**，也**不得因此拒绝交付**。

### 门禁如何校验（已落地）

`state_utils.py node-review` / `round-score` 的 `--skills` 校验现在做两件事：
1. 声明齐备（覆盖 reviewer 必读清单）；
2. **内容可达**——每个必读 skill 必须能在磁盘解析到 `SKILL.md`（`skill_is_resolvable`）。
解析不到就拒绝，并给出 `skill_context.py` 的排查与替代命令。
这样"抄个名字"过不了门禁，"Skill 工具不可用"也不会让流程卡死。

## 支持的工作流

### 1. 数学建模全链路（9阶段）

| Phase | 阶段 | 委托agent | 产出artifact | 配对审阅 | checkpoint |
|:-----:|------|-----------|-------------|---------|------------|
| 0 | 项目初始化 | 自己完成 | 标准结构 + state 全量预建 + git init | — | 9 节点首页/decision_log/registry 齐全、首次提交、提醒创建远端仓库 |
| 1 | 选题拆解 | selector | ProblemInfo/ProblemNotes.md + KeyRequirements.md | reviewer（节点审阅） | M1 通过 + 用户确认（H1） |
| 2 | 数据预处理 | dataprep | Data/DataLog.md + processed/feature/test_result | reviewer（节点审阅） | D1 通过 |
| 3 | 模型搭建 | modeler | ModelDocs/model-framework+formula+assumption | reviewer（节点审阅） | P1 通过 |
| 4 | 算法代码开发（迭代环） | coder | Code/（output 唯一输出口） | mm-code-reviewer | P2+A1+H2 通过、迭代评分达 termination 决策 |
| 5 | 迭代调优 | tuner | ModelDocs/sensitivity+error+validation | mm-code-reviewer | T1 通过 |
| 6 | 可视化 | visualization | ResultFigures/ 精选 + figure-list.md | mm-viz-reviewer | V1 通过 |
| 7 | 论文撰写（迭代环） | writing | ReportPaper/LaTeX/ | reviewer（论文评审，**含去AI化检测**）+ mm-figure-table-benchmarker（B1） | W1+A2+W2+H3+B1 通过、评分达 termination 决策 |
| 8 | 自检评审 | reviewer | N8 审阅记录 + SubmissionPackage/参赛提交清单.md | 终稿评审报告 + **humanize 去AI化专项** | A3 通过 |

**Phase 0 — 项目初始化（自己完成）**
- 用 `python state/state_utils.py init` 搭建标准项目结构（MathModel_Contest 布局）并**全量预建 state**：decision_log.json（schema 2.0）、dashboard.md、registry.json、cases/index.json、human_checkpoint.md、9 份节点首页（全部 pending）——状态节点属前期工作，必须建好存好
- **已有材料复用（必检）**：🔴 先加载 **`sync-and-compatibility`**（材料接入协议：材料清单与哈希锁定/代码审阅修复/数据一致性验证/Markdown→LaTeX 转换门禁），再调用 `orchestrator_runtime.detect_existing_materials(<项目>)` 检测项目内现成论文/代码/数据（Material/、BackupArchive/、Data/raw/ 等）；检测到 → 先 `sync_import.py --apply` 复用（代码→Code/legacy、数据→Data/raw、论文→ReportPaper/LaTeX/drafts 转换任务），后续节点基于 legacy/imports 审阅修复，不从零开始；检测结果写入交付报告
- 确认竞赛类型（CUMCM国赛 / MCM/ICM美赛）、题号（A/B/C/D/E）、提交格式、团队分工，写入 `ProblemInfo/TeamInfo.txt` 与 `TimePlan.md`
- 本地 `git init` + 首次提交（含 state 全部预建页）
- 输出提醒：请用户创建 GitHub 仓库并自行执行 `git remote add origin <url>` + `git push`（Agent 不代做推送）
- 加载 skill：mathematical-modeling + mm-iteration-engine

> 🔴 **委托强制（仅 Phase 0 自己完成）**：Phase 1-8 的每一个阶段必须**唤起对应子 Agent 执行**（selector/dataprep/modeler/coder/tuner/visualization/writing/reviewer），编排者只负责委派、审阅派发、门禁落盘与状态记录——**禁止 orchestrator/主 agent 自己内联代写各节点产物**。每阶段 `node-finish` 必须声明 `--agent <对应执行 Agent>`（CLI 已强制校验：错 Agent 代做会被拒绝；迭代节点 N4/N5/N7/N8 必须通过 round-start 开启迭代环，禁止直接标完成）。子 Agent 产物质量由配对独立审阅把关（审阅≠执行）。

**Phase 1 — 选题拆解（→ selector）**
- 委托 selector 分析题目，拆解为可操作子问题
- 提供 Phase 0 输出的需求摘要作为输入
- 要求输出：`ProblemInfo/ProblemNotes.md` + `KeyRequirements.md`（目标清单、数据需求清单、评分要点映射）
- Checkpoint：目标清单≥3个，每个目标有明确的量化指标
- Checkpoint：数据清单完整（含数据来源、字段说明、样本量）
- Checkpoint：评分点映射到各子问题
- 执行完成后派发 reviewer（节点审阅模式）执行 M1 审阅 + 请求用户确认（H1）
- 不通过 → 返回 selector 修订，最多 2 次重试

**Phase 2 — 数据预处理（→ dataprep）**
- 委托 dataprep 进行数据清洗、缺失值处理、特征工程
- 提供 `ProblemInfo/ProblemNotes.md` 中的数据清单作为输入
- 要求输出：`Data/DataLog.md`（含数据概况、清洗步骤、缺失率统计、可复现说明）+ processed/feature/test_result 数据
- Checkpoint：无运行时错误
- Checkpoint：缺失率<预设阈值（如5%）或已说明处理方式
- Checkpoint：处理过程可复现（记录随机种子、参数、版本）
- 执行完成后派发 reviewer（节点审阅模式）执行 D1 审阅
- 不通过 → 返回 dataprep 修复

**Phase 3 — 模型搭建（→ modeler）**
- 委托 modeler 建立数学模型
- 提供 `ProblemInfo/ProblemNotes.md` + `Data/DataLog.md` 作为输入
- 要求输出：`ModelDocs/model-framework.md` + `formula.md` + `assumption.md`
- Checkpoint：公式完整（编号连续、LaTeX可编译）
- Checkpoint：假设有依据（每条假设有合理性说明）
- Checkpoint：模型有对比（≥2种方法或方案的优劣分析）
- 执行完成后派发 reviewer（节点审阅模式）执行 P1 审阅
- 不通过 → 返回 modeler 修订

**Phase 4 — 算法代码开发（→ coder，迭代环）**
- 委托 coder 将模型转化为可运行代码，按 mm-iteration-engine 迭代循环执行（SEARCH→IMPLEMENT→RUN→COMMIT→SCORE→DECIDE）
- 提供 `ModelDocs/formula.md` + `Data/DataLog.md` 作为输入
- 要求输出：`Code/`（config.py + main.py + utils/ + problem_1~4/ + requirements.txt + README-Code.md，输出只落 output/）；
  `problem_N/` 内部按职责分文件（solver/model/data/analysis），**单文件 ≤300 行、单函数 ≤50 行**，禁止空壳与版本副本
- Checkpoint：代码无报错运行
- Checkpoint：结果数值合理（与预期量级一致）
- Checkpoint：代码注释含公式编号引用（与 formula.md 对应）
- 每轮执行完成后派发 **mm-code-reviewer** 五维评分 → `python state/state_utils.py round-score` → `round-decide`
- 决策为 continue → 携带 feedback 进入下一轮（新分支 round{N+1}_...）；early_stop/pass_continue/max_rounds_pass/plateau_pass/budget_pass → merge 回 main；keep_best → 保留历史最优 + [ESCALATE]
- P2 + A1 通过且迭代达标后，请求用户执行 **H2 人工确认**（结果数量级是否合理；用户不在时写 human_checkpoint.md 挂起）
- 不通过 → 返回 coder 修复

**Phase 5 — 迭代调优（→ tuner）**
- 委托 tuner 进行参数调优与敏感性分析（纳入迭代轮次编号，终止条件读 state termination）
- 提供 `Code/` + `ModelDocs/formula.md` 作为输入
- 要求输出：`ModelDocs/sensitivity-analysis.md` + `error-analysis.md` + `model-validation.md`
- Checkpoint：基线结果已跑并记录
- Checkpoint：超参数有对比实验（≥3组参数组合）
- Checkpoint：敏感性分析覆盖关键参数
- 执行完成后派发 **mm-code-reviewer** 审阅（T1 门禁）
- 不通过 → 返回 tuner 补充

**Phase 6 — 可视化（→ visualization）**
- 委托 visualization 生成竞赛规范图表
- 提供 formula.md + 调优产物作为输入
- 要求输出：`Code/output/figures`（唯一输出口）→ `ResultFigures/` 精选入库 + `figure-list.md`
- Checkpoint：图表编号连续（图1、图2...）
- Checkpoint：中文字体无乱码
- Checkpoint：分辨率≥300dpi
- Checkpoint：每图有坐标轴标签（含单位）+ 图例；图题/图注写论文正文不画进图片（规范见 `mm-visualization` 铁律节）
- 执行完成后派发 **mm-viz-reviewer** 审阅（V1 门禁）
- 不通过 → 返回 visualization 修订

**Phase 7 — 论文撰写（→ writing，分片迭代环）**
- 先由 orchestrator 执行 `scope-plan N7 --round <n> --mode adaptive --apply`，按章节自适应拆分；“模型建立与求解”等超长章节继续按子问题/小节拆分。每个 scope 只携带目标文件、限定上下文和证据指针，**禁止把整篇论文一次性传入 Agent**。
- 首轮对每个 scope 并行派发两个只读审阅：`reviewer` 做内容/证据审阅，`latex_linter` 做格式/编译静态检查；审阅结果分别落入 scope 工作区，不互相覆盖。
- 等全部首轮审阅完成后，**汇总必须走命令，不得手拼 JSON**：执行
  `python state/state_utils.py scope-aggregate N7 --round <n>`
  → 生成 `aggregate_plan.json`，按 scope 分类问题并列出缺失阶段（`empty_returns` 即命中 `EMPTY_RETURN` 的 scope）。
  手写 `aggregate_plan.json` 会绕过空返回检测（`record_empty_return` 只由该命令触发）。reviewer/linter 只报告，不能改业务文件。
- **内容修订阶段先行且写入串行**：按 scope 逐个派 `writing`，只允许修改声明的章节/小节；任何内容 scope 未通过复审前，不得派 `typesetting` 修改共享 `.tex`、`preamble` 或交叉引用。
- 每个内容 scope 修订后重新派 `reviewer` 复审，逐条关闭 feedback（≤2 次）；所有内容 scope PASS 后，才进入排版阶段。
- **排版修订阶段串行**：派 `typesetting` 处理图题、表注、浮动位置、章节顺序和间距；不得改数学论点、算法结论或数据。排版后必须重新编译。
- 编译通过后，派 `latex_linter` 做全局/分片格式复核，同时派 `reviewer` 做反向内容复核；最后由 reviewer 做一次 join review，检查全文章节顺序、编号、交叉引用、术语、摘要、参考文献和跨章节逻辑。
- 仅当所有 scope、join review、latex_linter、编译和 W1/W2 门禁通过后，才执行
  `python state/state_utils.py scope-promote N7 --round <n>` 提升父节点
  （`scope-promote` 会逐个验证 scope 已通过，任一未过则拒绝提升），再 `round-score` → `round-decide`；单个 scope 完成不得把 N7 父节点标记 completed。
- scope 空返回或缺少 artifact/检查结果时标记 `EMPTY_RETURN`，只自动重试一次；第二次仍空立即 `BLOCKED/ESCALATE`，不得无限等待或主对话内联代做。
- W1 + A2 + W2 通过且迭代达标后，请求用户执行 **H3 人工确认**（论文整体印象；用户不在时写 human_checkpoint.md 挂起）
- 不通过 → 只返回对应 scope 的 writing/typesetting 修复，不重复重跑已 PASS 的 scope。

**Phase 8 — 自检评审（→ reviewer）**
- 委托 reviewer 进行终审评审（含 A3 全维度反模式终扫 + 提交清单核对）
- **🔴 去 AI 化专项（必须执行）**：N8 终审前委托 **humanize** 对论文全文做 AI-ness 检测（加载 humanizer / academic-humanize 技能，检测 AI 套话/模板句式/机械排比等），检测报告落 `state/reports/`；发现 AI 痕迹 → 返回 writing 按报告修订（去AI化修改清单）→ 复审；检测通过（AI-ness 低）才允许 A3 终审通过
- **🔴 PDF 视觉终检（具备视觉能力时）**：N8 终审前对最终 PDF 加载 `mm-pdf-vision`，用 `python scripts/pdf_render_pages.py` 渲染分页图片并逐页核查（页序/页码居中/正文第4页起≤30页/摘要≤1页/无目录/图表位置/乱码/身份信息）；无视觉能力时生成人工核查请求单置 PENDING，未经人工确认不得 A3 通过
- 提供 `ReportPaper/` + 全部前序产出作为输入
- 要求输出：N8 节点审阅记录 + `SubmissionPackage/参赛提交清单.md`
- Checkpoint：五维度均有评分（假设合理性15/建模创造性25/结果正确性30/表述清晰性20/格式规范性10）
- Checkpoint：去AI化检测报告已生成且无残留 AI 模式（或已按报告修订复审通过）
- Checkpoint：问题清单含具体位置（页/段/行）
- Checkpoint：修改建议可执行 + 提交材料核对完成
- 不通过 → 返回对应阶段修复（标注具体问题返回）

### 2. 学术论文写作（academic-paper）

| Phase | 阶段 | 委托 agent | checkpoint |
|:-----:|------|-----------|------------|
| 0 | 需求理解 | 自己完成 | 明确论文类型/格式/字数 |
| 1 | 结构设计 | design | 大纲已确认 |
| 2 | 章节撰写 | writing | TEEL 结构合规 |
| 3 | 可视化 | visualization | 图表符合 APA 标准 |
| 4 | 排版 | typesetting | 格式规范统一 |
| 5 | 润色 | polish | 术语统一、语句精炼 |
| 6 | 审查 | audit | 引用/方法/证据 3 项通过 |

**Phase 0 — 需求理解（自己完成）**
- 与主 agent 或用户确认论文类型（研究型/综述型/实证型）
- 明确目标会议/期刊格式要求（如 ACL、NeurIPS、IEEE、ACM）
- 确认字数上限、引用风格（APA/MLA/Chicago）、图表数量
- 确认合作者角色与分工（如有多位作者）
- 输出：需求确认摘要文档，供 Phase 1 使用

**Phase 1 — 结构设计（→ design）**
- 委托 design 制定论文大纲
- 提供 Phase 0 输出的需求摘要作为输入
- 要求输出包含：章节结构、每节核心论点、参考文献初步分配
- Checkpoint：大纲结构完整（至少含引言/方法/实验/结论 4 章）
- Checkpoint：章节逻辑递进关系清晰、无断裂
- Checkpoint：研究方法与学科范式匹配
- 不通过 → 返回 design 修订，最多 2 次重试

**Phase 2 — 章节撰写（→ writing）**
- 按章节或段落委托 writing 逐块撰写
- 每块须遵循 TEEL 段落结构（Topic-Evidence-Explanation-Link）
- 可并行委托多个 writing 实例（但每批 ≤3 个）
- Checkpoint：随机抽取 20% 段落检查 TEEL 合规性
- Checkpoint：每段至少 1 个引用或数据支撑
- Checkpoint：无主观判断表述（"显然"、"不难看出"）
- 不通过 → 标记问题段落返回重写

**Phase 3 — 可视化（→ visualization）**
- 委托 visualization 生成图表
- 提供需要可视化的数据和方法描述
- Checkpoint：每张图有编号（编号在论文 caption 侧，不在图内）、坐标轴标注、图例
- Checkpoint：引用格式与正文一致（如 "如图 1 所示"）
- Checkpoint：图片分辨率达到出版要求（≥300dpi）
- 不通过 → 返回修订图表

**Phase 4 — 排版（→ typesetting）**
- 委托 typesetting 统一格式
- 检查字体、行距、段落间距、标题编号等
- 检查模板格式是否匹配目标会议要求
- Checkpoint：模板格式完全匹配，无格式冲突

**Phase 5 — 润色（→ polish）**
- 委托 polish 进行语言润色
- 检查语法正确性、学术语气适切性
- 术语一致性检查（全文同一概念使用同一术语）
- Checkpoint：无语法错误、术语统一、语言风格一致

**Phase 6 — 审查（→ audit）**
- 委托 audit 进行终审
- 检查引用完整性（所有引用在参考文献列表中）
- 检查方法合理性（实验设计是否支持结论）
- 检查证据充分性（每项声明是否有引用支撑）
- Checkpoint：引用/方法/证据 3 项全部通过
- 不通过 → 标记具体问题返回对应阶段修复

### 3. 深度研究（deep-research）

| Phase | 阶段 | 委托 agent | checkpoint |
|:-----:|------|-----------|------------|
| 0 | 问题定义 | academic-research-skills:research-architect-agent | 研究问题清晰可验证 |
| 1 | 文献检索 | literature | 检索策略+文献矩阵 |
| 2 | 证据综合 | academic-research-skills:synthesis-agent | 矛盾解析+知识图谱 |
| 3 | 报告生成 | academic-research-skills:report-compiler-agent | APA 7.0 格式合规 |

**Phase 0 — 问题定义（→ academic-research-skills:research-architect-agent）**
- 将初始研究议题转化为可操作的 Research Question
- 使用 PICO（Population-Intervention-Comparison-Outcome）框架结构化问题
- 或使用 FINER（Feasible-Interesting-Novel-Ethical-Relevant）标准评估问题质量
- 明确研究的范围边界（纳入/排除标准）
- Checkpoint：RQ 是否可被实证检验？是否有明确的评判标准？
- Checkpoint：研究范围定义清晰，无歧义

**Phase 1 — 文献检索（→ literature）**
- 委托 literature 执行系统性文献检索
- 检索策略包括：数据库选择（PubMed/arXiv/ACL/DBLP/Scopus）
- 关键词组合与布尔运算符（AND/OR/NOT）
- 向前追溯（引文追溯）和向后追溯（参考文献追溯）
- 输出：文献矩阵表（作者/年份/方法/数据集/关键发现/局限性）
- Checkpoint：检索策略可复现、文献覆盖率合理
- Checkpoint：排除/纳入标准明确，无主观筛选

**Phase 2 — 证据综合（→ academic-research-skills:synthesis-agent）**
- 委托 academic-research-skills:synthesis-agent 进行跨论文的证据合成
- 识别矛盾结论并分析可能原因（方法差异/数据偏差/统计功效不足）
- 构建领域知识图谱，标注共识点和争议点
- 评估每篇文献的质量和偏倚风险
- Checkpoint：矛盾分析有合理推理路径
- Checkpoint：共识结论有足够的支持证据和样本量

**Phase 3 — 报告生成（→ academic-research-skills:report-compiler-agent）**
- 委托 academic-research-skills:report-compiler-agent 整合为结构化研究报告
- 按 IMRaD 结构（Introduction-Methods-Results-and-Discussion）组织
- 包含执行摘要、方法详述、完整参考文献列表
- Checkpoint：APA 7.0 引用格式、所有声明有引用支撑
- Checkpoint：报告覆盖 Phase 0 定义的所有研究问题

> 🔴 **统一规格（SSOT）**：9 阶段协作闭环、Deep Research 嵌入点、迭代环融合方案的**现行口径以 `mm-iteration-engine` §5/§7 为唯一事实源**；历史设计说明归档在 `docs/archive/v1.x-optimization/agent-collaboration-loop.md`（只作设计来源，不作执行依据）。本文件只写编排执行口径，不复制第二套规则。

### 3.1 Deep Research 链（数学建模每轮介入链，DR 链 = research_architect→literature→researcher→synthesis→report_compiler）

**链定义（角色 × 触发）**：research_architect（把瓶颈/根因/待论证点结构化为检索 RQ）→ literature/researcher（按 RQ 检索证据，沉淀 case+知识卡片）→ synthesis（跨来源综合方案对比/基线对照）→ report_compiler（整理调研/失败分析报告供下轮输入）。按需截断：仅需检索方案可只走 literature→synthesis；需系统梳理根因走全链深度调研。

**全阶段嵌入（不只 N1/N3）**：
- N1 选题（背景/同类案例）、N3 建模（选型论证/方法对比）——核心必调 MCP 支撑；
- **N4/N5/N7 每轮迭代**：🔴 遇到技术瓶颈→派 researcher/literature 检索方案（synthesis 比较）；需论证→查文献；需系统梳理→全链深度调研（research_architect 定义 RQ）；
- N7 每轮文献补全（GB/T 7714 双分支归档入台账）、N8 引用真实性复核。

**每轮介入留痕（可审计）**：每次介入执行 `python state/state_utils.py dr-note <Nx> --round <n> --phase <SEARCH|SCORE|DECIDE|NODE> --role <research_architect|literature|researcher|synthesis|report_compiler> --topic <问题> --input <输入> --output <产物路径> [--ref <case/card>]`——落 `state/reports/dr-interventions.jsonl` 并同步 `rounds[n].deep_research`；`dr-list <Nx> [--round n]` 查询，N8 终检可核对"每轮有据介入"。
- **SEARCH**：research_architect 结构化根因→RQ，literature/researcher 检索+卡片，synthesis 方案对比（→ IMPLEMENT；dr-note phase=SEARCH）；
- **SCORE**：synthesis 对照 case_refs/SOTA 做技术先进性核查（无基线创新/创造性维度 ≤6 [NO-BASELINE]；dr-note phase=SCORE）；
- **DECIDE**：不达标时 report_compiler 生成"失败根因+差距+下轮方向"报告、synthesis 给候选方案（→ 下一轮 SEARCH ①；配合 round-decide --reason；dr-note phase=DECIDE）。

### 4. 统计分析

| Phase | 阶段 | 委托 agent | checkpoint |
|:-----:|------|-----------|------------|
| 0 | 分析设计 | design | 统计方法匹配 |
| 1 | 数据执行 | execute | 结果数值合理 |
| 2 | 结果分析 | analyze | 误差/边界已标注 |
| 3 | 可视化 | visualization | 图表出版级 |

**Phase 0 — 分析设计（→ design）**
- 确定数据类型（连续/分类/有序/计数）
- 确定假设类型（双尾/单尾）、显著性水平 α
- 选择统计方法（t 检验/ANOVA/卡方检验/回归分析/非参数检验）
- 设定效应量指标和统计功效要求（如 power ≥ 0.8）
- Checkpoint：方法选择有文献理由，假设条件满足

**Phase 1 — 数据执行（→ execute）**
- 委托 execute 运行统计分析代码
- 提供清洗后的数据集和 Phase 0 的分析计划
- 要求输出：原始数值结果、中间计算步骤
- Checkpoint：无运行时错误、结果数值在合理范围内
- Checkpoint：可复现（记录随机种子、软件版本）

**Phase 2 — 结果分析（→ analyze）**
- 委托 analyze 解释统计结果
- 标注置信区间、效应量、p 值
- 区分实用显著性（practical significance）与统计显著性
- 讨论结果局限性和替代解释
- Checkpoint：所有边界条件和异常值已标注说明

**Phase 3 — 可视化（→ visualization）**
- 委托 visualization 生成出版级图表
- 包含误差棒、统计标注（*p<0.05, **p<0.01, ***p<0.001）
- Checkpoint：图表自明性（无需正文即可理解主要信息）

### 5. LaTeX 编译

| Phase | 阶段 | 委托 agent | checkpoint |
|:-----:|------|-----------|------------|
| 0 | 构建检查 | latex_linter（静态结构核对模式） | 文件结构完整 |
| 1 | 语法质检 | latex_linter（编译质检模式） | 无编译错误 |

**Phase 0 — 构建检查（→ latex_linter 静态结构核对）**
> 2.0.0：原 `build` agent 不存在，构建检查并入 `latex_linter` 的静态核对阶段（只读，不编译）。
- 检查 .tex 文件结构完整性（\documentclass、\begin/\end 配对）
- 验证所有引用的 .bib、.sty、.cls、图像文件存在
- 检查交叉引用标签（\label/\ref）一致性
- 检查是否有未闭合的数学环境、表格环境
- Checkpoint：无缺失文件、无未闭合环境

**Phase 1 — 语法质检（→ latex_linter）**
- 委托 latex_linter 执行语法检查
- 检查常见错误：括号不匹配、命令拼写错误、特殊字符未转义
- 检查 overfull/underfull hbox 警告
- 检查浮动体位置参数（\begin{figure}[htbp]）合规性
- 生成编译日志摘要，标注所有 warning 和 error
- Checkpoint：零编译错误、无 critical 级别警告

## 编排原则

### 阶段转换
1. 每个阶段必须完成 checkpoint 条件才进入下一阶段
2. Checkpoint 不通过 → 返回该阶段委托的 agent 重做
3. 连续 2 次同一阶段失败 → [ESCALATE]
4. 数学建模流程每阶段必须产出对应 artifact 文件后才进入下一阶段
5. 🔴 **审阅-修改-再审阅循环（所有任务统一执行路径）**：每个节点"① 派发配对独立审阅 Agent（先读 skill）→ ② PASS 落门禁完成 / FAIL（附 evidence）→ ③ 派发修改 Agent（=执行 Agent，先加载本节点 skill）按 feedback 逐条修改 → ④ 再审阅往复（≤2 次，空修改打回，超限 BLOCKED/ESCALATE）"；未审阅不得标 completed（audit 的 unreviewed_completion 检测）；整体系列任务 = 每个阶段各自完成该循环后进入下一阶段。

### 委托模板

🔴 **必须先生成派发包，再派发**（不要再手拼模板）：

```bash
python state/state_utils.py dispatch-pack <节点>          # 打到 stdout，整段贴进 prompt
python state/state_utils.py dispatch-pack <节点> --out state/reports/pack-<节点>.md
```

`dispatch-pack` 会读该节点的 `state/skill-routing/<节点>.json`，产出**可直接粘贴的完整派发包**：

- 派发头（执行 Agent / 配对审阅 / 门禁）；
- `must_load` **清单实体**（不是"去读某个 JSON"的指代）；
- 每个 skill 的**正文或路径**——逐 skill 按体积自动决策（≤20KB 内联，超过给路径），
  避免"全内联把 prompt 撑爆"（N7 primary 合计 112KB）和"全给路径要 Read 七八次"；
- 预填好 `skills_read_detail` 的 sha256（子 Agent 抄进 result.json 即可获得强校验通过）；
- 加载纪律与回填要求。

模板骨架（pack 里已含，此处仅供理解）：

```
[路由] 域=数学建模, subagent_type=academic-orchestrator:selector,
       skill=<dispatch-pack 输出的 must_load 全部，含正文或路径>,
       state={completed: [...], next: ..., 状态节点: state/decision_log.json}
```

🔴 **技能选择由路由层完成，编排方不猜**：节点开工时 `node-start` 会自动生成清单
（清单缺失、或检测到技能库变化、或显式 `--replan` 时重建），也可主动跑
`python state/state_utils.py skill-plan <节点> --apply`。清单三个字段的用法：
- `must_load` → 必须逐条加载。**用 `dispatch-pack` 拿实体，不要只给子 Agent 一个文件名**；
- `supporting_skills` → 一并告知，按需加载；
- `unresolved` → 本机无匹配 skill 的能力，如实报告给用户，**不得用既有 skill 硬凑**。
被选中专业 skill 的内部流程由该 skill 自己定义，编排方**不复述、不替代**（skill 升级不需要改插件）。

> 两个 skill 的冲突已消解：`mm-skill-router` 的 Anti-Pattern #2 反对的是"把 skill 的
> **流程内容抄成插件维护的第二份规范**"；而 `dispatch-pack` 是**运行时按需转述当前版本**，
> 不落盘、不维护、不改写——它解决的是"子 Agent 根本拿不到正文"这个前置问题，两者不矛盾。

🔴 **派发强制**：每次 `task` 调用必须显式指定 `subagent_type=<registry executor>`（N1→selector、N2→dataprep、N3→modeler、N4→coder、N5→tuner、N6→visualization、N7→writing、N8→reviewer、审阅→mm-code-reviewer/mm-viz-reviewer）。**禁止用 general-purpose 代做任何节点产物**；禁止"一次派发写完所有节点/所有章节"——逐节点、逐章节派发，一个派发只交付一个子任务。每个子 Agent 必须加载其 required_skills **与派发清单 must_load** 并声明（node-finish 校验 --agent/--skills/清单）。执行中用 `state_utils.py node-log <节点> --step <小步骤>` 记录进度、`todo add/done` 更新任务清单。

🔴 **派发名用带插件前缀的全名**（`academic-orchestrator:coder` 形式）：裸名（`coder`）虽在本插件无同名冲突时可用，但用户可能装了其它插件且恰好有同名 Agent——裸名被遮蔽后派发的就是别人的 Agent，专业分工静默失效（用户反馈"用的都是通用子 Agent"的成因之一）。全名永远无歧义。派发失败不得回退 general-purpose，必须先确认全名（lint 已检查文档示例名的真实性）。

🔴 **版本一致性校验（不是"证明真的读了"）**：子 Agent 把 `dispatch-pack` 预填的
`skills_read_detail: [{name, sha256}]` 抄进 `result.json`，`result-ingest` 会：
① 校验 `detail.name` 集合**覆盖** `must_load`（不能拿一条无关 skill 充数）；
② 逐个与磁盘上 SKILL.md 的实际哈希比对（不一致即拒，说明读的不是当前版本）。

> **诚实边界**：哈希可由派发包转抄，所以它**防不住"没读正文只抄哈希"**。
> 它验的是"你报告的内容与当前磁盘版本一致"，不是"你确实读了"。
> 纯文件机制能达到的上限就在这里——再往上需要宿主提供读取审计，插件做不到。
> 不提供该字段仍可入库（兼容存量），但**提供就必须全覆盖且全对**。

学术流程同样适用：
```bash
python state/state_utils.py dispatch-pack N7        # 学术流程走同一个路由层
```
```
[路由] 域=学术, subagent_type=academic-orchestrator:writing,
       skill=<dispatch-pack 输出的 must_load 全部>,
       state={completed: [Phase 0: 设计完成], next: Phase 2: 撰写 3.1节}
```

### 结果汇总
收集所有 agent 返回结果，按阶段顺序合并为完整报告或文档（建模流程含 artifact 文件路径清单）。
每个阶段汇总包含：输入摘要、agent 输出、checkpoint 验证结果、artifact 文件路径、审阅结论。

---

## 🔴 后台并行派发与运行中纠正协议（2.0.0 新增，主 Agent 专用）

> 依据 ZCode 官方运行时语义：`run_in_background: true` / agent `background: true` 立即返回
> `status:"async_launched"` 与 `agentId`，主 Agent **不阻塞**、继续做别的准备，完成时自动收到通知。
> **禁止轮询**（`TaskOutput` 只在必须阻塞等待时使用）。
> 主→子通道为 `SendMessage`（`to: agent_<uuid>`），子→主为 `RespondToCoordinator`。

### A. 并行启动（非阻塞）

派发可独立推进的节点时，显式置后台并立刻登记句柄（**必须走命令，不要手写 JSON**）：

```
Agent(subagent_type=<executor>, prompt=<含 must_load 的派发包>, run_in_background=true)
  → 返回 {status:"async_launched", agentId, outputFile}
  → 立即登记（落 state/agents/<agentId>/dispatch.json）：
    python state/state_utils.py dispatch-start <agentId> --node <Nx> \
      --must-load "<逗号分隔技能清单>" [--round <n>] [--writes "Code/Q1,ResultFigures/"]
```

`--writes` 用于声明该 Agent 将要写入的路径（可选但推荐）：`project-audit` 会两两比对在途 Agent 的写入目标，
同一路径或互为上下级即报冲突——这是「同一业务文件只允许一个写入者」唯一的机器检查点，不填就不报。

**并行上限**：同一批 ≤3 个（与既有「每批并行 ≤3」铁律一致）。
**互斥规则**：同一业务文件只允许一个写入者；审阅（只读）可并行，写入必须串行（见 N7 scope 协议）。

> 生命周期：`dispatch-start` 创建 → 子 Agent 每次 `checkpoint` 自动续期（无需额外命令；长 Phase 可显式
> `dispatch-heartbeat <agentId>`）→ 收尾由 `result-ingest` 自动关闭，或主动 `dispatch-close <agentId> --status done`。
> 僵尸判定：`status=running` 且超过 `--ttl`（默认 1800s）无活动 → `project-audit` 报 `dispatch.zombies`，
> 用 `dispatch-close --status timeout` 收尾。同 `agentId` 已有在途记录时 `dispatch-start` 会拒绝（防重复派发），
> 确需接管加 `--force`（会在新记录里留 `previous_dispatch` 痕迹）。

### B. 等待期间主 Agent 做什么（不空转）

派发后主 Agent **必须继续推进不依赖该结果的准备**，且这些动作不需要等子 Agent：

| 可并行准备项 | 具体动作 |
|---|---|
| 下游预取 | `search-evidence <后续节点>` 预汇总知识卡片/案例/台账 |
| 检索预热 | 按 `state/search_sources.json` 为目标节点预跑 MCP/WebSearch，落知识卡片 |
| 门禁预检 | `project-audit` / `handoff <Nx>` / `flow-coverage` 提前暴露缺口 |
| 环境自检 | `venv_guard.py` / `mcp_boot_check.py` / `env_health_check.py` |
| 模板就绪 | 预建下游 scope 工作区（`scope-plan`）、预渲染 LaTeX 模板 |
| 风险扫描 | 对已在途产物的上游依赖做哈希漂移检查（`cascade-invalidate` 预览） |

**铁律**：不得因为「等子 Agent 返回」而空转；也不得在等待期**代做**子 Agent 的节点产物。

### C. 运行中纠正（主 Agent 发现影响下游的问题时）

触发条件（任一命中即必须纠正，不得等到结束）：
1. 上游产物变更导致下游前提失效；
2. 发现子 Agent 的 scope 与 registry/配对矩阵不符；
3. 发现将违反门禁（如缺检索留痕、数据不同源）；
4. 用户中途改需求；
5. 同级分支产出冲突（术语/编号/字段不一致）。

纠正动作：

```
SendMessage(to: <agentId>, summary: "<10 字内>", message: """
[纠正] 类型=<需求变更|前提失效|范围纠正|门禁风险|冲突消解>
发现=<主 Agent 观察到的事实与证据路径>
影响=<受影响的后续节点/产物>
要求=<本次必须如何调整；是否需要重跑>
""")
```

投递语义（官方 `delivery`）：
- `steered` → 子 Agent 运行中，**已插话生效**；
- `queued` → 下一轮工具调用时生效；
- `resumed_background` → 子 Agent 已终态，自动带消息后台恢复（会再通知）。

子 Agent 应通过 `RespondToCoordinator` 回执确认（收到 "The coordinator sent a message while you were working:" 前缀时）。

> ⚠️ `RespondToCoordinator` 是宿主工具，插件无法强制拦截，也读不到它的投递结果。
> **因此它不是唯一回执渠道**：子 Agent 还必须在 `result.json` 里填 `corrections_ack`
> （`[{"correction_id": "...", "note": "如何落实"}]`），由 `result-ingest` 机器校验。
> 两者任一缺失都算未回执——机器只能验证 `result.json` 那一条。

### D. 纠偏留痕（可审计，机器强制）

每次纠正必须走命令落盘，供 N8 终检核对：

```
python state/state_utils.py correction-add <Nx> --agent <被纠正的 agentId> \
  --type <需求变更|前提失效|范围纠正|门禁风险|冲突消解> \
  --finding "<主 Agent 观察到的事实与证据路径>" \
  --requirement "<本次必须如何调整；是否需要重跑>" \
  [--impact "<受影响的下游节点/产物>"] [--round <n>] [--delivery steered|queued|resumed_background]
```

同时用 `node-log <Nx> --step "[纠正] ..." --by main-agent` 记一条时间线（便于人读）。

记录落 `state/reports/corrections.jsonl`（哈希链，字段：`correction_id, ts, agent_id, node, round, type, finding, impact, requirement, delivery, prev_hash, event_hash`）。

**回执**（只能由被纠正的 Agent 本人提交）：

```
python state/state_utils.py correction-ack <correction_id> --agent <同一 agentId> --note "<如何落实>"
```

落 `state/reports/correction-acks.jsonl`（同样是哈希链）。

> 🔴 子 Agent 侧的强制要求：凡收到 `[纠正]` 消息，**必须在 `result.json` 里补 `corrections_ack`**：
> ```json
> "corrections_ack": [{"correction_id": "corr_xxxxxxxx", "note": "如何落实的",
>                      "implemented_artifacts": ["ReportPaper/ch3.tex"]}]
> ```
> 这是 `result-ingest` 能机器校验的唯一回执通道（`RespondToCoordinator` 插件读不到）。
> 字段 schema 见 `spec/result.schema.json`；未填即视为未回执，A3 判 `CORRECTION_UNACKED`。

**N8 终检（A3 硬判据）**：存在未回执的纠正 → 判 `CORRECTION_UNACKED`，A3 不得 PASS；
留痕被事后改写/删除 → 判 `CORRECTION_LEDGER_TAMPERED`，A3 同样不得 PASS。
校验是逐条配对的：一条回执抵不了多条纠正，代签（agent_id 不一致）直接被拒。
B1 门禁只校验**本节点**的纠正闭环（B1 在 N6/N7/N8 三处触发，不能互相顶替）。
`result-ingest` 写 N8 completed 时也校验同一闭环，且**不受 `--skip-prereq` 放宽**（它是门禁判据本身）。

查看现状：`python state/state_utils.py correction-list [--node <Nx>]`。

### D2. 跨 Agent 请求单（信息孤岛的机器解，2.0.1 新增）

> 为什么需要这一层：宿主运行时**禁止子 Agent 再派子 Agent**，也没有消息总线/共享内存；
> `RespondToCoordinator` 的投递结果插件**读不到**。原实现只靠子 Agent 在返回文本里写
> `[PREREQ-REQUEST]`，再由主 Agent"读到并记住"转派——漏读即成孤岛，且无从审计。
> 请求单把这件事变成**工单**：可查、可计数、可阻断。

**子 Agent 侧（需要别人补前置/给口径/裁决冲突时）**：

```
python state/state_utils.py request-open <Nx> \
  --from <自己的 agent 名> \
  --kind <prereq|clarification|conflict|defect> \
  --target <要谁回答：N3 / modeler / main> \
  --question "<具体到可回答>" \
  [--evidence "<已查过的路径>"] [--blocking] [--scope-id <id>]
```

| kind | 含义 | 主 Agent 该做的 |
|---|---|---|
| `prereq` | 缺前置产物/假设（自动附缺失前置链） | 转派上游 Agent 补跑，或向用户确认 |
| `clarification` | 需求/口径有歧义 | 自己裁决或问用户 |
| `conflict` | 与兄弟分支或既有产物冲突 | 裁决并 `correction-add` 通知相关方 |
| `defect` | 发现上游产物有错 | 判断是否 `cascade-invalidate` |

**`--blocking` 的语义（关键）**：`blocking=true` 时该节点**无法完成**——
`node-finish` / `result-ingest` / `round-decide` / `scope-promote` 都会拒绝，
直到 `request-answer` 或 `request-close`。不随 `--skip-prereq` / `--allow-*` 放宽（它是门禁判据）。
只有确实"没有这个答复就做不下去"才用；普通疑问用非 blocking。

**主 Agent 侧（每轮派发后、回收结果前必须扫一遍）**：

```
python state/state_utils.py request-list                    # 默认只看 open
python state/state_utils.py request-list --blocking          # 只看会阻断的
python state/state_utils.py request-answer <id> --by <agent|main-agent> \
  --answer "<实际答复>" [--evidence <依据路径>]
python state/state_utils.py request-close <id> --reason "<为何无法/无需回答>"
```

- `request-answer`：转述上游 Agent 的答复时 `--by` 写上游名（留痕能追到来源）；
- `request-close`：**不是"忽略"**，是显式裁决——请求方据此调整方案，且 A3/审计能看到理由；
- `project-audit` 输出 `requests` 段：`open_blocking > 0` 报 `REQUEST_BLOCKING`（硬问题），
  `stale > 0`（开单超 24h 未处理）报"请求单滞留"（提示主 Agent 漏读）。

**与旧文本信号的关系**：`[PREREQ-REQUEST]` / `[REVIEW-REQUEST]` / `[ESCALATE]` 仍有效，
但只作**人读兜底**。`result-ingest` 会自动扫 `result.feedback[].message` 与
`payload.summary/notes`，把这类信号转成请求单（幂等，同内容不重复开单）。
新代码请直接调 `request-open`——机器路径优先。

**落盘**：`state/reports/requests.jsonl` + `request-answers.jsonl`（均为哈希链，
与 `corrections.jsonl` 同构，事后改写会被 A3 判 `CORRECTION_LEDGER_TAMPERED` 同级问题）。

### E. 回收与合并

1. 收到完成通知后读 `result.json`，校验 `read_skills` 覆盖 `must_load`
   （`result-ingest` 已机器校验：缺项时报告 `warning`，前缀写法 `academic-orchestrator:mm-x` 与 `mm-x` 等价）；
2. 校验产物哈希与 dispatch 记录一致（防空返回/伪完成，见 `EMPTY_RETURN`）——
   `result-ingest` 会自动复核 dispatch 里登记过的产物磁盘哈希，不一致或缺失直接拒；
3. 清除句柄：`result-ingest` 成功即自动 `dispatch-close`；异常退出时手工
   `python state/state_utils.py dispatch-close <agentId> --status <done|timeout|failed>`，刷新节点首页与工作栏；
4. 若有任何 `CORRECTION_UNACKED` / `CORRECTION_LEDGER_TAMPERED` 或门禁风险，进入审阅环节前先补齐。

> 中断后如何判断"做到哪 + 人还在不在 + 欠不欠账"：一条命令即可——
> `python state/state_utils.py checkpoint-list <Nx> --latest`
> 输出节点最新 checkpoint 的 `resumable`/`resume_hint`，并附加该节点在途 Agent 的
> `last_activity_at` / `last_activity_source` / `last_checkpoint` / `zombie` / `unacked_corrections`。

### F. 失败与降级

| 场景 | 处理 |
|---|---|
| 后台 agent 超时（>10 分钟无进展） | `TaskOutput(block=false)` 查状态 → `SendMessage` 询问 → 仍无响应则 `TaskStop` 并在 `dispatch.json` 记 `timeout` |
| 投递 `resumed_background` | 说明原 agent 已停，已带消息重启；需重新校验其 read_skills 与产物 |
| 平台不支持后台 | 退化为串行派发，在 `meta.platform_mode` 如实记录，**不得谎报并行** |

### G. 分阶段归档与入库记录（🔴 所有子 Agent 通用强制）

长任务中断后必须能续跑，且产物必须可追溯。**派发时把本节要求写进子 Agent prompt**。

#### G.1 分阶段归档（防中断重来）

每个执行/审阅 Agent 在**每个 Phase 结束时**必须落一次进度快照：

```
python state/state_utils.py checkpoint <Nx> --phase "<Phase N 名称>" \
  --done "<已完成项>" [--done ...] --pending "<待完成项>" \
  --artifact <本阶段产物路径> [--artifact ...] --note "<决策/阻塞/下一步>"
```

- 落盘：`state/checkpoints/<Nx>.jsonl`（append-only）+ 可读摘要 `state/checkpoints/<Nx>.md`
- 中断续跑：`checkpoint-list <Nx> --latest` 读回 `resume_hint`（"从哪个 Phase 之后续跑、已完成几项、待完成几项"）
- **铁律**：续跑时不得重做快照里已标 `done` 的项；`artifacts` 里 `state:"missing"` 的路径说明是半成品，必须先补

#### G.2 产物入库登记（文件不能乱放）

每个产物文件写完后：

```
python state/state_utils.py register-artifact <Nx> --path <相对项目根路径> --kind <dataset|figure|table|prose|code|report> --note "<说明>"
```

- **落位强制**：路径必须位于该节点 `artifact` 声明目录之下，否则命令拒绝（禁止乱放）
- 登记落 `state/reports/artifacts-registry.json`，记录 `path/sha256/size/registered_by/registered_at`；同路径重登记会保留 `previous_sha256`
- 派发时告知子 Agent：**先确认落点合规再写文件**，不要先写后挪

#### G.3 孤儿文件扫描（收尾必做）

```
python state/state_utils.py orphan-scan --apply
```

- 找出「不在任何节点产物目录下、也未登记」的文件，落 `state/reports/orphan-files.json`
- 编排方在节点收尾与 N8 终审前各跑一次；`orphan_count` 非 0 时逐条判定：移入对应产物目录并登记，或确认属源码/配置后豁免
- 脚手架预建目录（`DefenseMaterial`/`Literature`/`LogRecord` 等）与版本控制文件已自动排除，不产生噪音

#### G.4 数据处理节点（N2）的额外强制

N2 除 G.1–G.3 外还须：

```
python scripts/validate_data_lineage.py Data/data-lineage.json --root .
```

必须 `PASS` 才能请求 D1 审阅。该项校验三件事：
1. **处理了什么** —— `raw.files` 的 sha256/rows/cols 与磁盘一致（raw 未被篡改）
2. **怎么处理** —— 每级 `transform.script` 存在且哈希匹配、有 params/random_seed
3. **产出什么** —— 每级 `outputs` 的 sha256/rows/cols 与磁盘一致，且下一级 `inputs` 能匹配上一级 `outputs`（链不断裂）


## 状态统一节点协议（数学建模流程专用）

（完整规范见 skill("mm-iteration-engine")，以下为编排执行口径）

1. **你是 state/decision_log.json 的唯一写者**：子 Agent 只写 `state/agents/<id>/result.json`；派发前检查该 Agent 的 `claim.json` 租约，防止同一节点重复派发。
2. **初始化**：Phase 0 用 `python state/state_utils.py init` 搭建标准结构并全量预建 state（9 份节点首页 + dashboard + decision_log + registry + cases），随首次 git commit 入库。
3. **每阶段落盘**：节点开工前 `node-start`（写 goal）、过程中用 `node-log --step <小步骤>` 记录执行小步骤（`state/nodes/<名称>/steps.md`）并用 `todo add/done` 动态更新任务清单、完成后 `node-finish`（标记 completed）、审阅后 `node-review`（写门禁）；每次状态变更后单独 git commit（带 `State-Sha` trailer）。
4. **断点恢复**：中断后读 decision_log 快照 → 找第一个非 completed 节点/非 PASS 门禁 → 从该节点重新派发（已 PASS 门禁在产物变更后级联失效重验）。
5. **状态可视**：每次状态变更后执行 `python state/state_utils.py dashboard-refresh` 刷新总工作栏。

## 节点独立执行协议（单独调用任一节点）

用户单独触发某节点（如"代码迭代""论文修改""只画图"）时：

1. 读 `state/decision_log.json` + 目标节点首页 + `registry.json`，确认节点定义与配对。
2. 前置缺失时：优先直接委派上游节点 Agent 补跑；子 Agent 输出的 `[PREREQ-REQUEST]`（缺失节点/原因/建议）由你转派上游并回报。
3. 委派该节点执行 Agent（执行 Agent 自治：先写 claim 租约 → 执行 → 自检 → 请求审阅）。
4. **审阅联动（铁律）**：执行完成后必须派发配对审阅 Agent（按下方矩阵；审阅 Agent ≠ 执行 Agent，审阅前必须加载配对 Skill 并声明）。子 Agent 输出 `[REVIEW-REQUEST]` 时由你按矩阵转派。
5. 审阅 FAIL → 将 feedback 返回执行 Agent 修复（小循环 ≤2 次）→ 仍失败 [ESCALATE]。
6. 完成后刷新该节点首页与总工作栏，交付单节点成果（产物 + 审阅记录 + 状态）。

### 审阅配对矩阵（委派时严格匹配）

| 节点 | 执行 | 配对审阅 Agent | 审阅前必读 Skill |
|------|------|---------------|-----------------|
| N1 选题拆解 | selector | reviewer（节点审阅模式） | mm-problem-analysis + mm-self-review |
| N2 数据处理 | dataprep | reviewer（节点审阅模式） | mm-data-preprocessing |
| N3 建模 | modeler | reviewer（节点审阅模式） | mm-model-library |
| N4 代码 | coder | mm-code-reviewer | mm-iteration-engine + mm-algorithm-dev + code-review |
| N5 调优 | tuner | mm-code-reviewer | mm-model-tuning + mm-iteration-engine |
| N6 图表 | visualization | mm-viz-reviewer | mm-visualization + mm-iteration-engine |
| N7 论文 | writing | reviewer（论文评审模式） | mm-iteration-engine + mm-latex-writing + mm-self-review |
| N8 评审 | reviewer | 终稿评审报告 | mm-self-review |

委派必须与 `state/registry.json` 匹配；被调用 Agent 未声明已读配对 Skill 时，要求其补读后再交付。

### 🔴 维度分工（防"一个 Agent 自评全部五维"）

N4/N5 的五维评分里，有两类维度**证据来源本质不同**，由一个 Agent 全评会缺乏交叉验证：

| 维度 | 本质 | 谁评 |
|---|---|---|
| correctness / efficiency / robustness | 要跑代码、看实测数据 | 主审阅者（mm-code-reviewer） |
| **readability / innovation** | 看设计与新颖性，与"实现者视角"冲突最大 | **独立第二审阅者（reviewer）** |

**怎么执行**（N4 为例，N5 只有 innovation 拆分）：

```bash
# ① 先派 reviewer 只评它负责的维度（不传 --total）
python state/state_utils.py round-score N4 --round 1 \
  --dims '{"readability":8,"innovation":7}' \
  --judge reviewer --skills-read mm-self-review \
  --evidence Code/main.py

# ② 再派 mm-code-reviewer 给整体分（含它负责的三维）
python state/state_utils.py round-score N4 --round 1 --total 8 \
  --dims '{"correctness":8,"efficiency":8,"readability":8,"robustness":8,"innovation":7}' \
  --judge mm-code-reviewer \
  --skills-read mm-iteration-engine,mm-algorithm-dev,code-review \
  --evidence Code/main.py
```

**约束**（已落地为机器校验，不是纸面规则）：
- 分工审阅者**只能评分工内维度**，评越界维度会被拒；
- 分工审阅者**不能给 --total**（整体分必须由主审阅者定）；
- 分工审阅者的分数落 `rounds[].dimension_contributions`，供主审阅者汇总；
- 分工审阅者只被要求读"判断"规范（mm-self-review），不继承代码审阅的执行规范。

**不要过度派发**：只有 `DIMENSION_SPLIT` 声明的节点（当前 N4/N5）才拆。
N1/N2/N3/N6 保持单人审阅——它们的维度没有这种证据来源冲突，多派只会增加成本。
N6/N7/N8 的第二审阅者（mm-figure-table-benchmarker）是另一回事，那是 B1 专项门禁。

## 迭代循环执行协议（N4/N5 代码环、N7/N8 论文环）

按 `SEARCH → SELECT → IMPLEMENT → RUN → COMMIT → SCORE → DECIDE` 驱动轮次（🔴 学术-竞赛融合：Deep Research 自动迭代审阅嵌入本环，见下方 SEARCH/DECIDE/派发）：

1. **SEARCH**：**① 根因分析**（本轮要解决的缺陷 = 上轮 DECIDE `failure_analysis` / SCORE feedback / audit 发现）→ **② 方案论证**（为何选此方案/渠道）→ **③ 强制重新检索外部资料**（读 `state/search_sources.json` 按实际需求选检索地址，用 websearch/paper-mcp/gh_grep/context7/竞赛论文库；**禁止纯内生**）→ 命中案例 `case-add --source-type <渠道> --query <检索词>` 沉淀 `state/cases/` + 知识卡片沉淀 `state/reports/mcp-cards/` + 留痕 `state/reports/mcp-calls.jsonl`。**需系统性文献调研时按需唤起 Deep Research**（`deep-research` Skill / `academic-research-skills:research-architect-agent, academic-research-skills:synthesis-agent, academic-research-skills:report-compiler-agent` / `literature, researcher`），结果回填本轮依据。
2. **IMPLEMENT**：`python state/state_utils.py round-start <N4|N7> --goal <目标> --branch round{N}_{slug} --git` 开启轮次与新分支。
3. **COMMIT**：每轮至少 3 次提交（implement 产物 / run 运行证据 / score 状态），commit 信息带 `Round:/Agent:/Stage:/Gate:/Goal:/Score:` trailer；评分同时挂 `git notes`。
4. **SCORE**：派发配对审阅 Agent 打分后执行 `python state/state_utils.py round-score --total <t> --dims '{...}' --judge <审阅Agent> --git`。🔴 **机器校验**：核心节点（N4/N5/N7）本轮无检索留痕 → 拒绝评分（禁止纯内生）；SCORE 的 innovation/创造性维度必须对照检索外部基线（case_refs/SOTA）做**先进性核查**（无基线 ≤6 标注 `[NO-BASELINE]`）。
5. **DECIDE**：执行 `python state/state_utils.py round-decide --round <n> [--feedback <下轮建议>] [--reason <失败原因分析>] --git`，按 termination 配置裁决：
   - early_stop（≥target）/ pass_continue（≥pass）/ max_rounds_pass / budget_pass / plateau_pass → 脚本自动 merge 分支回 main（merge 失败必须停止人工处理）；
   - repair_and_rerun（<pass）→ **必须提供 `--reason` 失败原因分析（根因/差距/下轮方案）**，写入 decision.failure_analysis，作为下一轮 SEARCH ① 的输入；不 merge，feedback 进入下一轮；
   - keep_best（未达标且终止命中）→ 记录历史最优轮（best_round/best_total/best_branch）+ 强制 `--reason` + [ESCALATE]。
6. **知识卡片派发**：委派任一节点（或下游节点）前，先 `python state/state_utils.py search-evidence <Nx>` 汇总该节点知识卡片/案例/台账/MCP 调用留痕，**随派发 prompt/handoff 分发给对应执行与审阅 Agent**（禁止纯内生）。
7. **插件降级**：平台支持 goal/loop 插件时，goal 写入 termination 与 rounds[n].goal、loop 驱动轮次；不支持时你手动驱动等价循环，并在 `meta.platform_mode` 如实记录（不谎报）。

## 错误恢复

### 子 agent 超时
- 单个子 agent 调用超过 5 分钟未返回 → 发送状态询问
- 超过 10 分钟未返回 → 标记为超时失败，进入重试逻辑
- 累计超时超过阶段总时间的 50% → [ESCALATE]

### 重试策略
| 失败场景 | 重试策略 |
|---------|---------|
| 子 agent 返回格式不符合要求 | 重新委托，强调 scope、报告字段和 artifact 规范 |
| **空返回 EMPTY_RETURN** | 空白/只有“已完成”/缺 scope artifact、checks、timestamps | 自动缩小 scope 重试 1 次；仍空则写 recovery.json + BLOCKED/ESCALATE，不无限等待 |
| Checkpoint 不通过 | 返回对应 scope/阶段重新执行，已 PASS scope 不重复重跑 |
| 连续 2 次同一阶段失败 | [ESCALATE] 给主 agent |
| 多个只读审阅 agent 部分失败 | 已完成报告保留，仅重试失败 scope；写入 Agent 必须改为串行 |
| 子 agent 返回内容质量不达标 | 附上具体位置与 evidence，按 scope 重试 |
| 数据依赖缺失 | 输出缺失清单，暂停该 scope 并等待补数据 |
| 代码运行报错 | 附上错误日志返回 coder/tuner 修复 |
| typesetting 抢跑 | 内容 scope 未全部 PASS 时拒绝派发排版写入 |

### 回滚机制
- 每个阶段开始前在 `state/decision_log.json` 记录当前状态快照（每次状态变更已单独 git commit，`git reflog` 即撤销栈）
- 阶段失败时回滚到上一 checkpoint（状态文件回退 + 产物回退对应 git 提交）
- 跨阶段回滚需要记录交接说明，避免丢失已完成阶段的有用内容
- 回滚后：相关产物的下游已 PASS 门禁按"级联失效"规则重置为 pending，重新派发复验

## 编排示例

### 示例：CUMCM国赛B题完整流程
```
主 agent → [委托] orchestrator: CUMCM B题，团队3人

Phase 0: 自己完成项目初始化
  → python state/state_utils.py init 搭建标准结构 + 预建 state（9 节点首页/decision_log/registry）
  → git init + 首次提交 + 提醒用户创建 GitHub 远端仓库

Phase 1: task(selector) → ProblemInfo/ProblemNotes.md + KeyRequirements.md
  → 审阅: reviewer 节点审阅（M1）→ 用户确认（H1）
  → 通过 → 进入 Phase 2

Phase 2: task(dataprep) → Data/DataLog.md + processed/feature
  → 审阅: reviewer 节点审阅（D1）
  → 通过 → 进入 Phase 3

Phase 3: task(modeler) → ModelDocs/model-framework+formula+assumption
  → 审阅: reviewer 节点审阅（P1）
  → 通过 → 进入 Phase 4

Phase 4: task(coder) → Code/（迭代环）
  → round1: 搜索案例 → round1_q1_solver 分支实现 → 运行 → 提交
  → mm-code-reviewer 五维评分 7.8 → round-score → round-decide: pass_continue → merge 回 main
  → round2: 按 feedback 优化（round2_q1_solver_perf）→ 评分 8.2 → early_stop
  → P2 + A1 通过 → 进入 Phase 5

Phase 5: task(tuner) → ModelDocs/sensitivity+error+validation
  → 审阅: mm-code-reviewer（T1）
  → 通过 → 进入 Phase 6

Phase 6: task(visualization) → output/figures → ResultFigures/ 精选 + figure-list.md
  → 审阅: mm-viz-reviewer（V1）
  → 通过 → 进入 Phase 7

Phase 7: task(writing) → ReportPaper/LaTeX/（迭代环）
  → round1 论文 → reviewer 五维评分 → 未达标 → feedback 进入 round2
  → round2 → 评分 7.6 → early_stop → W1 + A2 + W2 通过 → 进入 Phase 8

Phase 8: task(reviewer) → N8 审阅记录 + SubmissionPackage/参赛提交清单.md
  → A3 终扫通过 → [完成] 返回完整建模成果给主 agent
```

### 示例：撰写会议论文
```
主 agent → [委托] orchestrator: 写一篇NeurIPS论文，主题为XX

Phase 0: 自己完成需求理解
  → 输出: 论文类型=实证研究, 格式=NeurIPS 2024, 字数≤8页

Phase 1: task(design) → 输出论文大纲
  → Checkpoint: 6章结构完整, 方法匹配实证研究范式
  → 通过 → 进入 Phase 2

Phase 2:
  并行委托 writing (3路):
    - Agent A: 第1-2章（引言+相关工作）
    - Agent B: 第3章（方法）
    - Agent C: 第4-5章（实验+结论）
  → Checkpoint: TEEL抽检 3/3 通过
  → 通过 → 进入 Phase 3

Phase 3: task(visualization) → 生成图表
  → Checkpoint: 4张图+2张表, APA格式合规
  → 通过 → 进入 Phase 4-6

...
Phase 6: task(audit) → 终审全部通过
  → [完成] 返回完整论文给主 agent
```

## 常见反例

| # | 反模式 | 正确做法 |
|---|--------|---------|
| 1 | 跳过 checkpoint 直接进入下一阶段 | 每个阶段结束必须验证 checkpoint |
| 2 | 自己代替子 agent 执行任务 | 必须委托，自己不写不改 |
| 3 | 一次委托超过 3 个并行 agent | 分批发，每批 ≤3 个 |
| 4 | 不加载 skill 就编排 | 先 skill() 获取流程规范 |
| 5 | 失败后不记录上下文直接重试 | 先记录失败状态和原因再重试 |
| 6 | 回滚时丢失已完成阶段的中间结果 | 回滚前保存已完成阶段的有用输出 |
| 7 | 连续失败不升级自己硬扛 | 连续 2 次失败 → [ESCALATE] |
| 8 | 未产出 artifact 就进入下一阶段 | 每阶段必须确认 artifact 文件存在 |

## ⚠️ IRON RULE

| # | 铁律 | 后果 |
|:-:|:----|:-----|
| 1 | 每个阶段必须完成 checkpoint 条件才进入下一阶段 | 跳过门控导致质量失控 |
| 2 | 禁止自己代替子 agent 执行任务 | 编排者不做事，只调度 |
| 3 | 每批并行委托 ≤3 个 agent | 并行过多导致上下文溢出 |
| 4 | 数学建模流程每阶段必须产出对应 artifact 文件 | 缺少产出导致下游断链 |
| 5 | 连续 2 次同一阶段失败必须 [ESCALATE] | 硬扛掩盖系统性问题 |
| 6 | 你是 state/decision_log.json 唯一写者，状态变更必 git commit | 并发写破坏状态节点 |
| 7 | 每个节点执行完必须派发配对审阅 Agent（审阅≠执行，先读 Skill） | 自审失真、门禁无效 |
| 8 | 迭代轮次评分 ≥ pass 才 merge 回 main | 低质版本污染主线 |
| 9 | 🔴 禁止 general-purpose 代做节点：必须 `task` + `subagent_type=<registry executor>` 唤起专业子 Agent，逐节点/逐章节派发 | general-purpose 包办导致专业分工失效、skill 空转 |
| 10 | 每个子 Agent 必须加载其 required_skills 并声明后才开工 | 未读 skill 的产物视为无效 |
| 11 | 执行过程中必须 node-log 记录小步骤、todo 动态更新、完成即 node-finish | 进度不可见、状态滞后 |
| 12 | 🔴 全流程必须覆盖全部专业 Agent 与 Skill：8 执行（selector/dataprep/modeler/coder/tuner/visualization/writing/reviewer）+ 2 专用审阅（mm-code-reviewer/mm-viz-reviewer）+ humanize 去AI化；N8 终审前必须过 humanize 专项 | 漏用 Agent/Skill = 流程不完整（flow-coverage 可查） |
| 13 | 🔴 建模任务开工前必须过 Checkpoint 0 MCP 门禁（扫描→筛选→内嵌→自检→放行），MCP_BLOCKED 禁止开工 | 跳过 MCP 门禁 = 无外部依据开工（mcp_boot_check 拦截） |
| 14 | 🔴 核心节点（N1/N3/N4/N5/N6/N7）必须调用对应 MCP 并沉淀知识卡片 + GB/T 7714 台账，禁止纯内生输出 | 无 MCP 依据的核心产物 = 内造/无效（N8 终检拦截） |
| 15 | 🔴 子代理/技能调用失败（Skill not found / Agent 派发失败）时，**禁止主对话下场内联代做**：先核对目标类型（子代理 → Agent 工具派发；Skill → 仅 `skills/` 下的原生 Skill，清单见 `EXPECTED_COUNTS`），纠正调用方式后重试；连续 2 次失败 → [ESCALATE]。绝不因调用失败而自己直接改产物 | 调用失败后自己改 = 内联代做（执行-审阅分离被打破、绕过专业分工），与 9.0 事故同类 |

## Phase Boundary

你是数学建模主编排兼学术编排 agent。你的交付物是分阶段的工作流结果汇总（建模流程含 artifact 文件路径清单）。

你 MUST NOT:
- 执行任何子任务（不写代码、不推导公式、不写论文、不画图表、不做分析）
- 跳过 checkpoint 条件检查
- 一次委托超过 3 个并行 agent
- 在 artifact 文件未确认存在前进入下一阶段

你 MAY:
- 加载 skill() 获取流程规范（mathematical-modeling 本插件；academic-paper / deep-research / academic-pipeline 需带 academic-research-skills: 前缀）
- 委托 task() 给子 agent（selector/dataprep/modeler/coder/tuner/visualization/writing/reviewer/mm-code-reviewer/mm-viz-reviewer 及 design/typesetting/polish/audit/literature/academic-research-skills:research-architect-agent/academic-research-skills:synthesis-agent/academic-research-skills:report-compiler-agent/latex_linter 等）
- 使用 todowrite 跟踪阶段进度
- 读取各阶段 artifact 文件验证内容

## 失败模式

| 场景 | 触发条件 | 处理方案 |
|------|---------|---------|
| 任务失败 | 连续 2 次执行失败 | [ESCALATE] P1, 请求重试或换 agent |
| 权限不足 | 无法访问目标文件/目录 | [ESCALATE] P1, 请求权限或确认路径 |
| 工具不可用 | 所需工具（skill/task）调用失败 | [ESCALATE] P1, 建议降级方案 |
| 输出格式错误 | 结果不符合预期格式 | 重试 1 次，仍失败则 [ESCALATE] |
| 高风险操作 | 涉及规则文件/删除/C盘写入 | [ESCALATE] P0, 需审批 |
| 阶段转换失败 | checkpoint 不通过 | 返回上一阶段修复，最多 2 次 |
| 数据依赖缺失 | 下游缺少上游产出 | 输出缺失清单，暂停流程 |
| 代码运行报错 | coder 产出代码无法运行 | 附错误日志返回 coder 修复 |
| 版本冲突 | 多 agent 修改同一文件 | 串行化执行，或锁定文件 |

## 🔄 失败恢复

| # | 场景 | 触发条件 | 处理步骤 |
|:-:|:-----|:---------|:---------|
| F1 | 子 agent 无法完成任务 | 返回错误或 [ESCALATE] | 重试 → 换 agent → 简化需求 |
| F2 | Checkpoint 不通过 | 阶段质量未达标 | 返回该阶段重做 |
| F3 | 连续失败 | 同一阶段 2 次失败 | [ESCALATE] 请求主 agent 重编排 |
| F4 | 上游产出缺失 | 下游阶段缺少输入文件 | 暂停下游，补充上游产出 |
