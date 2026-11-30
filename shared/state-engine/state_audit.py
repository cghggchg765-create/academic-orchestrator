"""MM state_utils —— 审计/覆盖/结果管理命令（audit/coverage/cascade/result/report）（由 state_utils.py 拆分而来，勿手改结构；逻辑见各模块）。"""
from state_defs import *  # noqa: F401,F403
from state_scaffold import *  # noqa: F401,F403


def downstream_nodes(node):
    """按 UPSTREAM 反向闭包：直接/间接依赖 node 的全部下游节点。"""
    result = []
    def visit(n):
        for nid, ups in UPSTREAM.items():
            upstream_ids = [u for u, _ in ups]
            if nid not in result and n in upstream_ids:
                result.append(nid)
                visit(nid)
    visit(node)
    return result


def cmd_flow_coverage(args):
    """全流程覆盖检查：完整流程应调用的 Agent/Skill 集 vs 实际状态记录（executed_by/skills_used/审阅记录）。
    帮助发现"流程跑完但漏用了某专业 Agent 或 Skill"（如用 general-purpose 包办、跳过 humanize 去AI化）。"""
    root = os.path.abspath(args.dir)
    if not os.path.exists(os.path.join(root, STATE_FILE)):
        sys.exit(f"[state_utils] 项目未初始化：{root}；请先运行 init")
    state = load_state(root)
    # 预期调用集（registry/NODES 单一事实源）
    expected_agents = set()
    expected_skills = set()
    for nid, info in NODES.items():
        if nid == "N0":
            continue
        expected_agents.add(info["executor"])
        if info.get("reviewer"):
            expected_agents.add(info["reviewer"])
        expected_skills.update(info.get("skills", []))
    expected_agents.add("humanize")  # 去AI化专项（N8 前）
    expected_skills.update({"humanizer", "academic-humanize", "mathematical-modeling"})
    # 实际调用集
    used_agents, used_skills = set(), set()
    nodes = state.get("nodes", {})
    for nid, info in NODES.items():
        rec = nodes.get(nid) or {}
        if rec.get("executed_by"):
            used_agents.add(rec["executed_by"])
        used_skills.update(rec.get("skills_used") or [])
    # 审阅记录中出现的 Agent 与声明技能（从节点首页审阅记录解析 + gates.agent）
    for gate in (state.get("gates") or {}).values():
        if gate.get("agent"):
            used_agents.add(gate["agent"])
    for nid in NODES:
        home = node_homepage(root, nid)
        if not os.path.isfile(home):
            continue
        with open(home, "r", encoding="utf-8") as f:
            for ln in f:
                if ln.startswith("|") and "审阅 Agent" not in ln and "声明已读" in ln:
                    skills_part = ln.split("声明已读 Skill")[-1]
                    for tok in re.split(r"[|,，、\s]+", skills_part):
                        if tok.startswith("mm-") or tok in {"code-review", "humanizer", "academic-humanize"}:
                            used_skills.add(tok)
    missing_agents = sorted(expected_agents - used_agents)
    missing_skills = sorted(expected_skills - used_skills)
    completed = [nid for nid, rec in nodes.items() if rec.get("status") == "completed"]
    coverage = {"project": root, "checked_at": now_iso(), "nodes_completed": completed,
                "expected_agents": sorted(expected_agents), "expected_skills": sorted(expected_skills),
                "used_agents": sorted(used_agents), "used_skills": sorted(used_skills),
                "missing_agents": missing_agents, "missing_skills": missing_skills}
    if completed:
        coverage["summary"] = {
            "complete": not missing_agents and not missing_skills,
            "note": ("全流程 Agent/Skill 已全覆盖" if not missing_agents and not missing_skills
                     else f"缺失 Agent: {missing_agents or '无'}；缺失 Skill: {missing_skills or '无'}（未推进节点不算缺失）")}
    else:
        coverage["summary"] = {"complete": None, "note": "尚无节点完成；flow-coverage 在流程收尾时验证全覆盖"}
    print(json.dumps(coverage, ensure_ascii=False, indent=2))


def cmd_cascade_invalidate(args):
    """级联失效（联动同步）：上游产物变更/缺失 → 下游节点状态与门禁自动重置 pending
    （防"改代码/模型后论文、图表、调优没同步更新"）。默认预览，--apply 实际重置并留痕。"""
    root = os.path.abspath(args.dir)
    if not os.path.exists(os.path.join(root, STATE_FILE)):
        sys.exit(f"[state_utils] 项目未初始化：{root}；请先运行 init")
    state = load_state(root)
    targets = [args.node] if args.node else [nid for nid in NODES if nid != "N0"]
    changed, resets = [], []
    for nid in targets:
        status = state["nodes"][nid].get("status", "pending")
        if status not in {"completed", "in_progress", "review_pending"}:
            continue
        recorded = state["nodes"][nid].get("artifact_hash") or {}
        current = artifact_snapshot(root, nid)
        if current == recorded:
            continue
        diff = [p for p in current if current.get(p) != recorded.get(p)]
        changed.append({"node": nid, "diff": diff,
                        "reason": "产物哈希变化或首次未登记（node-finish 起登记；未登记视为变化）"})
        for down in downstream_nodes(nid):
            down_status = state["nodes"][down].get("status", "pending")
            if down not in resets and down_status in {"completed", "in_progress", "review_pending"}:
                resets.append(down)
    if args.apply:
        invalidations = state["meta"].setdefault("cascade_invalidations", [])
        # 2.0.0：变更节点本身也必须重验（否则"数据改了但 N2 仍 completed、D1 仍 PASS"）。
        # 本节点状态回 pending，其 REVIEW_GATE 门禁一并重置——产物都变了，原审阅结论不再有效。
        self_resets = []
        for item in changed:
            nid = item["node"]
            if state["nodes"][nid].get("status") == "pending":
                continue
            state["nodes"][nid]["status"] = "pending"
            state["nodes"][nid]["goal"] = ""
            stage = NODES[nid]["stage"]
            if stage in state.get("stages", {}):
                state["stages"][stage]["status"] = "pending"
                state["stages"][stage]["completed_at"] = None
            gate_id = REVIEW_GATE.get(nid)
            if gate_id and gate_id in state.get("gates", {}):
                state["gates"][gate_id]["status"] = "pending"
                state["gates"][gate_id]["result"] = f"自身产物变更，门禁需重验: {now_iso()}"
            self_resets.append(nid)
            invalidations.append({"at": now_iso(), "upstream_changed": nid, "reset": nid,
                                  "reason": "本节点产物变更，自身状态与门禁必须重验"})
            update_homepage_meta(node_homepage(root, nid), "pending")
        for down in resets:
            if state["nodes"][down].get("status") != "pending":
                state["nodes"][down]["status"] = "pending"
                state["nodes"][down]["goal"] = ""
                stage = NODES[down]["stage"]
                if stage in state.get("stages", {}):
                    state["stages"][stage]["status"] = "pending"
                    state["stages"][stage]["completed_at"] = None
                gate_id = REVIEW_GATE.get(down)
                if gate_id and gate_id in state.get("gates", {}):
                    state["gates"][gate_id]["status"] = "pending"
                    state["gates"][gate_id]["result"] = f"级联失效重置（上游产物变更）: {now_iso()}"
                invalidations.append({"at": now_iso(), "upstream_changed": nid, "reset": down,
                                      "reason": "上游产物变更，下游内容（论文/图表/调优等）必须同步更新后重验"})
            update_homepage_meta(node_homepage(root, down), "pending")
        save_state(root, state)
        refresh_dashboard(root)
    resets_out = locals().get("self_resets", []) + resets
    print(json.dumps({"preview": not args.apply, "changed_artifacts": changed,
                      "self_reset": locals().get("self_resets", []),
                      "downstream_reset": resets,
                      "hint": ("变更节点自身已重置，需重验其门禁；下游需重新派发执行 Agent 同步更新产物并重新审阅"
                               if (resets or locals().get("self_resets")) else "无需重置")},
                     ensure_ascii=False, indent=2))


def _load_result(path):
    try:
        with open(path, "r", encoding="utf-8") as stream:
            result = json.load(stream)
    except FileNotFoundError as exc:
        raise ValueError(f"result 文件不存在: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"result 不是合法 JSON: {exc}") from exc
    if not isinstance(result, dict):
        raise ValueError("result 顶层必须是对象")
    return result


# ---------------------------------------------------------------- 迭代报告留存（reports/）

def reports_index(root, default=None):
    return load_json(os.path.join(root, REPORTS_INDEX), default or {"version": "1.0", "entries": []})


def append_report(root, entry):
    index = reports_index(root)
    index.setdefault("entries", []).append(entry)
    save_json_atomic(os.path.join(root, REPORTS_INDEX), index)


def _report_scope_token(scope_id):
    """Validate a scope token before putting it in a report filename."""
    if scope_id is None:
        return None
    value = str(scope_id).strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value) or ".." in value:
        raise ValueError("非法 scope_id，报告文件名必须使用安全作用域标识")
    return value


def save_round_report(root, node, round_no, kind, payload, scope_id=None):
    """留存迭代报告并登记索引。

    ``scope_id`` is optional: omitted calls retain the exact legacy filename
    and index shape; scoped calls receive a collision-resistant filename and
    an explicit index field for ``report-list --scope``.
    """
    scoped = _report_scope_token(scope_id if scope_id is not None else payload.get("scope_id"))
    ts = now_iso().replace(":", "").replace("-", "")
    scope_part = f"_s{scoped}" if scoped else ""
    if round_no is not None:
        name = f"{node}_r{round_no}{scope_part}_{kind}_{ts}.json"
    else:
        name = f"{node}{scope_part}_{kind}_{ts}.json"
    rel = os.path.join(REPORTS_DIR, name)
    report_payload = dict(payload)
    if scoped:
        report_payload["scope_id"] = scoped
    save_json_atomic(os.path.join(root, rel), report_payload)
    entry = {
        "path": rel, "kind": kind, "node": node, "round": round_no,
        "agent": report_payload.get("agent") or report_payload.get("judge") or report_payload.get("agent_id") or "-",
        "timestamp": report_payload.get("timestamp") or now_iso(),
        "summary": report_payload.get("verdict") or report_payload.get("action") or report_payload.get("status") or "-",
    }
    if scoped:
        entry["scope_id"] = scoped
        entry["scope_key"] = report_payload.get("scope_key") or f"{node}:r{round_no}:{scoped}"
    append_report(root, entry)
    return rel


def cmd_report_list(args):
    root = os.path.abspath(args.dir)
    index = reports_index(root)
    entries = index.get("entries", [])
    if args.node:
        entries = [e for e in entries if e.get("node") == args.node]
    if args.round is not None:
        entries = [e for e in entries if e.get("round") == args.round]
    scope_filter = getattr(args, "scope", None)
    if scope_filter:
        entries = [e for e in entries if e.get("scope_id") == scope_filter]
    if args.json:
        print(json.dumps({"reports_dir": REPORTS_DIR, "count": len(entries), "entries": entries},
                         ensure_ascii=False, indent=2))
        return
    print(f"# 迭代报告留存（{REPORTS_DIR}/）")
    print()
    print("| 节点 | 轮次 | 作用域 | 类型 | Agent | 结论/动作 | 报告路径 |")
    print("|------|:----:|--------|------|-------|----------|---------|")
    if not entries:
        print("| - | - | - | - | - | - | - |")
    for e in entries:
        print(f"| {e.get('node', '-')} | {e.get('round', '-')} | {e.get('scope_id', '-')} | {e.get('kind', '-')} | {e.get('agent', '-')} | {e.get('summary', '-')} | `{e.get('path', '-')}` |")


