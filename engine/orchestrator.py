# -*- coding: utf-8 -*-
"""
orchestrator.py —— Run 编排器：一次运行的完整生命周期

    run_start → [挂 MCP Server（按需）] → 主代理.run(task)
        └─ spawn_agent → 并行子代理（独立上下文、独立账本、受限工具）
    → run_end → JSONL 录像落盘 → 原子清理 MCP 与文件句柄

无项目级反向依赖（seed_files / library_root 由调用方注入），可独立复用。
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, TextIO

from .agent import Agent
from .events import EventBus, SCHEMA_VERSION
from .hooks import HookRunner, _load_config
from .llm import OpenAICompatLLM
from .mcp_client import MCPClient
from .permissions import ApprovalQueue, PermissionGate
from .tools import ToolBox

LAB_ROOT = Path(__file__).resolve().parent.parent
# 测试可通过 AGENT_LAB_RUNS_DIR 把录像写到临时目录，不污染真实 runs/
RUNS_DIR = Path(os.environ.get("AGENT_LAB_RUNS_DIR") or (LAB_ROOT / "runs"))
READ_ONLY_TOOLS: set[str] = {"list_dir", "read_file"}
DEFAULT_KEEP_RUNS = 100


class Orchestrator:
    _index_lock = threading.Lock()

    def __init__(
        self,
        scenario: dict[str, Any],
        mode: str = "auto",
        llm_kind: str = "mock",
        api_cfg: dict[str, Any] | None = None,
        compact_demo: bool = False,
        pacing: float = 0.0,
        library_root: str | None = None,
        seed_files: dict[str, str] | None = None,
    ) -> None:
        run_id = f"run_{time.strftime('%H%M%S')}_{uuid.uuid4().hex[:5]}"
        self.run_id = run_id
        self.started_ts = time.strftime("%Y-%m-%d %H:%M:%S")
        self.scenario = scenario
        self.mode = mode
        self.llm_kind = llm_kind
        self.api_cfg = dict(api_cfg or {})
        self.library_root = library_root
        self.seed_files = dict(seed_files or {})
        self.workspace = str(RUNS_DIR / self.run_id / "workspace")

        self._state_lock = threading.Lock()
        self._parents: dict[str, str | None] = {"main": None}
        self._children = 0
        self._status = "pending"
        self._rec: TextIO | None = None

        self.bus = EventBus(run_id, pacing=pacing)
        self.approvals = ApprovalQueue(self.bus.publish, parent_of=self._parent_of)
        self.gate = PermissionGate(self.bus.publish, parent_of=self._parent_of)
        self.hooks = HookRunner(
            self.bus.publish,
            self._hooks_config(),
            parent_of=self._parent_of,
        )
        self.stop_flag = threading.Event()
        self.final_text = ""
        self.thread: threading.Thread | None = None
        self.mcp: MCPClient | None = None
        self.toolbox: ToolBox | None = None
        self.llm: Any = None
        self._health_data: dict[str, Any] | None = None
        self.budget = 400 if compact_demo else 6000

        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        self._prune_runs()
        try:
            self._seed_workspace(compact_demo)
            self._rec = open(RUNS_DIR / f"{run_id}.jsonl", "w", encoding="utf-8")
            self.bus.attach_recorder(self._rec)
        except Exception:
            self.close()
            raise

    # ---- 上下文管理与资源释放 ----------------------------------------

    def __enter__(self) -> Orchestrator:
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.stop()
        self.join(timeout=10)
        self.close()

    @property
    def status(self) -> str:
        with self._state_lock:
            return self._status

    @status.setter
    def status(self, value: str) -> None:
        with self._state_lock:
            self._status = value

    def _parent_of(self, agent_id: str) -> str | None:
        with self._state_lock:
            return self._parents.get(agent_id)

    def close(self) -> None:
        """幂等释放 MCP 子进程与录像文件句柄（先解绑再关文件，杜绝写入已关闭文件）。"""
        mcp, self.mcp = self.mcp, None
        if mcp is not None:
            mcp.stop()
        with self._state_lock:
            rec, self._rec = self._rec, None
        if rec is not None:
            self.bus.detach_recorder(rec)
            if not rec.closed:
                rec.close()

    # ---- workspace 种子初始化 ----------------------------------------

    def _seed_workspace(self, compact_demo: bool) -> None:
        ws = Path(self.workspace)
        ws.mkdir(parents=True, exist_ok=True)
        for name, content in self.seed_files.items():
            if compact_demo and name in ("ideas.md",):
                continue
            (ws / name).write_text(content, encoding="utf-8")

    # ---- 启动 / 停止 / 等待 ------------------------------------------

    def _hooks_config(self) -> dict[str, Any]:
        cfg = _load_config()
        override = self.scenario.get("hooks_override") or {}
        for event, block in override.items():
            cfg.setdefault("hooks", {})[event] = copy.deepcopy(block)
        return cfg

    def start(self) -> None:
        self.status = "running"
        self.thread = threading.Thread(
            target=self._run,
            daemon=True,
            name=f"orch-{self.run_id}",
        )
        self.thread.start()

    def stop(self) -> None:
        self.stop_flag.set()
        self.approvals.deny_all("用户停止了运行，按拒绝处理")

    def join(self, timeout: float | None = None) -> None:
        t = self.thread
        if t is not None and t.is_alive():
            t.join(timeout)

    # ---- 主流程 ------------------------------------------------------

    def _run(self) -> None:
        sc = self.scenario
        reason = "error"
        try:
            self.bus.publish(
                "run_start",
                title=f"运行开始：{sc['short']}（{self.mode} 模式）",
                level="spawn",
                scenario=sc["id"],
                mode=self.mode,
                llm=self.llm_kind,
                task=sc["task"],
                compact_budget=self.budget,
                schema_version=SCHEMA_VERSION,
            )
            try:
                self.toolbox = self._build_toolbox()
                if self.scenario["needs_mcp"] and not self.mcp:
                    self.final_text = (
                        "MCP 挂载失败，本场景无法继续。请检查："
                        "1) mcp/library_server.py 能否运行；"
                        "2) 注入的 library_root 资料库路径是否存在。"
                    )
                    self.bus.publish(
                        "error",
                        title="本场景依赖 MCP，挂载失败即终止（大声失败优于静默空跑）",
                        level="danger",
                        message="MCP unavailable",
                    )
                    reason = "mcp_unavailable"
                else:
                    self.llm = self._build_llm(self.toolbox)
                    main = Agent(
                        "main",
                        sc["main_name"],
                        sc["main_role"],
                        self.llm,
                        self.toolbox,
                        self.gate,
                        self.approvals,
                        self.hooks,
                        self.bus,
                        self.workspace,
                        mode=self.mode,
                        is_subagent=False,
                        spawn_fn=self._spawn_agent,
                        stop_flag=self.stop_flag,
                        budget=self.budget,
                    )
                    self.final_text = main.run(sc["task"])
                    reason = "stopped" if self.stop_flag.is_set() else "finished"
            except Exception as e:
                self.bus.publish(
                    "error",
                    title=f"引擎异常: {e}",
                    level="danger",
                    message=str(e),
                    trace=traceback.format_exc()[-1500:],
                )
                reason = "error"

            self.status = "finished"
            health = self._health()
            self._health_data = health
            self.bus.publish(
                "run_end",
                title=f"运行结束（{reason}）",
                level="spawn",
                reason=reason,
                final=self.final_text,
                events=self.bus.seq,
                health=health,
                insights=self._insights(reason),
                mechanisms=self._mechanism_hits(),
            )
            self._write_index()
        finally:
            self.status = "finished"
            self.close()

    # ---- 运行体检 / 要点 / 机制统计 ----------------------------------

    def _health(self) -> dict[str, Any]:
        evs = self.bus.history_snapshot()
        cnt: dict[str, int] = {}
        for e in evs:
            cnt[e["type"]] = cnt.get(e["type"], 0) + 1
        denies = sum(
            1 for e in evs
            if e["type"] == "tool_result" and not e["detail"].get("ok", True)
        )
        denies += sum(
            1 for e in evs
            if e["type"] == "hook_eval"
            and not e["detail"].get("allow", True)
            and e["detail"].get("event") != "PreToolUse"
        )
        tokens_peak = max(
            [e["detail"].get("tokens", 0) for e in evs if e["type"] == "context_stats"]
            or [0],
        )
        duration = round(evs[-1]["ts"] - evs[0]["ts"], 1) if evs else 0.0
        agents = len({e["agent"] for e in evs})
        notes: list[str] = []
        if cnt.get("subagent_done"):
            notes.append(f"{cnt['subagent_done']} 个子代理并行隔离上下文")
        if denies:
            notes.append(f"权限/钩子拦截 {denies} 次（全部安全回填）")
        if cnt.get("context_compact"):
            notes.append(f"微压缩触发 {cnt['context_compact']} 次")
        if cnt.get("mcp_connect"):
            notes.append("MCP 工具挂载成功")
        verdict = "；".join(notes) if notes else "全程无拦截、无压缩——常规直通运行"
        return {
            "tools": cnt.get("tool_call", 0),
            "turns": cnt.get("turn_start", 0),
            "denies": denies,
            "compactions": cnt.get("context_compact", 0),
            "tokens_peak": tokens_peak,
            "agents": agents,
            "duration_s": duration,
            "verdict": verdict,
        }

    def _insights(self, reason: str) -> list[dict[str, str]]:
        evs = self.bus.history_snapshot()
        out: list[dict[str, str]] = []
        if reason == "mcp_unavailable":
            return [{
                "icon": "🔌",
                "text": "MCP 挂载失败被大声终止——这条本身就是要点："
                        "静默降级会让整场演示变成空跑。",
            }]
        denies = [
            e for e in evs
            if e["type"] == "tool_result" and not e["detail"].get("ok", True)
        ]
        if denies:
            out.append({
                "icon": "🛡️",
                "text": (
                    f"权限/护栏拦截 {len(denies)} 次，理由全部回填——模型每次都读了报错换路"
                    f"（首次：{denies[0]['title'][:44]}）"
                ),
            })
        approvals = [e for e in evs if e["type"] == "approval_decision"]
        if approvals:
            ok_n = sum(1 for e in approvals if e["detail"].get("allow"))
            out.append({
                "icon": "⚖️",
                "text": (
                    f"人工闸门介入 {len(approvals)} 次：批准 {ok_n}、拒绝 {len(approvals) - ok_n}"
                    "——人的意志通过同一条消息通道进入上下文"
                ),
            })
        hooks = [e for e in evs if e["type"] == "hook_eval"]
        blocked = sum(1 for e in hooks if not e["detail"].get("allow", True))
        if hooks:
            out.append({
                "icon": "🪝",
                "text": (
                    f"钩子裁决 {len(hooks)} 次（拦截 {blocked}）——代码级门禁，"
                    "把质量要求从'提醒模型'升级成'物理拦截'"
                ),
            })
        bashes = [
            str(e["detail"].get("result", ""))
            for e in evs
            if e["type"] == "tool_result" and e["detail"].get("tool") == "run_bash"
        ]
        if any("exit=1" in r for r in bashes) and any("exit=0" in r for r in bashes):
            out.append({
                "icon": "🔁",
                "text": (
                    f"自主修复闭环：从 exit=1 修到 exit=0（{len(bashes)} 次运行）——"
                    "traceback 原文回填就是最好的修复提示词"
                ),
            })
        subs = [e for e in evs if e["type"] == "subagent_done"]
        if subs:
            out.append({
                "icon": "🚀",
                "text": (
                    f"{len(subs)} 个子代理并行完成，只有结论回流主线——"
                    "过程垃圾留在子上下文，这是多代理的全部意义"
                ),
            })
        tokens_peak = max(
            [e["detail"].get("tokens", 0) for e in evs if e["type"] == "context_stats"]
            or [0],
        )
        compacts = sum(1 for e in evs if e["type"] == "context_compact")
        out.append({
            "icon": "📊",
            "text": (
                f"上下文峰值 {tokens_peak} tok"
                + (f"，微压缩 {compacts} 次（旧结果→占位符）" if compacts else "，未触顶预算")
            ),
        })
        if any(e["type"] == "mcp_connect" for e in evs):
            out.append({
                "icon": "🔌",
                "text": "MCP 工具挂载成功：跨进程真实 JSON-RPC，模型对本地/远程工具无差别",
            })
        return out[:6]

    def _mechanism_hits(self) -> dict[str, int]:
        hits: dict[str, int] = {}
        for e in self.bus.history_snapshot():
            if e["type"] in ("run_start", "run_end"):
                continue
            hits[e["type"]] = hits.get(e["type"], 0) + 1
        return hits

    # ---- 装配 --------------------------------------------------------

    def _build_toolbox(self) -> ToolBox:
        toolbox = ToolBox(self.workspace)
        if self.scenario["needs_mcp"]:
            if not self.library_root:
                raise ValueError(
                    "本场景 needs_mcp 但未注入 library_root——"
                    "请在构造 Orchestrator 时传入资料库根目录"
                )
            mcp = MCPClient(
                self.bus.publish,
                [
                    self._python(),
                    "-u",
                    str(LAB_ROOT / "mcp" / "library_server.py"),
                    self.library_root,
                ],
            )
            try:
                mcp.start()
                mcp.register_into(toolbox)
                self.mcp = mcp
            except Exception as e:
                self.bus.publish(
                    "error",
                    title=f"MCP 挂载失败: {e}",
                    level="danger",
                    message=str(e),
                )
                mcp.stop()
                self.mcp = None
        return toolbox

    @staticmethod
    def _python() -> str:
        return sys.executable

    def _build_llm(self, toolbox: ToolBox) -> Any:
        if self.llm_kind == "api":
            cfg = self.api_cfg
            return OpenAICompatLLM(
                str(cfg.get("base_url", "")),
                str(cfg.get("key", "")),
                str(cfg.get("model", "")),
                toolbox,
            )
        return self.scenario["main_policy"]()

    # ---- 子代理调度 --------------------------------------------------

    def _spawn_agent(self, parent_id: str, name: str, prompt: str) -> str:
        # 原子分配子代理 ID 与父子拓扑，杜绝并行 spawn_agent 产生重复 sub1
        with self._state_lock:
            self._children += 1
            child_id = f"sub{self._children}"
            self._parents[child_id] = parent_id

        allowed = set(READ_ONLY_TOOLS)
        if self.mcp and self.toolbox:
            allowed |= {t for t in self.toolbox.names() if t.startswith("mcp_")}

        sub_llm = (
            self.scenario["sub_policy"](name, prompt)
            if self.llm_kind == "mock" and self.scenario.get("sub_policy")
            else self.llm
        )
        child = Agent(
            child_id,
            name,
            "子代理",
            sub_llm,
            self.toolbox,
            self.gate,
            self.approvals,
            self.hooks,
            self.bus,
            self.workspace,
            mode=self.mode,
            is_subagent=True,
            spawn_fn=None,
            allowed_tools=allowed,
            stop_flag=self.stop_flag,
            budget=self.budget,
            parent_id=parent_id,
        )
        return child.run(prompt) or "（子代理没有产出结论）"

    # ---- 录像索引与留存策略 ------------------------------------------

    @staticmethod
    def _keep_limit(keep: int | None = None) -> int:
        raw = os.environ.get("AGENT_LAB_KEEP_RUNS")
        try:
            val = int(raw) if raw is not None else int(keep or DEFAULT_KEEP_RUNS)
        except ValueError:
            val = DEFAULT_KEEP_RUNS
        return max(1, val)

    @classmethod
    def read_index(cls) -> list[dict[str, Any]]:
        """线程安全地读取 runs/index.json。"""
        idx_path = RUNS_DIR / "index.json"
        with cls._index_lock:
            try:
                data = json.loads(idx_path.read_text(encoding="utf-8"))
                return data if isinstance(data, list) else []
            except (OSError, json.JSONDecodeError):
                return []

    def _prune_runs(self, keep: int | None = None) -> None:
        limit = self._keep_limit(keep)
        with self._index_lock:
            jsonls = sorted(
                RUNS_DIR.glob("run_*.jsonl"),
                key=lambda f: f.stat().st_mtime,
                reverse=True,
            )
            stale = jsonls[limit:]
            if not stale:
                return
            for old in stale:
                rid = old.stem
                shutil.rmtree(RUNS_DIR / rid, ignore_errors=True)
                old.unlink(missing_ok=True)
                (RUNS_DIR / "feedback" / f"{rid}.json").unlink(missing_ok=True)
            idx = RUNS_DIR / "index.json"
            try:
                entries = json.loads(idx.read_text(encoding="utf-8"))
                if isinstance(entries, list):
                    alive = {f.stem for f in jsonls[:limit]}
                    filtered = [e for e in entries if e.get("run_id") in alive][:limit]
                    idx.write_text(
                        json.dumps(filtered, ensure_ascii=False, indent=1),
                        encoding="utf-8",
                    )
            except (OSError, json.JSONDecodeError):
                pass

    def _write_index(self) -> None:
        limit = self._keep_limit()
        with self._index_lock:
            idx_path = RUNS_DIR / "index.json"
            try:
                loaded = json.loads(idx_path.read_text(encoding="utf-8"))
                runs = loaded if isinstance(loaded, list) else []
            except (OSError, json.JSONDecodeError):
                runs = []
            runs = [r for r in runs if r.get("run_id") != self.run_id]
            runs.insert(0, {
                "run_id": self.run_id,
                "ts": self.started_ts,
                "scenario": self.scenario["id"],
                "scenario_title": self.scenario["short"],
                "mode": self.mode,
                "llm": self.llm_kind,
                "status": self.status,
                "final": self.final_text[:120],
                "events": self.bus.seq,
                "health": self._health_data or self._health(),
            })
            idx_path.write_text(
                json.dumps(runs[:limit], ensure_ascii=False, indent=1),
                encoding="utf-8",
            )

    def approvals_pending(self) -> list[dict[str, Any]]:
        return self.approvals.pending_list()
