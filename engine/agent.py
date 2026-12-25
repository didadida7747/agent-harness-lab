# -*- coding: utf-8 -*-
"""
agent.py —— Agent 内核：一个完整的主循环

组装(上下文) → 调用模型(拿提议) → 统一安全管道(白名单→PreToolUse→权限门→审批)
→ 执行工具 → 结果回填 → 计量与微压缩 → 再调用。

主代理与子代理递归复用同一个内核（自相似原则）。
"""

from __future__ import annotations

import difflib
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .context import ContextLedger


class Agent:
    def __init__(
        self,
        agent_id: str,
        name: str,
        role_desc: str,
        llm: Any,
        toolbox: Any,
        gate: Any,
        approvals: Any,
        hooks: Any,
        bus: Any,
        workspace: str,
        mode: str = "auto",
        max_turns: int = 15,
        is_subagent: bool = False,
        spawn_fn: Callable[[str, str, str], str] | None = None,
        allowed_tools: set[str] | None = None,
        stop_flag: threading.Event | None = None,
        budget: int = 6000,
        parent_id: str | None = None,
    ) -> None:
        self.agent_id = agent_id
        self.name = name
        self.parent_id = parent_id
        self.role = role_desc
        self.llm = llm
        self.toolbox = toolbox
        self.gate = gate
        self.approvals = approvals
        self.hooks = hooks
        self.bus = bus
        self.workspace = workspace
        self.mode = mode
        self.max_turns = max_turns
        self.is_subagent = is_subagent
        self.spawn_fn = spawn_fn
        self.allowed_tools = allowed_tools
        self.stop_flag = stop_flag
        self.ledger = ContextLedger(budget, emit=self._emit)
        self.turn = 0

    # ---- 事件助手 ----------------------------------------------------

    def _emit(self, etype: str, title: str = "", level: str = "info",
              **detail: Any) -> dict[str, Any]:
        return self.bus.publish(
            etype,
            title=title,
            agent=self.agent_id,
            parent=self.parent_id,
            level=level,
            **detail,
        )

    def _stopped(self) -> bool:
        return bool(self.stop_flag and self.stop_flag.is_set())

    # ---- 系统提示词 --------------------------------------------------

    def _system_prompt(self) -> str:
        sub_note = (
            "你是子代理（空降兵）：没有主线对话历史，只有任务书；"
            "干完活交付结构化结论（以「结论：」开头）。"
            if self.is_subagent
            else "需要大范围探索时，派子代理（spawn_agent）：过程留在"
                 "子上下文，只有结论回流主线。"
        )
        tool_list = self.toolbox.describe_for_prompt(self.allowed_tools)
        return (
            f"你是一个{self.role}（agent-harness-lab 教学引擎）。\n\n"
            f"# 环境\n- 工作目录（沙箱）: {self.workspace}\n"
            f"- 可用工具: {tool_list}\n\n"
            f"# 行为纪律（仿 Claude Code）\n"
            f"- 优先用专用工具而不是 bash 凑合\n"
            f"- 覆盖已有文件前必须先读取\n"
            f"- 工具报错时读取错误信息并修正，而不是放弃\n"
            f"- {sub_note}"
        )

    # ---- 主循环 ------------------------------------------------------

    def run(self, task: str) -> str:
        tools_advertised = (
            sorted(self.allowed_tools)
            if self.allowed_tools is not None
            else self.toolbox.names()
        )
        self._emit(
            "agent_register",
            title=f"{self.name} 上场（{'子代理' if self.is_subagent else '主代理'}）",
            level="spawn",
            name=self.name,
            role=self.role,
            is_subagent=self.is_subagent,
            task=task,
            max_turns=self.max_turns,
            tools=tools_advertised,
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self._system_prompt()},
            {"role": "user", "content": task},
        ]
        call_id = 0

        for turn in range(1, self.max_turns + 1):
            self.turn = turn
            if self._stopped():
                return "（被用户停止）"
            self._emit("turn_start", title=f"第 {turn} 轮", turn=turn)

            self._emit(
                "llm_request",
                title="等待模型响应…",
                turn=turn,
                n_messages=len(messages),
            )
            text, calls = self.llm.chat(messages)
            messages.append({"role": "assistant", "content": text, "tool_calls": calls})
            self._emit(
                "llm_response",
                title=text[:60] or "（无文本）",
                text=text,
                n_calls=len(calls),
                tokens=self.ledger.estimate(text),
            )

            if not calls:
                final = self._try_finish(text, messages)
                if final is not None:
                    return final
                continue

            call_id = self._execute_calls(messages, calls, call_id)

            self.ledger.stats(messages, self.agent_id)
            pin = self.hooks.run_precompact(messages, self.agent_id)
            self.ledger.maybe_compact(messages, self.agent_id, pin=pin)

        self._emit(
            "error",
            title=f"达到 MAX_TURNS({self.max_turns}) 上限，强制停止",
            level="danger",
            reason="max_turns",
            message=f"MAX_TURNS({self.max_turns}) 上限",
        )
        return ""

    # ---- 收工与 Stop 钩子 --------------------------------------------

    def _try_finish(self, text: str, messages: list[dict[str, Any]]) -> str | None:
        if self.is_subagent:
            ok, reason = self.hooks.run_subagent_stop_hooks(
                {"final_text": text, "workspace": self.workspace}, self.agent_id,
            )
            hook_name = "SubagentStop"
        else:
            ok, reason = self.hooks.run_stop_hooks(
                {"workspace": self.workspace, "messages": messages}, self.agent_id,
            )
            hook_name = "Stop"
        if ok:
            if self.is_subagent:
                self._emit(
                    "subagent_done",
                    title=f"子代理收工：交付 {len(text)} 字结论",
                    level="spawn",
                    final=text,
                    turns=self.turn,
                )
            return text
        messages.append({"role": "user", "content": f"[{hook_name} 拦截] {reason}"})
        return None

    # ---- 统一安全管道（白名单 → PreToolUse → 权限门 → 审批） ---------

    def _authorize_tool(self, name: str, args: dict[str, Any],
                        is_spawn: bool = False) -> tuple[bool, str, str, str]:
        """返回 (allowed, deny_title_suffix, deny_result_msg, reason)。"""
        if self.allowed_tools is not None and name not in self.allowed_tools:
            if is_spawn:
                msg = (
                    "[权限拒绝] 子代理不允许再派发子代理"
                    "（spawn_agent 不在其工具白名单——嵌套派发被物理禁止）。"
                )
            else:
                msg = (
                    f"[权限拒绝] 工具 {name} 不在子代理工具白名单里"
                    "（只读工具 + MCP——从物理上防子代理乱改）。"
                )
            return False, "工具白名单拦截", msg, "工具不在白名单内"

        pre_ok, pre_reason = self.hooks.run_pre_tool_use(name, args, self.agent_id)
        if not pre_ok:
            return (
                False,
                "被 PreToolUse 钩子否决",
                f"[PreToolUse 钩子拒绝] {pre_reason}——请换一条路。",
                pre_reason,
            )

        verdict, reason = self.gate.check(name, args, self.mode, self.agent_id)
        if verdict == "confirm":
            ok, note, ap_id = self.approvals.request(self.agent_id, name, args, reason)
            self._emit(
                "approval_decision",
                title=f"人工审批 → {'批准' if ok else '拒绝'}",
                level="success" if ok else "danger",
                approval_id=ap_id,
                tool=name,
                allow=ok,
                note=note,
            )
            verdict = "allow" if ok else "deny"
            reason = note or reason

        if verdict != "allow":
            return (
                False,
                "被权限门拒绝",
                f"[权限拒绝] {reason}——请调整方案。",
                reason,
            )
        return True, "", "", ""

    # ---- 工具执行 ----------------------------------------------------

    def _execute_calls(self, messages: list[dict[str, Any]],
                       calls: list[dict[str, Any]], call_id: int) -> int:
        spawns = [c for c in calls if c["name"] == "spawn_agent"]
        others = [c for c in calls if c["name"] != "spawn_agent"]

        for c in others:
            if self._stopped():
                return call_id
            call_id += 1
            self._exec_single(messages, c, call_id)
        if spawns:
            call_id = self._exec_spawns(messages, spawns, call_id)
        return call_id

    def _exec_single(self, messages: list[dict[str, Any]],
                     c: dict[str, Any], call_id: int) -> None:
        name, args = c["name"], c.get("arguments") or {}
        wire = c.get("id") or f"c{call_id}"
        self._emit(
            "tool_call",
            title=f"{name}({self._brief(args)})",
            level="tool",
            tool=name,
            args=args,
            call_id=call_id,
            wire=wire,
        )

        allowed, deny_suffix, deny_msg, deny_reason = self._authorize_tool(name, args)
        if not allowed:
            self._append_tool(messages, wire, name, deny_msg)
            self._emit(
                "tool_result",
                title=f"{name} → {deny_suffix}",
                level="danger",
                tool=name,
                call_id=call_id,
                wire=wire,
                result=deny_msg[:200],
                ok=False,
                reason=deny_reason,
            )
            return

        spec = self.toolbox.get(name)
        elapsed = 0.0
        diff: str | None = None
        if spec is None:
            raw = (
                f"[错误] 未知工具: {name}（可用工具: "
                f"{self.toolbox.describe_for_prompt(self.allowed_tools)}）"
            )
        else:
            t0 = time.monotonic()
            diff = self._diff_if_write(name, args)
            try:
                raw = spec["fn"](args, agent_id=self.agent_id)
            except Exception as e:
                raw = f"[异常] {type(e).__name__}: {e}"
            elapsed = round(time.monotonic() - t0, 3)

        result = self.ledger.truncate(raw)
        self._append_tool(messages, wire, name, result)
        first_line = result.splitlines()[0] if result else "(空)"
        is_err = result.startswith(("[错误]", "[异常]", "[权限拒绝]"))
        extra = {"diff": diff} if diff else {}
        self._emit(
            "tool_result",
            title=f"{name} → {first_line[:48]}",
            level="danger" if is_err else "success",
            tool=name,
            call_id=call_id,
            wire=wire,
            result=result[:400],
            full_chars=len(raw),
            elapsed=elapsed,
            truncated=len(raw) != len(result),
            ok=not is_err,
            **extra,
        )

        # PostToolUse 钩子对所有非报错工具统一触发（written_path 仅写文件时非空）
        if not is_err:
            written = (
                self._resolve_written(str(args.get("path", "")))
                if name == "write_file"
                else ""
            )
            self.hooks.run_post_tool_use(name, args, written, result, self.agent_id)

    def _diff_if_write(self, name: str, args: dict[str, Any]) -> str | None:
        if name != "write_file":
            return None
        old = self.toolbox.read_raw(self.agent_id, str(args.get("path", "")))
        if old is None:
            return None
        new = str(args.get("content", ""))
        lines = list(difflib.unified_diff(
            old.splitlines(), new.splitlines(), "旧内容", "新内容", lineterm="", n=1,
        ))
        return "\n".join(lines[:60])

    def _resolve_written(self, rel: str) -> str:
        try:
            return os.path.realpath(os.path.join(self.workspace, rel))
        except (OSError, TypeError, ValueError):
            return ""

    def _exec_spawns(self, messages: list[dict[str, Any]],
                     spawns: list[dict[str, Any]], call_id: int) -> int:
        """spawn_agent（Task 工具）走统一安全管道，并保留与 tool_call 一致的 call_id。"""
        outcomes: list[tuple[str, int, str, str, str]] = []
        for c in spawns:
            if self._stopped():
                break
            call_id += 1
            name, args = c["name"], c.get("arguments") or {}
            wire = c.get("id") or f"c{call_id}"
            sub_name = str(args.get("name", "子代理"))
            self._emit(
                "tool_call",
                title=f"spawn_agent({sub_name})——派发子代理",
                level="spawn",
                tool=name,
                args=args,
                call_id=call_id,
                wire=wire,
            )

            allowed, _, deny_msg, _ = self._authorize_tool(name, args, is_spawn=True)
            if not allowed:
                outcomes.append(("deny", call_id, wire, sub_name, deny_msg))
                continue
            outcomes.append(("run", call_id, wire, sub_name, str(args.get("prompt", ""))))

        def _run_one(sub_name: str, prompt: str) -> tuple[bool, str]:
            if self.spawn_fn is None:
                return False, "[权限拒绝] 当前 agent 未配置派发能力（嵌套派发被禁止）。"
            try:
                return True, self.spawn_fn(self.agent_id, sub_name, prompt)
            except Exception as e:
                return False, f"[异常] 子代理执行失败 ({type(e).__name__}): {e}"

        run_idx = [i for i, o in enumerate(outcomes) if o[0] == "run"]
        finals: dict[int, tuple[bool, str]] = {}
        if len(run_idx) == 1:
            idx0 = run_idx[0]
            finals[idx0] = _run_one(outcomes[idx0][3], outcomes[idx0][4])
        elif run_idx:
            with ThreadPoolExecutor(max_workers=len(run_idx)) as ex:
                fut_map = {
                    ex.submit(_run_one, outcomes[i][3], outcomes[i][4]): i
                    for i in run_idx
                }
                for fut, i in fut_map.items():
                    finals[i] = fut.result()

        for i, (kind, cid, wire, sub_name, payload) in enumerate(outcomes):
            if kind == "deny":
                self._append_tool(messages, wire, "spawn_agent", payload)
                self._emit(
                    "tool_result",
                    title=f"spawn_agent({sub_name}) → 被拒绝",
                    level="danger",
                    tool="spawn_agent",
                    call_id=cid,
                    wire=wire,
                    result=payload[:200],
                    ok=False,
                )
                continue
            ok, final = finals[i]
            if not ok:
                result = self.ledger.truncate(final)
                self._append_tool(messages, wire, "spawn_agent", result)
                self._emit(
                    "tool_result",
                    title=f"spawn_agent({sub_name}) → 执行异常",
                    level="danger",
                    tool="spawn_agent",
                    call_id=cid,
                    wire=wire,
                    result=result[:400],
                    full_chars=len(final),
                    ok=False,
                )
                continue
            result = self.ledger.truncate(f"[子代理 {sub_name} 收工] {final}")
            self._append_tool(messages, wire, "spawn_agent", result)
            self._emit(
                "tool_result",
                title=f"子代理「{sub_name}」结论已回流（{len(final)} 字）",
                level="spawn",
                tool="spawn_agent",
                call_id=cid,
                wire=wire,
                result=result[:400],
                full_chars=len(result),
                ok=True,
            )
            self.hooks.run_post_tool_use(
                "spawn_agent", {"name": sub_name, "prompt": payload}, "", result, self.agent_id,
            )
        return call_id

    # ---- 小工具 ------------------------------------------------------

    def _append_tool(self, messages: list[dict[str, Any]], wire_id: str,
                     name: str, content: str) -> None:
        messages.append({
            "role": "tool",
            "tool_call_id": wire_id,
            "name": name,
            "content": content,
        })

    @staticmethod
    def _brief(args: dict[str, Any] | None) -> str:
        inner = ", ".join(f"{k}: {str(v)[:40]}" for k, v in (args or {}).items())
        return inner[:72]