def _normalize_result(result, fallback_run=""):
    """把 agent 文档格式的 result 归一化到 schema 权威字段（别名兼容）。

    为什么必须做：`spec/result.schema.json` 要求 `agent_id/node_id/run_id/payload/
    timestamps` 等 10 个字段，但 21 个 agent 文档里给的示例是 `{agent, node, round}`。
    照文档写的结果会被 `result-ingest` 直接拒绝——连带 `corrections_ack` 回执通道
    也不可达（回执挂在 result 上）。契约与实际用法分叉，等于整条回收链空转。

    策略（用户决策：别名兼容而非强制迁移）：
      · 保留 schema 权威字段作为**写入形态**（归一化后仍写权威名）；
      · 读取时接受文档别名：agent→agent_id、node→node_id、round→payload.round；
      · 缺失的可推导字段补齐：schema_version 补 "1.0"、payload 补 {}、
        timestamps 补（无文件时间时用当前时刻）、run_id 缺失时用 fallback_run。
    归一化后仍缺关键标识才报错，且错误信息给出"文档字段 vs schema 字段"对照。
    """
    if not isinstance(result, dict):
        raise ValueError("result 必须是 JSON 对象")

    data = dict(result)

    # 别名映射（只在该键缺失时回填，避免覆盖调用方显式给的权威值）
    aliases = {
        "agent_id": ("agent_id", "agent", "agentId"),
        "node_id": ("node_id", "node", "nodeId"),
    }
    for canonical, keys in aliases.items():
        if data.get(canonical):
            continue
        for key in keys[1:]:
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                data[canonical] = value.strip()
                break

    # schema_version：文档示例从不写，按当前唯一版本补
    if not data.get("schema_version"):
        data["schema_version"] = "1.0"

    # run_id：缺失时用调用方给的目标轮次，否则用 node+round 派生一个稳定值
    if not data.get("run_id"):
        if fallback_run:
            data["run_id"] = str(fallback_run)
        elif data.get("node_id"):
            data["run_id"] = f"{data['node_id']}-r{data.get('round', 1)}"
        else:
            data["run_id"] = "run-1"

    # round：文档放在顶层，schema 约定在 payload.round
    if data.get("round") is not None and "round" not in (data.get("payload") or {}):
        payload = data.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        payload = dict(payload)
        payload["round"] = data["round"]
        data["payload"] = payload

    # payload / timestamps / feedback / checks / artifacts：补空容器而非报错。
    # 理由：这些是"结果内容"，缺失代表"没做/没写"，不该阻断回收流程本身；
    # 真正的空返回由 EMPTY_RETURN 与交付物守卫判定，而不是在这里靠 KeyError。
    if not isinstance(data.get("payload"), dict):
        data["payload"] = {}
    if not isinstance(data.get("checks"), list):
        data["checks"] = []
    if not isinstance(data.get("artifacts"), list):
        data["artifacts"] = []
    if not isinstance(data.get("feedback"), list):
        data["feedback"] = []
    if not isinstance(data.get("timestamps"), dict):
        now = now_iso()
        data["timestamps"] = {"started_at": now, "finished_at": now}

    # status **不从缺省推断为 completed**（审计发现的 fail-open）：
    # 原实现把"没写 status"当成"任务成功完成"，于是"未声明结果"被当作成功入库，
    # 与"缺 status 应拒绝"的语义相反，且让"忘记填 status"静默变成"报告成功"。
    # 改为显式标记 unknown，由 validate_result 的 status 枚举校验拒绝。
    if not data.get("status"):
        data["status"] = "unknown"

    return data


def validate_result(root, result, expected_node=None, expected_run=None):
    # 先归一化：接受 agent 文档的别名写法，统一成 schema 权威字段再校验。
    result = _normalize_result(result, fallback_run=str(expected_run or ""))
    required = ("schema_version", "agent_id", "node_id", "run_id", "status",
                "artifacts", "checks", "feedback", "timestamps", "payload")
    missing = [key for key in required if key not in result]
    if missing:
        raise ValueError(
            f"result 缺少必需字段: {', '.join(missing)}\n"
            f"  权威字段（spec/result.schema.json）: schema_version, agent_id, node_id, "
            f"run_id, status, artifacts, checks, feedback, timestamps, payload\n"
            f"  兼容别名（agent 文档旧写法）: agent→agent_id, node→node_id, round→payload.round\n"
            f"  修法: 按权威字段书写，或使用别名（会被自动归一化）。"
        )
    if result.get("schema_version") != "1.0":
        raise ValueError("result schema_version 必须为 1.0")
    node = result.get("node_id")
    require_node(node)
    if expected_node and node != expected_node:
        raise ValueError(f"result node_id={node} 与目标节点 {expected_node} 不一致")
    if expected_run and result.get("run_id") != expected_run:
        raise ValueError("result run_id 与目标轮次不一致")
    statuses = {"pending", "in_progress", "review_pending", "completed", "repair_pending", "blocked", "escalated", "failed"}
    if result.get("status") not in statuses:
        raise ValueError(f"result status 非法: {result.get('status')}")
    if not isinstance(result.get("artifacts"), list) or not isinstance(result.get("checks"), list):
        raise ValueError("result artifacts/checks 必须是数组")
    if not isinstance(result.get("feedback"), list) or not isinstance(result.get("payload"), dict):
        raise ValueError("result feedback/payload 类型不正确")
    verdict = result.get("review_verdict")
    if verdict is not None and verdict not in {"PASS", "FAIL", "BLOCKED"}:
        raise ValueError(f"review_verdict 非法: {verdict}")
    # 审阅独立铁律：带审阅裁决的结果必须由注册的独立审阅 Agent 提交（N8 终审为显式豁免）
    if verdict is not None and node != "N8":
        expected_reviewer = NODES[node]["reviewer"]
        if result["agent_id"] != expected_reviewer:
            raise ValueError(f"审阅结果必须由独立审阅 Agent {expected_reviewer} 提交，实际为 {result['agent_id']}")
    checked_artifacts = []
    root = os.path.abspath(root)
    for item in result["artifacts"]:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not item["path"].strip():
            raise ValueError("result artifacts 中每项必须包含非空 path")
        rel = item["path"]
        full = os.path.abspath(os.path.join(root, rel))
        if not (full == root or full.startswith(root + os.sep)):
            raise ValueError(f"artifact 路径越界: {rel}")
        if os.path.isfile(full):
            digest = sha256_of(full)
            declared = item.get("sha256")
            if declared and declared != digest:
                raise ValueError(f"artifact SHA-256 不匹配: {rel}")
            checked_artifacts.append({"path": rel, "sha256": digest})
        elif os.path.isdir(full):
            checked_artifacts.append({"path": rel, "sha256": item.get("sha256")})
        else:
            raise ValueError(f"artifact 不存在: {rel}")
    result["validated_artifacts"] = checked_artifacts
    # 审计 B-1：文档要求「回收时校验 read_skills 覆盖 must_load」，但此前没有任何机器校验。
    # 这里补上：result 若声明了 read_skills，就必须覆盖 state/skill-routing/<node>.json 的 must_load；
    # 未声明 read_skills 时按"未声明"记入 warnings（不静默视为通过，由 result-ingest 汇总暴露）。
    #
    # 字段名兼容：`spec/result.schema.json` 定义的是 `skills_read`，而 round-score 与
    # agent 文档写 `read_skills`——两套并存，只认一个会让另一侧恒判"未声明"（契约空转）。
    # 两个键都读，优先 spec 名，缺则回退；两者给出时以并集为准（少报比漏报好）。
    declared = _declared_skills(result)
    result["skill_coverage"] = _check_read_skills(root, node, declared, result)
    return result


def _declared_skills(result):
    """从 result 中取出已读 skill 声明（兼容 spec 的 skills_read 与文档的 read_skills）。"""
    if not isinstance(result, dict):
        return None
    values = []
    for key in ("skills_read", "read_skills"):
        raw = result.get(key)
        if isinstance(raw, list):
            values.extend(str(s).strip() for s in raw if str(s).strip())
        elif isinstance(raw, str) and raw.strip():
            values.extend(s.strip() for s in raw.split(",") if s.strip())
    if not values and not any(k in result for k in ("skills_read", "read_skills")):
        return None
    # 去重且保序
    seen, out = set(), []
    for s in values:
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _check_read_skills(root, node, read_skills, result=None):
    """比对 result.read_skills 与派发清单 must_load（覆盖/缺失/未声明三种状态）。"""
    manifest_path = os.path.join(root, STATE_DIR, "skill-routing", f"{node}.json")
    must_load = []
    if os.path.isfile(manifest_path):
        try:
            manifest = load_json(manifest_path, {}) or {}
            must_load = [s for s in (manifest.get("must_load") or []) if str(s).strip()]
        except (OSError, ValueError):
            must_load = []
    if not must_load:
        return {"manifest": "empty", "must_load": [], "declared": [], "missing": [],
                "ok": True, "warning": None}
    if read_skills is None:
        return {"manifest": "present", "must_load": must_load, "declared": [],
                "missing": list(must_load), "ok": False,
                "warning": "result 未声明 read_skills，无法证明必读 skill 已加载（派发清单要求："
                           + ", ".join(must_load) + "）"}
    if not isinstance(read_skills, list):
        return {"manifest": "present", "must_load": must_load, "declared": [],
                "missing": list(must_load), "ok": False,
                "warning": "result.read_skills 必须是数组"}
    declared = normalized_skill_set([str(s) for s in read_skills])
    missing_keys = normalized_skill_set(must_load) - declared
    missing = [s for s in must_load if skill_basename(s) in missing_keys]
    # 内容哈希校验——作用域必须说清（审计指出的过度承诺）：
    #
    #   它证明的是「你报告的那份 skill 内容 == 当前磁盘上那份」，**不是**
    #   「你真的读过正文」。派发包里预填了哈希，子 Agent 不读正文也能抄过来，
    #   所以哈希在原理上防不住转抄。诚实定位：**版本一致性校验**。
    #
    #   真正提高"读过"的门槛靠两点（本函数都做）：
    #     ① detail 的 name 集合必须**覆盖** must_load（不能拿 1 条无关 skill 充数）；
    #     ② 逐项与磁盘哈希比对（防"读了旧版本/记错内容"）。
    #   仍无法证伪"抄哈希"，但把造假成本从"抄字符串"抬到"至少得跑一次 decode"，
    #   且这是纯文件机制能达到的上限——再往上要宿主提供读取审计，插件做不到。
    detail_errors = []
    detail = result.get("skills_read_detail") if isinstance(result, dict) else None
    if isinstance(detail, list) and detail:
        from state_defs import skill_is_resolvable, skill_basename as _sb
        verified = 0
        covered: set[str] = set()
        for item in detail:
            if not isinstance(item, dict):
                detail_errors.append("skills_read_detail 每项必须是对象 {name, sha256}")
                continue
            name = str(item.get("name") or "").strip()
            claimed = str(item.get("sha256") or "").strip().lower()
            if not name:
                detail_errors.append("skills_read_detail 项缺 name")
                continue
            ok, path = skill_is_resolvable(name, project=root)
            if not ok or not path:
                detail_errors.append(f"skill 无法解析到文件: {name}（声明读过就必须能定位）")
                continue
            try:
                real = sha256_of(path)
            except OSError as exc:
                detail_errors.append(f"{name}: 读取失败 {exc}")
                continue
            if not claimed:
                detail_errors.append(f"{name}: 给了 detail 项却没给 sha256")
                continue
            if claimed != real:
                detail_errors.append(
                    f"{name}: sha256 不匹配（声明 {claimed[:12]}… 实际 {real[:12]}…）"
                    f"——说明读的不是当前磁盘上那份 skill")
                continue
            covered.add(_sb(name).casefold())
            verified += 1
        # 集合覆盖校验：detail 必须覆盖 must_load，否则"抄一条无关 skill 的哈希"
        # 也能让 verified>0（审计实测这个空转能过）。
        uncovered = [s for s in must_load if _sb(s).casefold() not in covered]
        if uncovered and not missing:
            detail_errors.append(
                "skills_read_detail 未覆盖 must_load：" + ", ".join(uncovered)
                + f"（detail 只覆盖了 {len(covered)}/{len(must_load)} 个）")
        if detail_errors:
            return {"manifest": "present", "must_load": must_load,
                    "declared": sorted(declared), "missing": missing, "ok": False,
                    "detail_verified": verified, "detail_errors": detail_errors,
                    "warning": "skills_read_detail 校验失败：" + "；".join(detail_errors[:4])}
        return {"manifest": "present", "must_load": must_load,
                "declared": sorted(declared), "missing": missing, "ok": not missing,
                "detail_verified": verified,
                "warning": (f"result.read_skills 未覆盖派发清单 must_load：缺 {', '.join(missing)}"
                            if missing else None)}
    return {"manifest": "present", "must_load": must_load,
            "declared": sorted(declared), "missing": missing, "ok": not missing,
            "warning": (f"result.read_skills 未覆盖派发清单 must_load：缺 {', '.join(missing)}"
                        if missing else None)}


