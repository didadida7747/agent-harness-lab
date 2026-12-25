# -*- coding: utf-8 -*-
"""
events.py —— 事件协议 + 线程安全事件总线（整个可视化实验室的脊柱）

设计原则：
  harness 的本质是一个“事件驱动的执行器”。将模型发言、工具调用、权限判定、
  钩子裁决、上下文压缩、子代理启停全部建模为统一的结构化事件，其余消费端
  （终端 trace、SSE 直播、JSONL 录像、前端四视图）都只是同一条事件流的不同投影。
"""

from __future__ import annotations

import json
import queue
import threading
import time
from typing import Any, TextIO

# 事件契约版本：新增/修改事件字段时递增
SCHEMA_VERSION = 3

# 事件类型注册表：前端与机制地图共用；新增机制 = 注册一个新 type
EVENT_TYPES: dict[str, str] = {
    "run_start":         "运行开始",
    "agent_register":    "agent 上场",
    "turn_start":        "进入新一轮循环",
    "llm_request":       "请求模型（等待中）",
    "llm_response":      "模型发言（提议）",
    "permission_check":  "权限门判定",
    "approval_request":  "等待人工审批",
    "approval_decision": "人工审批结果",
    "tool_call":         "发起工具调用",
    "tool_result":       "工具结果回填",
    "hook_eval":         "钩子裁决",
    "context_stats":     "上下文计量",
    "context_compact":   "上下文微压缩",
    "subagent_done":     "子代理收工",
    "mcp_connect":       "MCP Server 挂载",
    "run_end":           "运行结束",
    "error":             "引擎异常",
}

LEVELS: tuple[str, ...] = (
    "info", "tool", "perm", "danger", "success", "compact", "spawn", "hook",
)

# 每种事件类型的必填 detail 字段（契约测试据此逐条校验）
EVENT_SCHEMA: dict[str, list[str]] = {
    "run_start":         ["scenario", "mode", "task", "schema_version"],
    "agent_register":    ["name", "is_subagent", "task"],
    "turn_start":        ["turn"],
    "llm_request":       ["turn"],
    "llm_response":      ["text"],
    "permission_check":  ["tool", "verdict"],
    "approval_request":  ["approval_id", "tool"],
    "approval_decision": ["approval_id", "allow"],
    "tool_call":         ["tool", "call_id"],
    "tool_result":       ["tool", "call_id", "ok"],
    "hook_eval":         ["hook", "event", "allow"],
    "context_stats":     ["tokens", "budget"],
    "context_compact":   ["dropped", "freed_tokens"],
    "subagent_done":     ["final"],
    "mcp_connect":       ["server", "tools"],
    "run_end":           ["reason"],
    "error":             ["message"],
}


def validate_event(ev: dict[str, Any]) -> list[str]:
    """校验单条事件是否符合契约，返回问题列表（空列表 = 合规）。"""
    problems: list[str] = []
    etype = ev.get("type")
    if etype not in EVENT_TYPES:
        problems.append(f"未注册事件类型: {etype!r}")
    if ev.get("level") not in LEVELS:
        problems.append(f"非法 level: {ev.get('level')!r}")
    if not ev.get("agent"):
        problems.append("缺 agent 标签")
    for k in ("seq", "ts", "run_id"):
        if ev.get(k) is None:
            problems.append(f"缺信封字段 {k}")
    if etype in EVENT_SCHEMA:
        detail = ev.get("detail") or {}
        for field in EVENT_SCHEMA[etype]:
            if field not in detail:
                problems.append(f"{etype} 缺必填字段 detail.{field}")
    return problems


class EventBus:
    """线程安全的事件总线。

    三类消费者同时挂在这条流上：
      1. history     —— 全量留档（回放/审查）
      2. recorders   —— JSONL 录像文件（append-only）
      3. subscribers —— 每个 SSE/CLI 消费端一个有界 Queue（防慢消费者 OOM）
    """

    def __init__(self, run_id: str, pacing: float = 0.0,
                 max_queue_size: int = 4096) -> None:
        self.run_id = run_id
        self.pacing = float(pacing or 0.0)
        self._max_queue_size = max(64, int(max_queue_size))
        self.history: list[dict[str, Any]] = []
        self._recorders: list[TextIO] = []
        self._subscribers: set[queue.Queue[dict[str, Any]]] = set()
        self._lock = threading.Lock()
        self._seq = 0
        self._last_ts: float | None = None

    def publish(self, etype: str, title: str = "", agent: str = "main",
                parent: str | None = None, level: str = "info",
                **detail: Any) -> dict[str, Any]:
        """发布一条事件。任意 agent 线程都可调用；seq 全局严格递增有序。"""
        pacing = self.pacing
        if pacing > 0:
            time.sleep(pacing * (0.6 + 0.8 * (time.time() % 1)))
        with self._lock:
            self._seq += 1
            now = time.time()
            dt = 0.0 if self._last_ts is None else round(now - self._last_ts, 3)
            self._last_ts = now
            ev: dict[str, Any] = {
                "seq": self._seq,
                "ts": round(now, 3),
                "dt": dt,
                "run_id": self.run_id,
                "agent": agent,
                "parent": parent,
                "type": etype,
                "level": level,
                "title": title,
                "detail": detail,
            }
            # 历史留档、直播队列、录像文件在同一临界区按序落盘，
            # 保证多 agent 并发发布时所有消费者看到的顺序与 seq 严格一致
            self.history.append(ev)
            payload = json.dumps(ev, ensure_ascii=False, default=str) + "\n"
            for q in list(self._subscribers):
                try:
                    q.put_nowait(ev)
                except queue.Full:
                    # 慢消费者队列满时丢弃最旧帧再写入，避免阻塞主引擎或 OOM
                    try:
                        q.get_nowait()
                        q.put_nowait(ev)
                    except (queue.Empty, queue.Full):
                        pass
            dead_recs: list[TextIO] = []
            for rec in self._recorders:
                try:
                    rec.write(payload)
                    rec.flush()
                except (OSError, ValueError):
                    dead_recs.append(rec)
            for rec in dead_recs:
                if rec in self._recorders:
                    self._recorders.remove(rec)
        return ev

    # ---- 消费者与快照 ------------------------------------------------

    def history_snapshot(self) -> list[dict[str, Any]]:
        """返回当前历史事件的线程安全浅拷贝。"""
        with self._lock:
            return list(self.history)

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=self._max_queue_size)
        with self._lock:
            # 仅补齐队列容量内的最新历史，防止极端超长会话阻塞 subscribe
            tail = self.history[-self._max_queue_size:]
            for ev in tail:
                q.put_nowait(ev)
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def attach_recorder(self, fp: TextIO) -> None:
        with self._lock:
            if fp not in self._recorders:
                self._recorders.append(fp)

    def detach_recorder(self, fp: TextIO) -> None:
        with self._lock:
            if fp in self._recorders:
                self._recorders.remove(fp)

    @property
    def seq(self) -> int:
        with self._lock:
            return self._seq
