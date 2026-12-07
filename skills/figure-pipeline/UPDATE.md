# 更新与维护手册

## 一、工具一览

| 工具 | 用途 |
|---|---|
| `scripts/doctor.py` | 检查 registry schema、路由、入口、requires_files、宿主可达性、support、依赖与环境 |
| `scripts/doctor.py --deep` | 额外探测 Graphviz、drawio CLI、image2ppt、Nature 后端 |
| `scripts/dry_run.py` | 只看路由会落到哪个主技能，不写文件 |
| `scripts/dispatch.py` | 单入口：生成 `handoff.json`/`runbook.md`/`state.json`；`--stage audit` 跑只读审计 |
| `scripts/update.py` | 上游同步入口（转发到 skill-sync）：`--status` 看漂移、`--sync --apply` 三方合并；`--pull-git` 走 git |
| `scripts/scan_skills.py` | 全量扫描已装技能的结构问题（frontmatter/入口/链接/JSON/语法） |
| `assets/manifest.template.json` | 协同台账模板：谁、什么角色、吃了什么、吐了什么、QA 过没过、下一棒 |

## 二、路径模型

registry 里的 `path`/`entry` 写 `$SKILLS_ROOT/<name>`，不写绝对路径。运行时由
`scripts/_roots.py` 依次在这些根下解析：

1. `PIPELINE_SKILLS_ROOTS`（环境变量，分号或逗号分隔，覆盖语义）
2. `ZCODE_PLUGIN_ROOT/skills`、`CLAUDE_PLUGIN_ROOT/skills`（插件内分发）
3. pipeline 自身目录及其父目录（同仓并列）
4. `~/.zcode/skills`
5. `~/.agents/skills`
6. `<cwd>/.zcode/skills`、`<cwd>/.agents/skills`

同一份技能只需要装一处；其他位置放 Junction 或软链指向它，不要复制。

## 三、常规自检

```bash
python scripts/doctor.py            # 常规检查，FAIL 非零即停止调度
python scripts/doctor.py --deep     # 加外部依赖探测
python scripts/doctor.py --json     # 机器可读
```

退出码 0 = 无 FAIL（`--strict` 时含 WARN）。

## 四、上游同步

同步由 `shared/skill-sync/sync_upstream.py` 承担（快照 + 基线 + overlay 三方合并）。
本目录的 `update.py` 只是转发入口，逻辑只有一处实现。

```bash
python scripts/update.py --status --all         # 只看漂移，不写文件
python scripts/update.py --sync --all --apply   # 拉取 + 三方合并并写入
python scripts/update.py --sync --name drawio-skill --apply   # 只同步一个
```

三条规则：

1. 上游改了、我们没改 → **直接覆盖成上游新版**（这就是自动更新）；
2. 我们改了、上游没改 → 保留我们的版本，并固化进 overlay；
3. 双方都改同一处 → 保留本地版，上游版落 `.theirs`，写入 `~/.zcode/skill-sync/reports/`。

存放位置：

```
~/.zcode/skill-sync/
  snapshots/<name>/    上游快照
  baselines/<name>/    上次同步的安装状态（三方合并 base）
  overlays/<name>/     我们相对上游的改动（永远优先）
  reports/             每次同步的差异与冲突报告
```

缓存根可用 `SKILL_SYNC_ROOT` 覆盖。旧 `~/.zcode/skill-sources` 已删除。

本地若本来就是 clone 布局（技能目录在 git 仓库里），可显式走 git：

```bash
python scripts/update.py --pull-git --deep
python scripts/update.py --dry-run                  # 只列出会更新哪些仓库
```

## 五、更新后会发生什么

- 子技能改写自己的 `SKILL.md` 后，总控下次调用会读到新内容，**无需同步修改**。
- 只有“新增技能目录”“目录改名”“能力边界变化”才需要改 `registry.json`。
- `doctor.py` 报 `unregistered` 表示同仓里出现了未注册的绘图相关技能，决定是否登记。

## 六、需要人工处理的情况

| 情况 | 表现 | 处理 |
|---|---|---|
| 仓库新增绘图技能 | `doctor.py` WARN `unregistered` | 在 `registry.json` 加能力卡，重跑 doctor |
| 技能目录改名/移动 | FAIL「未找到技能目录」 | 改 `registry.json` 的 `path`/`entry`（保持 `$SKILLS_ROOT` 写法） |
| 能力边界变化 | 路由频繁不匹配 | 改 `best_at`/`not_for`/`inputs`/`outputs`，不动流程细节 |
| 新增 Python 依赖 | 脚本 `ModuleNotFoundError` | 装到**任务项目的 .venv**；补 `DEP_MAP` 与 `depends` |
| `nature-figure` 找不到 `../nature-shared` | 审计报错 | 确认 `nature-shared` 与它同级安装 |
| 上游改了入口脚本 | `requires_files` 缺失 FAIL | 更新 `requires_files`；Read 新 `SKILL.md` 后再路由 |

新增能力卡的最小字段：`id / slot / stage / name / path / entry / role / best_at / inputs / outputs / not_for / done_when / fallback`。

`role` 只能是：`decide`、`produce`、`audit`、`convert`、`structure`、`rebuild`。
`stage` 必须落在 `stage_order`（`S0/S1/S2/S2b/S3/S4`）；S3R 与 S5 是复合/候选扩展位，`stage` 归到 `S3`。

## 七、协同台账

复制 `assets/manifest.template.json`，只记协同事实：谁、什么角色、吃了什么、吐了什么、它的 QA 过没过、下一棒给谁。总控不替子技能跑 QA，也不替它修图。

## 八、回滚

三方合并的回滚很直接：同步前 `baselines/<name>/` 就是上一版安装状态，
出问题时从基线拷回即可：

```bash
# 把某技能恢复到本次同步前的状态
cp -r ~/.zcode/skill-sync/baselines/<name>/. ~/.zcode/skills/<name>/
```

git 模式是快进合并，回滚在对应仓库执行：

```bash
git -C <repo> log -1 --format=%h
git -C <repo> reset --hard <old-commit>
```

不要用复制备份覆盖技能目录，否则会破坏 Junction/软链模型。

## 九、禁止事项

- 不要把子技能复制到多个根目录——复制必然分叉。
- 不要在总控里抄子技能的步骤、参数、栏宽、DPI、字体、统计规则。
- 不要在总控里替子技能画图、跑检验、修 QA。
- 不要在 `doctor.py` 有 FAIL 时继续调度。
- 不要手工把 `registry.json` 的 `path` 改成本机绝对路径。

## 十、已知 WARN 的含义

| WARN | 含义 | 是否阻塞 |
|---|---|---|
| `image2ppt:config` | `nature-image2ppt` 缺 `config.yaml` | 不阻塞其他路线；该路线需补齐 |
| `image2ppt:ocr` | `PADDLE_OCR_TOKEN` 未配 | 不阻塞图像生成；OCR 走本地 builtin-ink |
| `drawio:invoke` | 子技能带 `disable-model-invocation: true` | 不阻塞；需点名或由总控加载 |
| `drawio-cli` | 未找到 draw.io 桌面版 | 不阻塞 `.drawio` 生成；导出 PNG/PDF 不可用 |
| `visio` | 未检测到 Visio COM | 不阻塞其他路线；S4 不可用 |
| `graphviz` | `dot` 不在 PATH | 不阻塞；手工坐标或 Mermaid |
| `unregistered` | 同仓出现未注册的绘图相关技能 | 不阻塞当前流程；决定是否注册 |
| `python:venv` | 在 venv 里跑 doctor，`:dep` 反映的是该 venv | 判技能可用性请用宿主解释器 |