def _auto_open_requests_from_result(root, result):
    """把 result.feedback 里的旧式文本信号转成结构化请求单（幂等）。

    只扫 feedback[].message 与 payload.summary/notes —— 这三处是 agent 实际写
    叙述性结论的地方。不做全字段递归扫描：那会把 artifact 路径里的巧合字样
    （如文件名含 "escalate"）误判成信号。
    """
    from state_requests import parse_signals, latest_requests, _append, REQUESTS, STATUS_OPEN, _request_id

    texts = []
    for item in (result.get("feedback") or []):
        if isinstance(item, dict):
            msg = item.get("message")
            if isinstance(msg, str) and msg.strip():
                texts.append(msg)
    payload = result.get("payload") or {}
    for key in ("summary", "notes", "escalation", "blocked_reason"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            texts.append(value)

    node = result.get("node_id")
    from_agent = result.get("agent_id") or ""
    existing = {i.get("request_id") for i in latest_requests(root)}

    opened = []
    for text in texts:
        for signal in parse_signals(text, from_agent=from_agent, node=node):
            payload_rec = {
                "ts": now_iso(),
                "request_id": "",
                "from_agent": from_agent,
                "node": node,
                "round": (payload.get("round")),
                "scope_id": result.get("scope_id"),
                "kind": signal["kind"],
                "blocking": bool(signal.get("blocking")),
                "target": signal.get("target") or "main",
                "question": signal["question"],
                "evidence": f"自动登记自 result.feedback（{result.get('run_id')}）",
                "status": STATUS_OPEN,
            }
            payload_rec["request_id"] = _request_id(payload_rec)
            if payload_rec["request_id"] in existing:
                continue
            _append(root, REQUESTS, payload_rec)
            existing.add(payload_rec["request_id"])
            opened.append(payload_rec["request_id"])
    if opened:
        print(f"[state_utils] ℹ 从结果文本识别到 {len(opened)} 条请求信号，已登记请求单: "
              f"{', '.join(opened)}（用 request-list 查看）", file=sys.stderr)


def cmd_result_validate(args):
    root = os.path.abspath(args.dir)
    result = validate_result(root, _load_result(os.path.abspath(args.result)), args.node, args.run_id)
    coverage = result.get("skill_coverage") or {}
    print(json.dumps({"valid": True, "node_id": result["node_id"], "run_id": result["run_id"],
                      "status": result["status"], "artifacts": result["validated_artifacts"],
                      "skill_coverage": coverage},
                     ensure_ascii=False, indent=2))
    if coverage.get("detail_errors"):
        # skills_read_detail 哈希对不上 = 提供了伪造的"读取证据"，必须硬拒。
        # 与"只声明名字"（warning）分级：不提供 detail 是兼容路径；
        # 提供了却对不上就是伪证，不能降级成提醒。
        sys.exit("[state_utils] 拒绝 result-validate：skills_read_detail 校验失败\n  - "
                 + "\n  - ".join(coverage["detail_errors"]))
    if coverage.get("warning"):
        print(f"[state_utils] ⚠ {coverage['warning']}", file=sys.stderr)


def cmd_result_ingest(args):
    root = os.path.abspath(args.dir)
    state = load_state(root)
    result = validate_result(root, _load_result(os.path.abspath(args.result)), args.node, args.run_id)
    node = result["node_id"]
    # skills_read_detail 哈希不匹配 = 伪证，入库前直接拒（与 result-validate 同口径）。
    _cov = result.get("skill_coverage") or {}
    if _cov.get("detail_errors"):
        sys.exit("[state_utils] 拒绝 result-ingest：skills_read_detail 校验失败\n  - "
                 + "\n  - ".join(_cov["detail_errors"]))
    # 旧式文本信号（[PREREQ-REQUEST]/[REVIEW-REQUEST]/[ESCALATE]）自动转成请求单。
    # 存在理由：21 个 agent 文档都还在写这三种文本信号，但"主 Agent 读到并记住"不是
    # 机器保证。这里把它变成工单（可查/可计数/可阻断），文本仅作人读兜底。
    # 幂等：同内容不重复开单（request_id 由内容派生）。
    try:
        from state_requests import parse_signals, cmd_request_open  # noqa: F401
        _auto_open_requests_from_result(root, result)
    except Exception as exc:  # noqa: BLE001 - 信号解析失败不应阻断结果入库
        print(f"[state_utils] ⚠ 请求单自动登记失败（不影响入库）: {exc}", file=sys.stderr)
    # 审计 B-2：回执挂在 result.json 的 corrections_ack 上，由本命令机器校验并落 correction-acks.jsonl。
    # RespondToCoordinator 无法强制，而 result.json 是必须交付且已被机器校验的载体；
    # 这样"纠正是否已被确认"不再依赖子 Agent 自觉。
    from state_events import record_correction_acks_from_result
    accepted_acks, ack_errors = record_correction_acks_from_result(root, result)
    if ack_errors:
        sys.exit("[state_utils] 拒绝 result-ingest：result.corrections_ack 校验未通过：\n  - "
                 + "\n  - ".join(ack_errors))
    # 协议 E.2：产物哈希必须与 dispatch.json 记录一致（空返回/伪完成检测）。
    from state_events import check_dispatch_artifact_consistency
    dispatch_errors = check_dispatch_artifact_consistency(root, result)
    if dispatch_errors:
        sys.exit("[state_utils] 拒绝 result-ingest：产物与派发句柄记录不一致（防伪完成）：\n  - "
                 + "\n  - ".join(dispatch_errors))
    summary = {"agent_id": result["agent_id"], "run_id": result["run_id"], "status": result["status"],
               "review_verdict": result.get("review_verdict"), "decision_action": result.get("decision_action"),
               "artifacts": result["validated_artifacts"], "ingested_at": now_iso(),
               "skill_coverage": result.get("skill_coverage") or {}}
    if accepted_acks:
        summary["corrections_acked"] = [a.get("correction_id") for a in accepted_acks]
    coverage = summary["skill_coverage"]
    if coverage.get("warning"):
        # 不阻断（可能是历史项目/豁免场景），但必须显性告警——否则"回收校验 read_skills"仍是纸面要求。
        print(f"[state_utils] ⚠ skill 覆盖未达派发清单要求：{coverage['warning']}", file=sys.stderr)
    round_no = result.get("payload", {}).get("round")
    # P0-8：round_no 会拼进报告文件名，必须防路径穿越
    if round_no is not None:
        try:
            round_no = int(round_no)
            if round_no < 1:
                raise ValueError
        except (TypeError, ValueError):
            sys.exit(f"[state_utils] 非法 round: {result.get('payload', {}).get('round')!r}（须为正整数）")
    # P0-8：agent_id 会拼进路径，同样校验
    from state_guard import safe_component, assert_within
    safe_component(result["agent_id"], "agent_id")
    save_round_report(root, node, round_no, "result", result)
    state["nodes"][node].setdefault("results", []).append(summary)
    state["nodes"][node]["last_result"] = summary
    if result["status"] in {"blocked", "escalated", "repair_pending", "review_pending"}:
        state["nodes"][node]["status"] = result["status"]
    elif result["status"] == "completed":
        # A3 判据的第二道执行点：N8 终审完成必须证明纠正留痕已闭环。
        # 与"上游守卫"不同，这是**门禁判据本身**而不是前置条件，不随 --skip-prereq 放宽
        # （否则交一份 completed result.json 就能绕过 node-review 的 CORRECTION_UNACKED）。
        # 放在交付物完整性守卫**之前**：两者都该拒绝时，应报出的是门禁判据错误
        # （CORRECTION_UNACKED）而不是 checkpoint 缺失——后者只是执行规范问题，
        # 先报它会让"N8 绕过纠正闭环"从错误信息里完全不可见。
        if node == "N8":
            closure_errors = _n8_correction_closure_errors(root)
            if closure_errors:
                sys.exit("[state_utils] 拒绝 result-ingest N8 completed（纠正留痕闭环未通过）：\n  - "
                         + "\n  - ".join(closure_errors))
        # 2.0.0（P0-4）：result-ingest 曾是完整门禁旁路（无 checkpoint/产物/门禁/血缘校验）。
        # 现在与 node-finish / round-decide 走同一套完成守卫。
        # --skip-prereq 只豁免前置（未开工/上游/门禁），交付物完整性照查——
        # 与 round-decide 同口径，防止测试开关顺带放行空壳（语义混载）。
        if getattr(args, "skip_prereq", False):
            state.setdefault("meta", {}).setdefault("prereq_skips", []).append(
                {"at": now_iso(), "node": node, "reason": "result-ingest --skip-prereq（测试/迁移）"})
            # skip 只豁免前置；交付物照查（与 round-decide 同口径）
            from state_nodes import require_node_deliverables
            require_node_deliverables(
                root, node,
                allow_empty=getattr(args, "allow_empty_artifacts", False),
                allow_no_checkpoint=getattr(args, "allow_no_checkpoint", False),
            )
        else:
            from state_guard import require_completion_allowed
            require_completion_allowed(
                root, node,
                allow_empty=getattr(args, "allow_empty_artifacts", False),
                allow_no_checkpoint=getattr(args, "allow_no_checkpoint", False),
            )
        state["nodes"][node]["status"] = "completed"
        state["stages"][NODES[node]["stage"]]["status"] = "completed"
        state["stages"][NODES[node]["stage"]]["completed_at"] = now_iso()
    save_state(root, state)
    # 协议 E.3：收到结果即回收派发句柄（幂等；无句柄/已收尾时不动）
    try:
        from state_events import close_dispatch_from_result
        close_dispatch_from_result(root, result)
    except Exception as exc:
        print(f"[state_utils] ⚠ 派发句柄收尾失败（不影响本次结果入库）: {exc}", file=sys.stderr)
    refresh_dashboard(root)
    print(json.dumps({"ingested": True, "node_id": node, "run_id": result["run_id"], "status": result["status"]},
                     ensure_ascii=False, indent=2))


# ---------------------------------------------------------------- 项目接手审计与修复（project-audit / project-repair）

def audit_problem_lock(root, source=None):
    """只读检查任务事实锁定；不抛异常，返回报告 dict。source 可覆盖锁内 source_path 用于比对。"""
    path = os.path.join(root, STATE_DIR, "problem_lock.json")
    if not os.path.exists(path):
        return {"exists": False, "status": "missing", "drift": True,
                "detail": "未创建 problem_lock.json；接手已有项目必须先阅读题目并锁定事实（problem_guard.py create）"}
    lock = load_json(path)
    # 与 state_defs.verify_problem_lock 同口径：academic 轨只要求研究目标，
    # 否则非建模项目每次 audit 都报"事实字段缺失"四项假警。
    profile = workflow_profile(root)
    required_fields = (("objectives",) if profile == "academic" else
                       ("objectives", "constraints", "preconditions",
                        "data_requirements", "evaluation_metrics"))
    missing = [key for key in required_fields if not isinstance(lock.get(key), list) or not lock[key]]
    drift = lock.get("status") != "verified" or bool(missing)
    detail = []
    if missing:
        detail.append(f"事实字段缺失: {', '.join(missing)}")
    target = source or lock.get("source_path", "")
    if target:
        full = target if os.path.isabs(target) else os.path.join(root, target)
        if not os.path.isfile(full):
            detail.append(f"任务原文不存在: {full}")
            drift = True
        elif lock.get("source_sha256") and sha256_of(full) != lock.get("source_sha256"):
            detail.append("任务原文 SHA-256 与锁定值不一致（原文已修改，需重新锁定）")
            drift = True
    if lock.get("status") != "verified":
        detail.append(f"锁定状态为 {lock.get('status')}，需要 verified")
    return {"exists": True, "status": lock.get("status"), "profile": profile, "drift": drift,
            "missing": missing, "detail": "; ".join(detail) or "通过"}


def check_structure(root):
    return {"missing_dirs": [d for d in STANDARD_DIRS if not os.path.isdir(os.path.join(root, d))],
            "missing_files": [f for f in STANDARD_FILES if not os.path.isfile(os.path.join(root, f))]}


def check_node_homepages(root):
    return [node for node in NODES if not os.path.isfile(node_homepage(root, node))]


def check_registry_state(root):
    path = os.path.join(root, REGISTRY_FILE)
    if not os.path.isfile(path):
        return {"exists": False, "inconsistencies": []}
    registry = load_json(path)
    by_id = {entry.get("id"): entry for entry in registry.get("nodes", []) if entry.get("id")}
    problems = []
    for nid, info in NODES.items():
        if nid == "N0":
            continue
        entry = by_id.get(nid)
        if entry is None:
            problems.append(f"registry 缺少节点 {nid}")
            continue
        if entry.get("executor") != info.get("executor") or entry.get("reviewer") != info.get("reviewer"):
            problems.append(f"节点 {nid} 执行/审阅 Agent 与 NODES 不一致")
        if normalized_skill_set(entry.get("required_skills", [])) != normalized_skill_set(info.get("skills", [])):
            problems.append(f"节点 {nid} skills 与 NODES 不一致")
        if entry.get("artifact_dir") != info.get("artifact"):
            problems.append(f"节点 {nid} artifact 与 NODES 不一致")
    return {"exists": True, "inconsistencies": problems}


def check_state_artifact_drift(root):
    # lenient：这是 audit 的子检查，必须能读"被改坏的状态"才能报告问题；
    # 严格模式会在缺 nodes 时 sys.exit，让整个 project-audit 无法给出诊断。
    state = load_state(root, lenient=True)
    drift, unregistered = [], []
    for nid, info in NODES.items():
        status = (state.get("nodes", {}).get(nid) or {}).get("status", "pending")
        paths = [p.strip() for p in info.get("artifact", "").split(",") if p.strip()]
        # not_applicable（node-skip 显式跳过）：既不算产物漂移，也不算未登记——
        # 否则非建模学术任务的项目每次 audit 都报一堆"存在产物但状态 pending"假警。
        if status == "not_applicable":
            continue
        if status == "completed":
            for p in paths:
                if not os.path.exists(os.path.join(root, p)):
                    drift.append(f"节点 {nid} 状态为 completed 但产物 {p} 缺失（级联失效）")
        elif status == "pending":
            # 只看"脚手架之外"的真实产出：init 会预建所有节点目录并写入模板文件
            # （README-项目总说明.md、ProblemInfo/TeamInfo.txt、ReportPaper/LaTeX/main.tex ...），
            # 用 os.path.exists 或"非空"判定都会让每个 pending 节点恒报假警。
            # 真判据是：出现了 SCAFFOLD_FILES 之外的实质文件。
            existing = [p for p in paths if _has_real_content(os.path.join(root, p), root)]
            if existing:
                unregistered.append(f"节点 {nid} 存在产物 {', '.join(existing)} 但状态为 pending（未登记）")
    return {"drift": drift, "unregistered": unregistered}


def _has_real_content(path, root=None, *, min_bytes=1):
    """目录/文件是否含脚手架之外的实质内容。

    init 脚手架会预建全部节点目录并写入模板（见 orchestrator_runtime.SCAFFOLD_FILES），
    因此"路径存在"或"文件非空"都不能证明执行者真的产出了东西。这里只认
    不在占位清单里的文件——它才代表用户的真实产出。
    """
    if not os.path.exists(path):
        return False
    # state/ 是工作流账本目录（init 即写满），被 N0 的 artifact 声明包含，永远"有内容"。
    norm = os.path.abspath(path).replace("\\", "/").rstrip("/")
    state_abs = os.path.abspath(os.path.join(root, STATE_DIR)).replace("\\", "/").rstrip("/") if root else None
    if state_abs and (norm == state_abs or norm.startswith(state_abs + "/")):
        return False
    try:
        from orchestrator_runtime import SCAFFOLD_FILES
    except ImportError:
        SCAFFOLD_FILES = set()
    if os.path.isfile(path):
        try:
            if os.path.getsize(path) < min_bytes:
                return False
        except OSError:
            return False
        if root:
            rel = os.path.relpath(path, root).replace("\\", "/")
            return rel not in SCAFFOLD_FILES
        return True
    if not os.path.isdir(path):
        return False
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames[:] = [d for d in dirnames if d not in {"__pycache__", ".git"}]
        for fn in filenames:
            if fn == ".gitkeep":
                continue
            full = os.path.join(dirpath, fn)
            try:
                if os.path.getsize(full) < min_bytes:
                    continue
            except OSError:
                continue
            if root:
                rel = os.path.relpath(full, root).replace("\\", "/")
                if rel in SCAFFOLD_FILES:
                    continue
            return True
    return False


def check_legacy_names(root):
    legacy = []
    for dirpath, dirnames, filenames in os.walk(root):
        if ".git" in dirpath.split(os.sep):
            continue
        for name in dirnames + filenames:
            if re.match(r"^(N[0-8]-|Word_Version|LaTeX_Version)", name):
                legacy.append(os.path.relpath(os.path.join(dirpath, name), root))
    return legacy


# ---------------------------------------------------------------- 升级自愈（旧版遗留迁移）
try:  # 容错：项目内旧副本可能缺 legacy_names.py，缺时按无遗留处理（init 已同步复制配套模块）
    from legacy_names import LEGACY_EMPTY_DIRS, LEGACY_RENAME, LEGACY_STATE_DIR, LEGACY_DIR_MOVES  # 旧名映射（lint 豁免）
except ImportError:
    LEGACY_EMPTY_DIRS, LEGACY_RENAME = {}, {}
    LEGACY_DIR_MOVES = {}
    LEGACY_STATE_DIR = "00" + "_State"  # 与 legacy_names.py 同义；lint 红线要求不出现字面旧名


def plan_migration(root):
    """扫描旧版遗留（旧状态目录、旧文件名、旧节点首页目录、重复空目录），返回迁移计划（不执行）。"""
    actions = []
    old_state = os.path.join(root, LEGACY_STATE_DIR)
    if os.path.isdir(old_state):
        if not os.path.isdir(os.path.join(root, STATE_DIR)):
            actions.append(f"迁移目录 {LEGACY_STATE_DIR} -> {STATE_DIR}")
        else:
            actions.append(f"合并目录 {LEGACY_STATE_DIR} -> {STATE_DIR}（缺失文件补齐，不覆盖）")
    old_nodes = os.path.join(root, STATE_DIR, "nodes")
    if not os.path.isdir(old_nodes):
        old_nodes = os.path.join(root, LEGACY_STATE_DIR, "nodes")
    if os.path.isdir(old_nodes):
        for nid, info in NODES.items():
            old_dir = f"{nid}-{info['dir']}"
            oldp = os.path.join(old_nodes, old_dir)
            if os.path.isdir(oldp) and not os.path.isdir(node_homepage(root, nid)):
                actions.append(f"迁移节点首页目录 nodes/{old_dir} -> nodes/{info['dir']}")
    for old, new in LEGACY_RENAME.items():
        oldp, newp = os.path.join(root, old), os.path.join(root, new)
        if os.path.exists(oldp) and not os.path.exists(newp):
            actions.append(f"重命名文件 {old} -> {new}")
    # 目录级迁移：旧目录有内容就搬过去（不覆盖同名），搬空后删除空壳；
    # 空壳（连占位都没有）也计划删除，否则永远留在项目里
    for old, new in LEGACY_DIR_MOVES.items():
        oldp = os.path.join(root, old)
        if os.path.isdir(oldp) and os.listdir(oldp):
            actions.append(f"迁移旧目录 {old} -> {new}")
        elif os.path.isdir(oldp):
            actions.append(f"删除空目录 {old}")
    for d in LEGACY_EMPTY_DIRS:
        oldp = os.path.join(root, d)
        if os.path.isdir(oldp) and not os.listdir(oldp):
            actions.append(f"删除空目录 {d}")
    return actions


def _relock_external_refs(root):
    """目录迁移把文件搬进 External/refs/ 后重建锁定基线。

    迁移落进只读引用区的文件不在 refs.lock.json 里的话，check 会把它们全部
    判成"未经 add 就放进引用区"（TAMPERED）——升级自愈反而制造基线漂移。
    """
    mod = None
    try:
        import state_isolation  # 同目录门禁接入层，仓库与项目内副本都在
        mod = state_isolation.load_iso_module(root)
    except Exception:
        mod = None
    if mod is not None:
        try:
            from pathlib import Path
            mod.cmd_lock(Path(root))
            return
        except Exception:
            pass
    print("[state_utils] ⚠ 迁移文件已进入 External/refs/，但锁定基线未能自动重建；"
          "请运行 python scripts/external_isolation.py lock --root . 完成锁定。",
          file=sys.stderr)


def apply_migration(root, actions):
    for action in actions:
        if action.startswith("迁移目录"):
            old, new = os.path.join(root, LEGACY_STATE_DIR), os.path.join(root, STATE_DIR)
            if os.path.isdir(old) and not os.path.isdir(new):
                os.rename(old, new)
        elif action.startswith("合并目录"):
            old, new = os.path.join(root, LEGACY_STATE_DIR), os.path.join(root, STATE_DIR)
            if os.path.isdir(old) and os.path.isdir(new):
                for dirpath, _, filenames in os.walk(old):
                    rel = os.path.relpath(dirpath, old)
                    for f in filenames:
                        src = os.path.join(dirpath, f)
                        dst = os.path.join(new, rel, f)
                        if not os.path.exists(dst):
                            os.makedirs(os.path.dirname(dst), exist_ok=True)
                            shutil.move(src, dst)
                for dirpath, dirnames, filenames in os.walk(old, topdown=False):
                    if not dirnames and not filenames:
                        os.rmdir(dirpath)
                if os.path.isdir(old) and not os.listdir(old):
                    os.rmdir(old)
        elif action.startswith("迁移节点首页目录"):
            parts = action.split(" -> ")
            old = os.path.join(root, STATE_DIR, parts[0].split(" ", 1)[1])
            new = os.path.join(root, STATE_DIR, parts[1])
            if os.path.isdir(old) and not os.path.isdir(new):
                os.makedirs(os.path.dirname(new), exist_ok=True)
                os.rename(old, new)
        elif action.startswith("迁移旧目录"):
            # 目录级迁移：保留相对结构，不覆盖同名文件，搬空后删旧壳。
            # 典型场景 Material/similar_papers/ → External/refs/papers/
            parts = action.split(" -> ")
            old = os.path.join(root, parts[0].split(" ", 1)[1])
            new = os.path.join(root, parts[1])
            if os.path.isdir(old):
                moved, skipped = 0, []
                for dirpath, _, filenames in os.walk(old):
                    rel = os.path.relpath(dirpath, old)
                    for f in filenames:
                        if f.lower() == ".gitkeep":
                            # 占位标记不是资料：不迁移（新目标已有自己的占位），随旧壳消失
                            continue
                        src = os.path.join(dirpath, f)
                        dst = os.path.join(new, "" if rel == "." else rel, f)
                        if os.path.exists(dst):
                            # 同名冲突：留在旧目录并明确告知（静默跳过 = 用户不知道数据在哪）
                            skipped.append(os.path.relpath(src, root))
                            continue
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        shutil.move(src, dst)
                        moved += 1
                # 自底向上清壳：以磁盘实况为准（walk 的 dirnames 快照在删除子目录后会失真，
                # 旧实现"if not dirnames"会因陈旧快照漏删含空子目录的父壳）。
                for dirpath, _, _ in os.walk(old, topdown=False):
                    for name in os.listdir(dirpath):
                        if name.lower() == ".gitkeep":
                            os.remove(os.path.join(dirpath, name))
                    if not os.listdir(dirpath):
                        os.rmdir(dirpath)
                if skipped:
                    print(f"[state_utils] ⚠ {len(skipped)} 个文件因目标同名未迁移，仍留在 "
                          f"{parts[0].split(' ', 1)[1]}：")
                    for s in skipped[:10]:
                        print(f"  - {s}")
                    if len(skipped) > 10:
                        print(f"  …（另有 {len(skipped) - 10} 个）")
                    print("  请人工比对合并后删除旧目录；或重命名目标文件后重跑 upgrade-heal。")
                # 搬进只读引用区的文件必须进入锁定基线，否则 check 判 TAMPERED
                if moved and parts[1].replace("\\", "/").startswith("External/refs"):
                    _relock_external_refs(root)
        elif action.startswith("重命名文件"):
            parts = action.split(" -> ")
            old = os.path.join(root, parts[0].split(" ", 1)[1])
            new = os.path.join(root, parts[1])
            if os.path.exists(old) and not os.path.exists(new):
                os.makedirs(os.path.dirname(new), exist_ok=True)
                os.rename(old, new)
        elif action.startswith("删除空目录"):
            d = os.path.join(root, action.split(" ", 1)[1])
            if os.path.isdir(d) and not os.listdir(d):
                os.rmdir(d)
    # 迁移后修复 JSON/文档中的旧引用（旧状态目录名 -> 新目录名）
    for rel in (STATE_FILE, REGISTRY_FILE, DASHBOARD_FILE):
        p = os.path.join(root, rel)
        if os.path.isfile(p):
            text = open(p, "r", encoding="utf-8").read()
            if LEGACY_STATE_DIR in text:
                save_text_atomic(p, text.replace(LEGACY_STATE_DIR, STATE_DIR))


def cmd_upgrade_heal(args):
    """升级自愈：检测旧版遗留 → 迁移修复 → 补建 → 复检（自动纠正，杜绝旧版 bug 残留）。"""
    root = os.path.abspath(args.dir)
    has_state = os.path.exists(os.path.join(root, STATE_FILE))
    has_old = os.path.exists(os.path.join(root, LEGACY_STATE_DIR, "decision_log.json"))
    if not has_state and not has_old:
        sys.exit(f"[state_utils] 未找到项目状态（{STATE_DIR}/ 或旧版状态目录），请先 init")
    print(f"[state_utils] upgrade-heal: {root}")
    mig = plan_migration(root)
    if not mig:
        print("[state_utils] 未发现旧版遗留，无需迁移。")
    for a in mig:
        print(f"  - {a}")
    if not args.apply:
        print("[state_utils] 预览模式：未修改文件。确认后追加 --apply。")
        return
    apply_migration(root, mig)
    print(f"[state_utils] 迁移完成（{len(mig)} 项）。")
    # 补建（复用 project-repair 的 apply 路径）
    cmd_project_repair(argparse.Namespace(dir=args.dir, apply=True, source=args.source))
    # skill_version 同步：老项目 meta 里记的是升级前的版本（实测见 1.8.0），
    # 不更新会让"是否已迁移"永远判错，也让 project-audit 的版本一致性检查失效。
    bump = _sync_skill_version(root)
    if bump.get("changed"):
        print(f"[state_utils] skill_version: {bump['from']} -> {bump['to']}")
    # 复检
    print("[state_utils] === 复检（project-audit）===")
    cmd_project_audit(argparse.Namespace(dir=args.dir, source=args.source))


def _sync_skill_version(root):
    """把 meta.skill_version 升到当前插件版本（幂等）。"""
    try:
        state = load_state(root)
    except (OSError, ValueError) as exc:
        return {"changed": False, "error": str(exc)}
    meta = state.setdefault("meta", {})
    old = meta.get("skill_version")
    if old == CURRENT_SKILL_VERSION:
        return {"changed": False, "from": old, "to": CURRENT_SKILL_VERSION}
    meta["skill_version"] = CURRENT_SKILL_VERSION
    save_state(root, state)
    return {"changed": True, "from": old, "to": CURRENT_SKILL_VERSION}


def check_state_authenticity(root):
    """状态真实性检查：识别"手工伪造状态文件（绕过 state_utils.py CLI）"。容错读取，不崩溃。"""
    problems = []
    path = os.path.join(root, STATE_FILE)
    if not os.path.isfile(path):
        return ["缺少 state/decision_log.json"]
    state = load_json(path)
    if not isinstance(state, dict):
        return ["decision_log 不是合法对象"]
    meta = state.get("meta") or {}
    if meta.get("generator") != "state_utils.py init":
        problems.append("decision_log 缺少 generator 标记（疑似手工创建状态，未走 init）")
    nodes = state.get("nodes") or {}
    missing_nodes = [nid for nid in NODES if nid not in nodes]
    if missing_nodes:
        problems.append(f"状态缺少节点定义: {missing_nodes}")
    if state.get("_schema") != "2.0":
        problems.append(f"schema 不是 2.0: {state.get('_schema')}")
    return problems


def check_executor_evidence(root):
    """执行者证据检查（防内联代做）：节点 completed/in_progress 必须有其执行 Agent 的 result.json。
    主 agent 不派发子 Agent 而直接标完成时，子 Agent 不会写 result.json → 此处标记疑似绕过派发。"""
    state = load_json(os.path.join(root, STATE_FILE))
    if not isinstance(state, dict):
        return []
    nodes = state.get("nodes") or {}
    missing = []
    for nid, info in NODES.items():
        if nid == "N0":
            continue
        status = (nodes.get(nid) or {}).get("status")
        if status not in {"completed", "in_progress", "review_pending"}:
            continue
        executor = info["executor"]
        result_file = os.path.join(root, STATE_DIR, "agents", executor, "result.json")
        if not os.path.isfile(result_file):
            missing.append({"node": nid, "executor": executor, "status": status,
                            "reason": f"节点 {nid} 状态={status} 但执行 Agent {executor} 无 result.json 证据（疑似主 agent 内联代做/绕过派发；子 Agent 收工必须写 state/agents/<id>/result.json）"})
    return missing


def check_unreviewed_completion(root):
    """审阅-修改循环完整性（防跳过审阅）：节点 completed 但门禁未通过 → 未审阅即完成。

    合法路径只有一条：执行 → 独立审阅 → PASS 完成 / FAIL → 修改（加载对应 skill）→ 再审阅。

    检查**节点声明的全部门禁**（NODES[nid]["gates"]），不只是 REVIEW_GATE 那一个：
    原实现只查 REVIEW_GATE，于是 N6 的 B1、N7 的 B1/W2、N8 的 A3/W2 等在
    "节点已 completed 但专项门禁 pending"时完全查不出来。
    跳过 H 类（人工确认，按设计可长期 pending）与 S<n>-*（每轮动态产生）。
    """
    state = load_json(os.path.join(root, STATE_FILE))
    if not isinstance(state, dict):
        return []
    nodes, gates = state.get("nodes", {}), state.get("gates", {})
    missing = []
    for nid, info in NODES.items():
        if nid == "N0":
            continue
        if (nodes.get(nid) or {}).get("status") != "completed":
            continue
        declared = list(info.get("gates") or [])
        rg = REVIEW_GATE.get(nid)
        if rg and rg not in declared:
            declared.append(rg)
        for gate_id in declared:
            if not gate_id or gate_id.startswith(("H", "S")):
                continue
            g = gates.get(gate_id) or {}
            if g.get("status") not in {"PASS", "auto_passed", "confirmed"}:
                missing.append({"node": nid, "gate": gate_id,
                                "gate_status": g.get("status", "pending"),
                                "reason": f"节点 {nid} 已 completed 但门禁 {gate_id} 未通过"
                                          f"（{g.get('status', 'pending')}）——疑似跳过'审阅→修改→再审阅'循环"})
    return missing


def check_premature_progression(root):
    """阶段联动完整性（防"阶段不完全/修改不完善就推进下一步"）：非 pending 节点的上游必须 completed 且审阅门禁已过。
    用于检测绕过 node-start 校验（手工改状态/跳过审阅循环）的推进。"""
    state = load_json(os.path.join(root, STATE_FILE))
    if not isinstance(state, dict):
        return []
    nodes, gates = state.get("nodes", {}), state.get("gates", {})
    problems = []
    for nid, info in NODES.items():
        if nid == "N0":
            continue
        status = (nodes.get(nid) or {}).get("status", "pending")
        if status in {"pending", "not_applicable"}:
            continue
        for up_node, up_name in UPSTREAM.get(nid, []):
            up_status = (nodes.get(up_node) or {}).get("status", "pending")
            # 上游显式 not_applicable 视为已满足（与 state_guard.check_upstream 同口径）
            if up_status == "not_applicable":
                continue
            if up_status != "completed":
                problems.append({"node": nid, "node_status": status, "upstream": up_node,
                                 "upstream_status": up_status,
                                 "reason": f"节点 {nid} 已推进（{status}）但上游 {up_node}({up_name}) 未 completed——阶段不完全即推进"})
            up_gate = REVIEW_GATE.get(up_node)
            if up_gate and (gates.get(up_gate) or {}).get("status") not in {"PASS", "auto_passed", "confirmed"}:
                problems.append({"node": nid, "node_status": status, "upstream": up_node, "gate": up_gate,
                                 "gate_status": (gates.get(up_gate) or {}).get("status", "pending"),
                                 "reason": f"节点 {nid} 已推进（{status}）但上游 {up_node} 审阅门禁 {up_gate} 未通过——上游修改不完善即推进"})
    return problems


def _read_skill_version():
    """P1-28：从 pyproject.toml 读取当前版本（单一事实源），避免这里的常量漂移。

    原实现硬编码 1.5.0 且注释声称 lint 核对，实际 lint 里根本没有这个检查。
    """
    try:
        import re as _re
        pj = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                          "pyproject.toml")
        with open(pj, "r", encoding="utf-8") as fh:
            m = _re.search(r'^version\s*=\s*"([^"]+)"', fh.read(), _re.MULTILINE)
        if m:
            return m.group(1)
    except OSError:
        pass
    return "2.0.0"


