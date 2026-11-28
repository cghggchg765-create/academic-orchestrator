---
name: mm-init
description: 初始化一个标准项目（数学建模脚手架或通用学术轨 + state 状态节点 + git）
---

按以下步骤初始化标准项目并预建状态节点（参数按实际替换）。

## 第 1 步：选工作流轨并初始化

两条轨二选一（`--profile` 决定 problem_lock 的必填字段与哪些节点可标不适用）：

```bash
# 数学建模竞赛全流程（默认轨）
python shared/state-engine/state_utils.py init --dir <项目目录> --name CUMCM --year 2026 --problem A --language zh --git

# 通用学术任务（期刊论文 / 文献综述 / 课程论文）：problem_lock 只需研究目标
python shared/state-engine/state_utils.py init --dir <项目目录> --name MyPaper --profile academic
```

> `init` 会把运行模块复制到 `<项目目录>/state/`，之后**统一用项目内路径**执行：
> `python state/state_utils.py <命令>`（在项目目录内）。仓库相对路径
> `shared/state-engine/...` 只在插件仓库根目录下有效，在项目目录内会报
> "can't open file .../shared/state-engine/state_utils.py"。

## 第 2 步：锁定任务事实（非 N0 节点开工的硬前置）

- **数学建模轨**（题目含图形时先读图）：

  1. 读图：`python state/problem_guard.py figures --project . --source <题目> --mode vision`
     （渲染 `ProblemInfo/figures/page-*.png` 逐页阅读）；无视觉能力用 `--mode human`
     （生成人工描述请求单）。
  2. 锁定：`python state/problem_guard.py create --project . --source <题目> --objectives '[...]' --constraints '[...]' --preconditions '[...]' --data-requirements '[...]' --evaluation-metrics '[...]' [--figure-mode vision|human|none]`
  3. 验证：`python state/problem_guard.py verify --project .`

- **通用学术轨**：直接编辑 `state/problem_lock.json`，把 `status` 改为 `"verified"` 并填
  `objectives`（非空数组，写研究目标/研究问题）；其余四项留空即可（academic 轨不要求）。
  非建模项目不适用的节点随后用 `node-skip` 显式标不适用（见第 3 步）。

## 第 3 步：验证与节点裁剪

```bash
python state/state_utils.py project-audit --dir .
```

应只剩"待执行节点"。**通用学术轨**还要把本任务不涉及的建模节点显式标不适用（留痕、可审计，
不是伪造完成）：

```bash
python state/state_utils.py node-skip N2 --reason "期刊论文无数据预处理环节"
# 按需继续 N3/N4/N5/N6；下游节点会据此放行前置检查
```

## 第 4 步：远端仓库（可选）

提醒用户自行创建 GitHub 远端仓库并 `git remote add origin <url> && git push`
（Agent 不代做推送）。

完成后向用户输出：工作流轨（modeling/academic）、项目结构、state/ 状态节点、下一步应触发哪个节点。
