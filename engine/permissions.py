# -*- coding: utf-8 -*-
"""
permissions.py —— 权限门 + 人工审批队列

权限门 = 工具执行前的确定性函数，匹配“工具名 + 规范化参数”而非猜测意图。
判定顺序固定（先 deny 后 allow，deny 永远赢）：
    1. deny 规则（危险命令等）—— 任何模式都拦，理由回填给模型
    2. allow 规则（只读操作、安全单条命令等）—— 直接放行
    3. 其余按模式：auto/yolo 放行；default 挂起等人工审批
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable


class ApprovalQueue:
    """default 模式的人工审批队列：agent 线程挂起等待，Web/CLI 线程注入决定。"""

    def __init__(self, emit: Callable[..., Any], timeout: float = 600,
                 parent_of: Callable[[str], str | None] | None = None) -> None:
        self._emit = emit
        self._timeout = timeout
        self._parent_of: Callable[[str], str | None] = parent_of or (lambda _agent: None)
        self._pending: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._counter = 0

    def request(self, agent: str, tool: str, args: dict[str, Any],
                reason: str) -> tuple[bool, str, str]:
        with self._lock:
            self._counter += 1
            approval_id = f"ap_{self._counter}"
            item: dict[str, Any] = {
                "event": threading.Event(),
                "decision": None,
                "note": "",
                "tool": tool,
                "args": args,
                "reason": reason,
                "agent": agent,
            }
            self._pending[approval_id] = item
        self._emit(
            "approval_request",
            title=f"待审批：{tool}",
            agent=agent,
            parent=self._parent_of(agent),
            level="perm",
            approval_id=approval_id,
            tool=tool,
            args=args,
            reason=reason,
        )
        got = item["event"].wait(self._timeout)
        with self._lock:
            self._pending.pop(approval_id, None)
            if not got and item["decision"] is None:
                item["decision"] = "timeout"
            decision = item["decision"]
            note = item["note"]
        if not got and decision == "timeout":
            return False, "审批超时（无人响应），按拒绝处理", approval_id
        return decision == "allow", note or reason, approval_id

    def resolve(self, approval_id: str, decision: str, note: str = "") -> bool:
        with self._lock:
            item = self._pending.get(approval_id)
            if not item or item["decision"] is not None:
                return False
            item["decision"] = decision
            item["note"] = note
            ev = item["event"]
        ev.set()
        return True

    def deny_all(self, note: str) -> None:
        """运行被停止/中断时，原子解除所有等待中的审批（按拒绝处理）。"""
        events: list[threading.Event] = []
        with self._lock:
            for item in self._pending.values():
                if item["decision"] is None:
                    item["decision"] = "deny"
                    item["note"] = note
                    events.append(item["event"])
        for ev in events:
            ev.set()

    def pending_list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "approval_id": k,
                    "tool": v["tool"],
                    "args": v["args"],
                    "reason": v["reason"],
                    "agent": v["agent"],
                }
                for k, v in self._pending.items()
                if v["decision"] is None
            ]


# deny 规则：规范化后小写匹配（任何模式均硬拦截）
DENY_PATTERNS: tuple[str, ...] = (
    "rm ", "rm -", "rmdir", "del ", "format ", "mkfs",
    "shutdown", ":(){", "> /dev/",
)

# allow 规则：bash 白名单按词级匹配（首 token 全字相等且不含复合命令运算符）
ALLOW_BASH_WORDS: set[str] = {"python", "dir", "ls", "echo", "cat"}
ALLOW_BASH_MULTI: tuple[str, ...] = ("pip list",)
_SHELL_CHAIN_OPERATORS: tuple[str, ...] = (
    "&&", "||", ";", "|", "`", "$(", ">", "<", "\n", "\r",
)


def _has_shell_chaining(cmd: str) -> bool:
    """检测命令串联、管道、重定向或命令替换，防止白名单前缀绕过。"""
    return any(op in cmd for op in _SHELL_CHAIN_OPERATORS)


class PermissionGate:
    """check() 返回 (verdict, reason)。verdict ∈ {"allow", "deny", "confirm"}。"""

    def __init__(self, emit: Callable[..., Any],
                 parent_of: Callable[[str], str | None] | None = None) -> None:
        self.emit = emit
        self._parent_of: Callable[[str], str | None] = parent_of or (lambda _agent: None)

    def check(self, tool: str, args: dict[str, Any] | None, mode: str,
              agent: str = "main") -> tuple[str, str]:
        verdict, reason = self._decide(tool, args or {}, mode)
        level = {"allow": "success", "deny": "danger", "confirm": "perm"}[verdict]
        self.emit(
            "permission_check",
            title=f"权限门：{tool} → {verdict}",
            agent=agent,
            parent=self._parent_of(agent),
            level=level,
            tool=tool,
            args=args or {},
            verdict=verdict,
            rule=reason,
            mode=mode,
        )
        return verdict, reason

    def _decide(self, tool: str, args: dict[str, Any] | None,
                mode: str) -> tuple[str, str]:
        safe_args = args if isinstance(args, dict) else {}

        # ① deny 规则：先于一切（yolo 也拦——硬护栏不商量）
        if tool == "run_bash":
            raw_cmd = str(safe_args.get("command", ""))
            lower_cmd = raw_cmd.lower()
            norm_cmd = " ".join(lower_cmd.split())
            for p in DENY_PATTERNS:
                if p in lower_cmd or p in norm_cmd:
                    return "deny", f"命中 deny 规则「{p.strip()}」: {raw_cmd[:60]}"

        # ② allow 规则：只读工具直接放行
        if tool in ("list_dir", "read_file"):
            return "allow", "只读操作"

        if tool == "write_file":
            raw_target = str(safe_args.get("path", "")).strip()
            norm_target = Path(raw_target.replace("\\", "/")).as_posix().lstrip("./")
            if (".." not in Path(norm_target).parts
                    and (norm_target.startswith("report") or norm_target.endswith(".md"))):
                return "allow", "allow 规则：报告类 .md 写入放行"

        if tool == "run_bash":
            cmd = str(safe_args.get("command", "")).strip()
            tokens = cmd.split()
            first = tokens[0].lower() if tokens else ""
            if first == "python" and len(tokens) > 1 and tokens[1] in ("-c", "-m"):
                if mode == "default":
                    return ("confirm",
                            "python -c/-m 是任意代码执行，走人工确认通道")
                return (
                    "deny",
                    "python -c/-m 是任意代码执行：auto/yolo 不放行——"
                    "改用脚本文件，或切 default 模式人工批准",
                )
            if not _has_shell_chaining(cmd):
                norm_lower = " ".join(cmd.lower().split())
                if (first in ALLOW_BASH_WORDS
                        or any(norm_lower == m or norm_lower.startswith(m + " ")
                               for m in ALLOW_BASH_MULTI)):
                    return "allow", "allow 规则：命令白名单（词级匹配）"

        if tool.startswith("mcp_"):
            return "allow", "MCP 只读工具（资料库检索）"
        if tool == "spawn_agent":
            return "allow", "派发子代理（Task）"

        # ③ 其余按模式
        if mode == "default":
            return "confirm", "未命中任何 allow 规则，需要人工确认"
        if mode == "auto":
            return "allow", "auto 模式放行（危险操作已被 deny 规则拦截）"
        if mode == "yolo":
            return "allow", "yolo 模式全放行"
        return "deny", f"未知权限模式: {mode}"