CURRENT_SKILL_VERSION = _read_skill_version()


def _ver_tuple(v):
    parts = str(v).split(".")
    try:
        return tuple(int(p) for p in parts[:3])
    except ValueError:
        return None


def check_h_gate_consistency(root):
    """H 门禁一致性（防"人工确认未过即收尾"）：节点 completed 但其 H1/H2/H3 人工确认门禁仍 pending。
    auto_passed 是合法待追认态（auto-check 已核查、等人工 h-confirm 追认，可在节点完成后追认）；只有完全未处理
    （pending）且节点已 completed 才算违规。事故实例：N7 early_stop 完成但 H3（论文整体人工确认）保持 pending。"""
    state = load_json(os.path.join(root, STATE_FILE))
    if not isinstance(state, dict):
        return []
    nodes, gates = state.get("nodes", {}), state.get("gates", {})
    problems = []
    for nid, info in NODES.items():
        if nid == "N0":
            continue
        if (nodes.get(nid) or {}).get("status") != "completed":
            continue
        for h in ("H1", "H2", "H3"):
            if h not in info.get("gates", []):
                continue
            g = gates.get(h) or {}
            if g.get("status") not in {"PASS", "confirmed", "auto_passed"}:
                problems.append({"node": nid, "gate": h, "gate_status": g.get("status", "pending"),
                                 "reason": f"节点 {nid} 已 completed 但人工确认门禁 {h} 完全未处理"
                                           f"（{g.get('status', 'pending')}）——不允许'未人工确认即收尾'；"
                                           f"{h} 需 auto-check 核查或用户 h-confirm 追认"})
    return problems


def check_engine_legacy(root):
    """引擎版本遗留（防旧版引擎/旧副本产物混入）：扫描 state 记录中出现的 skill 版本，
    低于当前插件版本 → 标记 legacy。旧引擎评审缺少 MCP 必调/知识卡片/executor 证据等新门禁，
    其评审结论不得再作为有效依据。事故实例：项目 skills_read 为 mm-latex-writing@1.3.0。"""
    current = _ver_tuple(CURRENT_SKILL_VERSION)
    findings = []
    pattern = re.compile(r"mm-[\w-]+@(\d+(?:\.\d+){1,2})")
    for dirpath, _dirs, files in os.walk(os.path.join(root, STATE_DIR)):
        for fn in files:
            if not fn.endswith((".md", ".json")):
                continue
            path = os.path.join(dirpath, fn)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    text = f.read()
            except (OSError, UnicodeDecodeError):
                continue
            for m in pattern.finditer(text):
                ver = _ver_tuple(m.group(1))
                if ver and ver < current:
                    findings.append({"file": os.path.relpath(path, root), "skill": m.group(0),
                                     "version": m.group(1), "current": CURRENT_SKILL_VERSION,
                                     "reason": f"检测到旧版引擎产物 {m.group(0)}（当前插件版本 {CURRENT_SKILL_VERSION}）——"
                                               f"由旧版引擎/旧副本产生，缺少 MCP 必调/知识卡片/executor 证据等新门禁，"
                                               f"相关评审结论不可作为有效依据"})
    seen, uniq = set(), []
    for f in findings:
        key = (f["file"], f["skill"])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(f)
    return uniq


def _parse_review_ts(s):
    """解析审阅记录时间（仅接受带时区标识的 Z / +hh:mm，统一转 UTC aware；裸本地时间跳过避免时区误判）。"""
    from datetime import datetime, timezone, timedelta
    s = s.strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?)(Z|[+-]\d{2}:?\d{2})$", s)
    if not m:
        return None
    base, tz = m.group(1), m.group(2)
    try:
        dt = datetime.strptime(base, "%Y-%m-%dT%H:%M:%S") if ":" in base[11:] else datetime.strptime(base, "%Y-%m-%dT%H:%M")
    except ValueError:
        try:
            dt = datetime.strptime(base, "%Y-%m-%dT%H:%M")
        except ValueError:
            return None
    if tz == "Z":
        return dt.replace(tzinfo=timezone.utc)
    sign = 1 if tz[0] == "+" else -1
    tz = tz[1:].replace(":", "")
    return dt.replace(tzinfo=timezone(timedelta(hours=sign * int(tz[:2]), minutes=sign * int(tz[2:])))).astimezone(timezone.utc)


def check_review_timeline(root):
    """评审-产物时间线（防"评审对象非最终交付物"）：节点审阅记录的最新时间早于最终论文 PDF（main.pdf 优先）mtime
    → 评审结论对不上最终产物，评审无效，必须对最终版本重评。事故实例：评审 8/18T23:45Z 打 9.0，
    最终 build/main.pdf 次日才生成。"""
    from datetime import datetime, timezone
    reviews = []
    pat = re.compile(r"^\|\s*(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(Z|[+-]\d{2}:?\d{2}))\s*\|")
    nodes_dir = os.path.join(root, STATE_DIR, "nodes")
    if os.path.isdir(nodes_dir):
        for dirpath, _dirs, files in os.walk(nodes_dir):
            for fn in files:
                if not fn.endswith(".md"):
                    continue
                path = os.path.join(dirpath, fn)
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        for ln in f:
                            m = pat.match(ln)
                            if m:
                                ts = _parse_review_ts(m.group(1))
                                if ts is not None:
                                    reviews.append(ts)
                except (OSError, UnicodeDecodeError):
                    continue
    if not reviews:
        return []
    latest_review = max(reviews)
    candidates = []
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".git", "node_modules", ".venv", "__pycache__")]
        for fn in files:
            if fn.endswith(".pdf"):
                candidates.append(os.path.join(dirpath, fn))
    if not candidates:
        return []
    latest_pdf = max(candidates, key=os.path.getmtime)
    pdf_mtime = datetime.fromtimestamp(os.path.getmtime(latest_pdf), tz=timezone.utc)
    if pdf_mtime > latest_review:
        return [{"latest_review_at": latest_review.isoformat(),
                 "latest_pdf": os.path.relpath(latest_pdf, root), "pdf_mtime": pdf_mtime.isoformat(),
                 "reason": f"最终论文产物 {os.path.relpath(latest_pdf, root)} 修改时间（{pdf_mtime.isoformat()}）晚于最后审阅时间"
                           f"（{latest_review.isoformat()}）——评审对象不是最终交付物，现有评审结论（含评分）对最终版本无效；"
                           f"必须对最终产物重新执行 N7/N8 评审"}] 
    return []


def _gate_events_for_audit(root):
    """校验门禁事件流哈希链（审计门禁是否被静默改写）。

    fail-closed：校验器本身出错**不能**当成"链完好"——那正好是攻击者想要的
    （让校验器崩掉即可绕过防篡改判据）。审计发现的 fail-open 缺陷。
    """
    try:
        from state_events import verify_chain
        return verify_chain(root)
    except Exception as exc:  # noqa: BLE001 - 校验失败必须显式暴露
        return {"intact": False, "count": 0,
                "broken_at": f"校验器异常: {type(exc).__name__}: {exc}"}


def _exemptions_for_audit(root):
    """汇总门禁豁免次数。

    覆盖三类留痕通道（审计发现后两类此前只写不读，豁免等于可以静默发生）：
      ① exemptions.jsonl —— --allow-missing-mcp / lineage / empty-artifacts；
      ② decision_log.meta.prereq_skips —— --skip-prereq；
      ③ decision_log.nodes[*].skill_routing_waived —— --no-skill-routing。
    合并后 project-audit 才能回答"本项目用了多少次豁免、分别哪类"。
    """
    out = {"total": 0, "by_kind": {}, "by_node": {}, "by_channel": {}}
    try:
        from state_events import summarize_exemptions
        s = summarize_exemptions(root)
        for kind, cnt in (s.get("by_kind") or {}).items():
            out["by_kind"][kind] = out["by_kind"].get(kind, 0) + cnt
            out["total"] += cnt
        out["by_channel"]["exemptions.jsonl"] = s.get("total", 0)
    except (ImportError, Exception):
        pass
    try:
        # lenient：load_state 缺字段时走 sys.exit（SystemExit 不被 except Exception 捕获），
        # 所以必须显式宽松读，否则"状态被改坏"会让 audit 自己崩掉。
        state = load_state(root, lenient=True)
    except (OSError, ValueError, SystemExit):
        return out
    skips = (state.get("meta") or {}).get("prereq_skips") or []
    if skips:
        out["by_kind"]["skip_prereq"] = len(skips)
        out["total"] += len(skips)
        out["by_channel"]["meta.prereq_skips"] = len(skips)
        for item in skips:
            node = (item or {}).get("node") or "?"
            out["by_node"][node] = out["by_node"].get(node, 0) + 1
    waived = [nid for nid, rec in (state.get("nodes") or {}).items()
              if isinstance(rec, dict) and rec.get("skill_routing_waived")]
    if waived:
        out["by_kind"]["no_skill_routing"] = len(waived)
        out["total"] += len(waived)
        out["by_channel"]["nodes[*].skill_routing_waived"] = len(waived)
        for nid in waived:
            out["by_node"][nid] = out["by_node"].get(nid, 0) + 1
    return out


def _scan_orphans_for_audit(root):
    """project-audit 用的轻量孤儿扫描（复用 orphan-scan 的判定，不落盘）。"""
    try:
        from state_progress import _scan_orphans
        return _scan_orphans(root)
    except (ImportError, AttributeError):
        return []


def _n8_correction_closure_errors(root):
    """N8 终审的纠正留痕闭环校验（result-ingest 用；返回错误列表，空=通过）。

    node-review 是 A3 的主判定点，但 result-ingest（status=completed）是另一条能写
    "N8 完成"的路径。若不在这里补同一校验，子 Agent 交一份 completed result.json
    就能绕过 A3 的 CORRECTION_UNACKED 判据。
    """
    try:
        from state_events import summarize_corrections, unacked_corrections
    except ImportError:
        return []
    summary = summarize_corrections(root)
    errs = []
    if not summary["chain"]["intact"]:
        errs.append("纠正留痕账本哈希链断裂（CORRECTION_LEDGER_TAMPERED）——留痕被改写/删除，"
                    "A3 不能建立在不可信账本上")
    unacked = unacked_corrections(root)
    if unacked:
        listed = ", ".join(f"{c.get('correction_id')}(node={c.get('node')},agent={c.get('agent_id')})"
                           for c in unacked[:5])
        errs.append(f"CORRECTION_UNACKED：{len(unacked)} 条纠正未收到对应 Agent 回执（{listed}"
                    f"{'…' if len(unacked) > 5 else ''}）——A3 不得 PASS；"
                    f"由子 Agent 本人执行 correction-ack <correction_id> --agent <agent_id>")
    return errs


def check_correction_closure(root):
    """project-audit 的纠正留痕汇总（结构稳定，供 N8 终检与人工核对消费）。"""
    try:
        from state_events import summarize_corrections
    except ImportError:
        return {"total": 0, "acked": 0, "unacked": 0,
                "unacked_details": [], "by_node": {}, "by_type": {}, "by_delivery": {},
                "ledger_exists": False, "acks_exists": False,
                "chain": {"intact": True}, "corrupt_lines": 0,
                "ack_rule": "state_events 不可用，跳过纠正留痕校验"}
    return summarize_corrections(root)

def check_dispatch_lifecycle(root):
    """project-audit 的派发句柄汇总（含僵尸判定与并行写入冲突）。"""
    try:
        from state_events import dispatch_summary
    except ImportError:
        return {"total": 0, "by_status": {}, "running": [], "zombies": [],
                "conflicts": [], "dispatches": []}
    return dispatch_summary(root)


# ---------------------------------------------------------------- 登记台账复核 / 孤儿报告缓存核验（P1-11 / P1-12）

# 与 state_progress 的 ARTIFACT_REGISTRY / ORPHAN_REPORT 同路径；单独命名避免在 state_utils 的
# 星号导入链上被 state_progress 的同名常量覆盖。
ARTIFACT_REGISTRY_REPORT = os.path.join(REPORTS_DIR, "artifacts-registry.json")
ORPHAN_SCAN_REPORT = os.path.join(REPORTS_DIR, "orphan-files.json")
_REGISTRY_REL = ARTIFACT_REGISTRY_REPORT.replace(os.sep, "/")


def check_artifact_registry_drift(root):
    """复核产物登记台账：登记项是否仍与磁盘一致（弥补台账此前无消费者、sha256 从不复核的缺口）。

    台账由 ``state_nodes._auto_register_outputs`` / ``register-artifact`` 写入。本检查按登记时的
    sha256 复核每个 ``is_dir=False`` 条目：文件缺失 → ``missing``；文件存在但哈希不符 → ``drift``。
    目录条目没有稳定单哈希，跳过比对。单文件读取/哈希失败按缺失处理并附原因，不中断整轮审计。
    ``checked`` 统计实际完成哈希计算并比对的文件条目数（缺失/越界/台账损坏不计入）。
    """
    path = os.path.join(root, ARTIFACT_REGISTRY_REPORT)
    result = {"registry_exists": os.path.isfile(path), "checked": 0, "drift": [], "missing": []}
    if not result["registry_exists"]:
        return result  # 新项目尚未产生登记台账，属正常状态，不报 issue
    try:
        registry = load_json(path, {}) or {}
    except (OSError, ValueError) as exc:
        result["missing"].append({"path": _REGISTRY_REL,
                                  "reason": f"登记台账无法解析（{exc}），无法复核任何登记项"})
        return result
    entries = registry.get("artifacts") if isinstance(registry, dict) else None
    if not isinstance(entries, list):
        result["missing"].append({"path": _REGISTRY_REL,
                                  "reason": "登记台账缺少 artifacts 数组（格式损坏），无法复核任何登记项"})
        return result
    for entry in entries:
        if not isinstance(entry, dict):
            result["missing"].append({"path": "-", "reason": "登记项不是对象（台账被改写）"})
            continue
        rel = str(entry.get("path") or "").strip()
        node = entry.get("node")
        if not rel:
            result["missing"].append({"path": "-", "node": node, "reason": "登记项缺少 path（台账被改写）"})
            continue
        if entry.get("is_dir"):
            continue  # 目录没有稳定单哈希，跳过哈希比对
        full = os.path.abspath(os.path.join(root, rel))
        if not (full == root or full.startswith(root + os.sep)):
            result["missing"].append({"path": rel, "node": node, "reason": "登记路径越界（不在项目目录内）"})
            continue
        if not os.path.exists(full):
            result["missing"].append({"path": rel, "node": node, "reason": "登记产物不存在（已删除）"})
            continue
        if not os.path.isfile(full):
            result["missing"].append({"path": rel, "node": node, "reason": "登记为文件但当前不是普通文件（已被替换为目录或特殊文件）"})
            continue
        expected = entry.get("sha256")
        if not expected:
            result["missing"].append({"path": rel, "node": node,
                                      "reason": "登记项缺少 sha256，无法校验完整性"})
            continue
        try:
            actual = sha256_of(full)
        except (OSError, ValueError) as exc:
            result["missing"].append({"path": rel, "node": node,
                                      "reason": f"读取/计算哈希失败: {exc}"})
            continue
        result["checked"] += 1
        expected = str(expected)
        if actual != expected:
            result["drift"].append({"path": rel, "node": node,
                                    "registered_sha256": expected[:12],
                                    "actual_sha256": actual[:12],
                                    "reason": "产物被改动或替换，登记已过期"})
    return result


def _check_orphan_report_cache(root, fresh_orphans):
    """比对落盘的孤儿扫描报告（orphan-files.json）与本次重算结果（重算结果仍是权威来源）。

    该文件此前只有写入方、没有读者。这里只做一致性核验，不回写缓存、不改重算逻辑。
    """
    path = os.path.join(root, ORPHAN_SCAN_REPORT)
    if not os.path.isfile(path):
        return {"cached": False}
    try:
        cached = load_json(path, {}) or {}
        cached_orphans = cached.get("orphans") if isinstance(cached, dict) else None
        if not isinstance(cached_orphans, list):
            raise ValueError("缓存报告缺少 orphans 数组")
    except (OSError, ValueError) as exc:
        return {"cached": False, "error": f"缓存报告无法读取: {exc}"}
    fresh = {str(p).replace("\\", "/") for p in fresh_orphans}
    cached_set = {str(p).replace("\\", "/") for p in cached_orphans}
    new_orphans = sorted(fresh - cached_set)      # 磁盘上新增、缓存未记录
    resolved_orphans = sorted(cached_set - fresh)  # 缓存记录、磁盘现状已不再孤立
    report = {"cached": True, "stale": bool(new_orphans or resolved_orphans),
              "scanned_at": cached.get("scanned_at")}
    if report["stale"]:
        report["diff"] = {"new_orphans": new_orphans, "resolved_orphans": resolved_orphans,
                          "new_orphans_count": len(new_orphans),
                          "resolved_orphans_count": len(resolved_orphans)}
    return report


def cmd_project_audit(args):
    root = os.path.abspath(args.dir)
    report = {"project": root, "audited_at": now_iso()}
    if not os.path.exists(os.path.join(root, STATE_FILE)):
        report["initialized"] = False
        report["summary"] = {"healthy": False, "issues": ["项目未初始化：缺少 state/decision_log.json，请先运行 init"]}
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    report["initialized"] = True
    report["state_authenticity"] = check_state_authenticity(root)
    report["executor_evidence_missing"] = check_executor_evidence(root)
    report["unreviewed_completion"] = check_unreviewed_completion(root)
    report["premature_progression"] = check_premature_progression(root)
    authentic = not report["state_authenticity"]
    if authentic:
        report["problem_lock"] = audit_problem_lock(root, args.source)
        report["structure"] = check_structure(root)
        report["node_homepages_missing"] = check_node_homepages(root)
        report["registry"] = check_registry_state(root)
        consistency = check_state_artifact_drift(root)
        report["state_artifact_drift"] = consistency["drift"]
        report["unregistered_artifacts"] = consistency["unregistered"]
    else:
        report["problem_lock"] = audit_problem_lock(root, args.source)
        report["structure"] = check_structure(root)
        report["node_homepages_missing"] = check_node_homepages(root)
        report["registry"] = {"exists": os.path.isfile(os.path.join(root, REGISTRY_FILE)),
                              "inconsistencies": [], "skipped": "状态非标准，跳过 registry/状态-产物一致性检查"}
        report["state_artifact_drift"] = []
        report["unregistered_artifacts"] = []
    report["legacy_names"] = check_legacy_names(root)
    report["h_gate_consistency"] = check_h_gate_consistency(root)
    report["engine_legacy"] = check_engine_legacy(root)
    report["review_timeline"] = check_review_timeline(root)
    # 2.0.0：孤儿文件扫描入审计（此前 orphan-scan 是独立命令、无人调用）。
    # 找出既不在任何节点产物目录、也未登记入库的散落文件。
    report["orphan_files"] = _scan_orphans_for_audit(root)
    # P1-12：orphan-files.json 此前只写不读。重算结果仍是权威来源，缓存只做一致性核验。
    report["orphan_report"] = _check_orphan_report_cache(root, report["orphan_files"])
    # P1-11：artifacts-registry 此前无消费者、sha256 从不复核。按登记哈希复核磁盘现状。
    report["artifact_registry"] = check_artifact_registry_drift(root)
    # 2.0.0：门禁事件流完整性 + 豁免统计（门禁是否被静默绕过/篡改）
    report["gate_events"] = _gate_events_for_audit(root)
    report["exemptions"] = _exemptions_for_audit(root)
    # 2.0.0 纠正留痕闭环 + 派发句柄生命周期（对应「后台并行派发与运行中纠正协议」）：
    # 此前 corrections.jsonl / dispatch.json 只有文档承诺、无写入方也无消费者（纸面协议）。
    report["corrections"] = check_correction_closure(root)
    report["dispatch"] = check_dispatch_lifecycle(root)
    # 技能路由健康度（skill-audit 的批量版）：逐节点核对
    #   ① 有没有清单；② 清单是否陈旧（比 skill 库旧）；③ required_skills 是否 ⊆ must_load。
    # 原来 `skill-audit` 只是"给一个节点、传 --skills、比字符串"，与 node-finish 内联的
    # 校验重复，导致它成了零调用点的孤儿命令。这里改成项目级体检，才有独立价值。
    report["skill_routing"] = check_skill_routing_health(root)
    # 跨 Agent 请求单：open/blocking 是硬阻断项，stale 是"主 Agent 忘了处理"的提示。
    # 与 corrections 并列输出——两者都是"跨 Agent 协调是否闭环"的证据。
    try:
        from state_requests import summarize_requests
        report["requests"] = summarize_requests(root)
    except Exception as exc:  # noqa: BLE001 - 汇总失败不该让整个 audit 崩
        report["requests"] = {"error": str(exc)}
    issues = []
    if report["state_authenticity"]:
        issues.append("状态文件非标准（疑似绕过 CLI 手工创建）")
    if report["executor_evidence_missing"]:
        issues.append("疑似内联代做：节点已推进但执行 Agent 无 result.json 证据（" +
                      ", ".join(f"{m['node']}→{m['executor']}" for m in report["executor_evidence_missing"]) + "）")
    if report["unreviewed_completion"]:
        issues.append("未审阅即完成（跳过审阅-修改循环）：" +
                      ", ".join(f"{m['node']}（{m['gate']}={m['gate_status']}）" for m in report["unreviewed_completion"]))
    if report["premature_progression"]:
        issues.append("阶段不完全即推进（上游未完成/未审阅）：" +
                      ", ".join(f"{m['node']}←{m['upstream']}" for m in report["premature_progression"]))
    if report["problem_lock"]["drift"]:
        issues.append("题目事实锁定缺失或漂移")
    if report["structure"]["missing_dirs"] or report["structure"]["missing_files"]:
        issues.append("标准结构缺失")
    # 技能路由体检必须影响 healthy 结论——原来只写进 JSON，issues 从不引用它，
    # 等于"新增体检对健康判定零影响"（审计发现的死字段）。
    _sr = report.get("skill_routing") or {}
    if _sr.get("ok") is False:
        _bits = []
        if _sr.get("missing_manifest"):
            _bits.append(f"缺清单 {','.join(_sr['missing_manifest'])}")
        if _sr.get("not_covering_required"):
            _bits.append("required 未覆盖 " + ",".join(m["node"] for m in _sr["not_covering_required"]))
        if _sr.get("stale"):
            _bits.append(f"清单陈旧 {len(_sr['stale'])} 个节点")
        issues.append("技能路由不健康：" + "；".join(_bits))
    if report["node_homepages_missing"]:
        issues.append("节点首页缺失")
    if not report["registry"]["exists"] or report["registry"]["inconsistencies"]:
        issues.append("registry 缺失或不一致")
    if report["state_artifact_drift"]:
        issues.append("状态-产物不一致（completed 但产物缺失）")
    if report["legacy_names"]:
        issues.append("旧命名残留")
    if report["h_gate_consistency"]:
        issues.append("人工确认门禁未过即收尾（" +
                      ", ".join(f"{m['node']}→{m['gate']}={m['gate_status']}" for m in report["h_gate_consistency"]) + "）")
    if report["engine_legacy"]:
        issues.append("旧版引擎产物混入（" +
                      ", ".join(sorted({m['version'] for m in report['engine_legacy']})) +
                      " < 当前 " + CURRENT_SKILL_VERSION + "，相关评审结论无效）")
    if report["review_timeline"]:
        issues.append("评审对象非最终产物（" +
                      ", ".join(m["latest_pdf"] for m in report["review_timeline"]) + " 晚于最后审阅，必须重评）")
    if report["orphan_files"]:
        issues.append(f"散落文件未入库（{len(report['orphan_files'])} 个）："
                      + ", ".join(report["orphan_files"][:5])
                      + ("…" if len(report["orphan_files"]) > 5 else "")
                      + "（移入对应节点产物目录并登记，或确认属源码/配置后豁免）")
    artifact_registry = report["artifact_registry"]
    if artifact_registry["drift"] or artifact_registry["missing"]:
        findings = artifact_registry["drift"] + artifact_registry["missing"]
        detail = []
        for d in artifact_registry["drift"][:5]:
            detail.append(f"{d.get('path')}（登记 {d['registered_sha256']}… / 实际 {d['actual_sha256']}…）")
        for m in artifact_registry["missing"][:5]:
            detail.append(f"{m.get('path')}（{m.get('reason', '未知原因')}）")
        issues.append(f"产物被改动或替换，登记已过期（artifacts-registry 复核：哈希漂移 "
                      f"{len(artifact_registry['drift'])} 项、缺失 {len(artifact_registry['missing'])} 项）："
                      + "、".join(detail) + ("…" if len(findings) > 5 else "")
                      + "；请恢复产物或重新登记（register-artifact）后重跑 project-audit")
    orphan_report = report["orphan_report"]
    if orphan_report.get("error"):
        issues.append(f"缓存的孤儿扫描报告无法读取（{orphan_report['error']}），请重跑 orphan-scan --apply 重建")
    if orphan_report.get("stale"):
        diff = orphan_report.get("diff") or {}
        new_orphans = diff.get("new_orphans") or []
        resolved = diff.get("resolved_orphans") or []
        detail = []
        if new_orphans:
            detail.append("磁盘已新增孤儿 " + ", ".join(new_orphans[:3])
                          + ("…" if len(new_orphans) > 3 else ""))
        if resolved:
            detail.append("缓存记录的孤儿已消失 " + ", ".join(resolved[:3])
                          + ("…" if len(resolved) > 3 else ""))
        issues.append("缓存的孤儿扫描报告已过期（磁盘现状与缓存不一致），请重跑 orphan-scan --apply"
                      f"（缓存 scanned_at={orphan_report.get('scanned_at')}）：" + "；".join(detail))
    if not report["gate_events"].get("intact", True):
        issues.append(f"门禁事件流哈希链断裂（{report['gate_events'].get('broken_at')}）"
                      f"——门禁历史被改动，评审结论不可信")
    if report["exemptions"].get("total", 0) > 0:
        issues.append(f"存在 {report['exemptions']['total']} 次门禁豁免"
                      f"（{report['exemptions'].get('by_kind', {})}）——"
                      f"豁免的 PASS 不等同于真通过，需人工复核")
    corrections = report["corrections"]
    if not corrections.get("chain", {}).get("intact", True):
        issues.append("纠正留痕账本哈希链断裂（CORRECTION_LEDGER_TAMPERED）——"
                      "corrections.jsonl / correction-acks.jsonl 被事后改写或删除，"
                      "A3 的纠正闭环判据不可信")
    elif corrections.get("unacked", 0) > 0:
        detail = "、".join(
            f"{c.get('correction_id')}(node={c.get('node')},agent={c.get('agent_id')})"
            for c in (corrections.get("unacked_details") or [])[:5])
        issues.append(f"CORRECTION_UNACKED：{corrections['unacked']} 条纠正未收到对应 Agent 回执"
                      f"（{detail}{'…' if corrections['unacked'] > 5 else ''}）——A3 不得 PASS，"
                      f"由子 Agent 本人 correction-ack 收口")
    dispatch = report["dispatch"]
    if dispatch.get("zombies"):
        names = "、".join(
            f"{d.get('agentId')}(node={d.get('node')},idle={d.get('age_s')}s>{d.get('ttl_s')}s)"
            for d in dispatch["zombies"][:5])
        issues.append(f"派发句柄僵尸：{len(dispatch['zombies'])} 个 running 记录超过 ttl 无任何活动"
                      f"（{names}{'…' if len(dispatch['zombies']) > 5 else ''}）——"
                      f"确认 Agent 是否卡死；已失联的用 dispatch-close --status timeout 收尾")
    if dispatch.get("conflicts"):
        detail = "；".join(
            f"{'↔'.join(map(str, c.get('agents') or []))}（{c.get('overlaps')[0].get('first')}）"
            for c in dispatch["conflicts"][:3])
        issues.append(f"并行写入冲突：{len(dispatch['conflicts'])} 组 running Agent 声明了同一写入目标"
                      f"（{detail}）——违反「同一业务文件只允许一个写入者」，须串行化或划清写入边界")
    requests_summary = report.get("requests") or {}
    if requests_summary.get("open_blocking"):
        issues.append(
            f"REQUEST_BLOCKING：{requests_summary['open_blocking']} 条 blocking 请求单未处理"
            f"——相关节点无法完成（require_requests_resolved 会拦）。"
            f"用 request-list --blocking 查看，request-answer 或 request-close 收口")
    if requests_summary.get("stale"):
        issues.append(
            f"请求单滞留：{requests_summary['stale']} 条 open 请求超过 "
            f"{requests_summary.get('stale_hours', 24)}h 无人处理"
            f"——主 Agent 可能漏读子 Agent 的信号，用 request-list --all 复核")
    report["summary"] = {"healthy": not issues, "issues": issues}
    print(json.dumps(report, ensure_ascii=False, indent=2))


def cmd_project_repair(args):
    root = os.path.abspath(args.dir)
    if not os.path.exists(os.path.join(root, STATE_FILE)):
        sys.exit(f"[state_utils] 项目未初始化：{root}；请先运行 init")
    # lenient：修复命令要能处理被改坏的状态
    state = load_state(root, lenient=True)
    competition = state.get("competition", {})
    plan = {"project": root, "planned_at": now_iso(), "actions": [], "blocked": []}
    for d in STANDARD_DIRS:
        if not os.path.isdir(os.path.join(root, d)):
            plan["actions"].append(f"创建目录 {d}")
    files = standard_files_content(competition.get("name", ""), competition.get("year", ""),
                                   competition.get("problem", ""), competition.get("language", "zh"))
    for path in files:
        if not os.path.isfile(os.path.join(root, path)):
            plan["actions"].append(f"补建文件 {path}")
    for nid in NODES:
        if not os.path.isfile(node_homepage(root, nid)):
            plan["actions"].append(f"重建节点首页 {nid}")
    if not os.path.isfile(os.path.join(root, REGISTRY_FILE)):
        plan["actions"].append("重建 registry.json")
    for f in ("human_checkpoint.md",):
        if not os.path.isfile(os.path.join(root, STATE_DIR, f)):
            plan["actions"].append(f"补建 {STATE_DIR}/{f}")
    lock = audit_problem_lock(root, args.source)
    if not lock["exists"] or lock["drift"]:
        plan["blocked"].append("题目事实锁定缺失或漂移：需先阅读题目并用 problem_guard.py create 重新锁定（自动修复需人工/Agent 事实，不代填）")
    # 升级迁移：补建缺失的 skill-routing 清单（老项目升级后不会重跑 node-start，
    # 清单永远不生成 → 主 Agent 不知道要加载哪些专业 skill）。判定"已开工但无清单"。
    from state_defs import NODES as _N
    _state = load_state(root, lenient=True)   # 修复命令必须能读被改坏的状态
    _routing_dir = os.path.join(root, STATE_DIR, "skill-routing")
    _missing = []
    for _nid in _N:
        if _nid == "N0":
            continue
        _st = (_state.get("nodes", {}).get(_nid) or {}).get("status", "pending")
        if _st in {"pending", "not_applicable"}:
            continue
        if not os.path.isfile(os.path.join(_routing_dir, f"{_nid}.json")):
            _missing.append(_nid)
    if _missing:
        plan["actions"].append(f"重建 skill-routing 清单 {','.join(_missing)}")
    if not args.apply:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        print("预览模式：未修改文件。确认后追加 --apply。", flush=True)
        return
    for action in plan["actions"]:
        if action.startswith("创建目录"):
            os.makedirs(os.path.join(root, action.split(" ", 1)[1]), exist_ok=True)
        elif action.startswith("补建文件"):
            path = action.split(" ", 1)[1]
            if not os.path.isfile(os.path.join(root, path)):
                save_text_atomic(os.path.join(root, path), files[path])
        elif action.startswith("重建节点首页"):
            nid = action.split(" ", 1)[1]
            info = NODES[nid]
            save_text_atomic(node_homepage(root, nid), NODE_DASHBOARD_TEMPLATE.format(
                NODE_ID=nid, NODE_NAME=info["name"], NODE_DIR=info["dir"], EXECUTOR=info["executor"],
                REVIEWER=info["reviewer"] or "-", SKILLS=", ".join(info["skills"]) or "-",
                ARTIFACT_DIR=info["artifact"], GATES=" / ".join(info["gates"]) or "-"))
        elif action.startswith("重建 registry"):
            registry = {"_comment": "调用路由注册表：任务→执行 Agent→审阅 Agent→必读 Skill→门禁→产物。任何委派必须与本表匹配。迭代动态门禁 S<n>-<节点> 未列于此。",
                        "version": "1.0", "nodes": []}
            for nid, info in NODES.items():
                if nid == "N0":
                    continue
                registry["nodes"].append({
                    "id": nid, "name": info["name"], "trigger_phrases": info["phrases"],
                    "executor": info["executor"], "reviewer": info["reviewer"], "review_mode": info["review_mode"],
                    "required_skills": info["skills"], "gates": info["gates"], "artifact_dir": info["artifact"],
                    "homepage": f"{STATE_DIR}/nodes/{info['dir']}/dashboard.md",
                    "upstream": [up for up, _ in UPSTREAM.get(nid, [])]})
            save_json_atomic(os.path.join(root, REGISTRY_FILE), registry)
        elif action.startswith("补建"):
            save_text_atomic(os.path.join(root, STATE_DIR, "human_checkpoint.md"), HUMAN_CHECKPOINT)
        elif action.startswith("重建 skill-routing"):
            _rebuild_skill_routing(root)
    plan["applied"] = True
    print(json.dumps(plan, ensure_ascii=False, indent=2))


def check_skill_routing_health(root):
    """技能路由健康度体检（项目级，替代原来的孤儿 skill-audit）。

    逐节点检查三件事：
      ① 已开工节点有没有 skill-routing 清单（没有 = 路由从未生效，只会用静态 required_skills）；
      ② 清单是否陈旧（SKILL.md 的 mtime 比清单新 → 技能库变了但没重扫）；
      ③ 清单的 must_load 是否覆盖 NODES[node].skills（不覆盖说明清单被手改坏了）。

    为什么单独做体检而不是靠 node-finish：node-finish 只在"收工那一刻"校验，
    而清单缺失/陈旧是**项目级状态**，只有体检能一次性暴露全貌。
    """
    routing_dir = os.path.join(root, STATE_DIR, "skill-routing")
    missing, stale, not_covering = [], [], []
    try:
        # lenient：本函数是 project-audit 的子检查，必须能在"状态被改坏"时
        # 给出诊断而不是自己崩掉（sys.exit 抛 SystemExit，捕获不到 Exception）。
        state = load_state(root, lenient=True)
    except (OSError, ValueError, SystemExit):
        return {"ok": False, "error": "state 读取失败"}

    for nid, info in NODES.items():
        if nid == "N0":
            continue
        status = (state.get("nodes", {}).get(nid) or {}).get("status", "pending")
        if status in {"pending", "not_applicable"}:
            continue   # 未开工的节点本来就不该有清单
        manifest_path = os.path.join(routing_dir, f"{nid}.json")
        if not os.path.isfile(manifest_path):
            missing.append(nid)
            continue
        try:
            manifest = load_json(manifest_path, {}) or {}
        except (OSError, ValueError):
            missing.append(nid)
            continue
        # 陈旧判定：清单生成时间 vs 该节点 must_load 里各 skill 的 SKILL.md mtime。
        # 原实现这里是空 pass（声明了 stale 却从不填充），等于"陈旧检测"完全失效。
        gen = _parse_iso_ts(manifest.get("generated_at"))
        if gen is not None:
            from state_defs import skill_is_resolvable
            newest = 0.0
            for s in (manifest.get("must_load") or []):
                ok_r, path = skill_is_resolvable(s, project=root)
                if ok_r and path:
                    try:
                        newest = max(newest, os.path.getmtime(path))
                    except OSError:
                        pass
            if newest and newest > gen + 1.0:
                stale.append({"node": nid,
                              "reason": "must_load 里的 skill 在清单生成后被更新过，建议重跑 skill-plan --apply"})
        # required_skills 必须 ⊆ must_load
        required = {skill_basename(s) for s in (info.get("skills") or [])}
        must = {skill_basename(s) for s in (manifest.get("must_load") or [])}
        lacking = sorted(required - must)
        if lacking:
            not_covering.append({"node": nid, "lacking": lacking})

    ok = not (missing or not_covering or stale)
    return {"ok": ok, "missing_manifest": missing,
            "not_covering_required": not_covering, "stale": stale}


def _parse_iso_ts(text):
    from datetime import datetime
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _rebuild_skill_routing(root):
    """为已开工的节点补建 skill-routing 清单（升级迁移）。

    真实事故：一个跑到 N4、已过 4 个门禁的项目，`state/skill-routing/` 里
    只有路由代码框架、**没有任何 N*.json 清单**，`meta.skill_version` 还是 1.8.0。
    后果：`node-start` 时没有清单可读 → 主 Agent 不知道本次该加载哪些专业 skill
    → 子 Agent 拿不到 must_load → 全程凭通用知识干活（用户反馈的"没用上 skill"）。

    根因：`skill-routing` 清单只在 `node-start` 时生成，而老项目升级后不会重跑
    node-start（节点已 completed/in_progress）；`upgrade-heal` 又只补目录和文件，
    从不补清单。此处按"已开工或已完成"的节点批量补建。
    """
    from state_skills import build_manifest
    built, failed = [], []
    try:
        state = load_state(root)
    except (OSError, ValueError):
        return {"built": [], "failed": ["state 读取失败"]}
    for nid in NODES:
        if nid == "N0":
            continue
        status = (state.get("nodes", {}).get(nid) or {}).get("status", "pending")
        manifest_path = os.path.join(root, STATE_DIR, "skill-routing", f"{nid}.json")
        if status == "pending" and os.path.isfile(manifest_path):
            continue  # 未开工且已有清单：不覆盖（避免冲掉人工 --capability 追加）
        if status == "pending" and not os.path.isfile(manifest_path):
            continue  # 未开工且无清单：等 node-start 自然生成，不提前造
        try:
            m = build_manifest(root, nid)
            # build_manifest 只返回数据、不落盘（写盘原本只在 cmd_skill_plan --apply 里），
            # 这里必须显式写，否则"重建清单"只打印不产出（实测踩过）。
            os.makedirs(os.path.dirname(manifest_path), exist_ok=True)
            save_json_atomic(manifest_path, m)
            built.append({"node": nid, "must_load": m.get("must_load", [])})
        except Exception as exc:  # noqa: BLE001 - 单节点失败不阻断其余
            failed.append(f"{nid}: {exc}")
    return {"built": built, "failed": failed}


