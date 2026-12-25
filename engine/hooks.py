# -*- coding: utf-8 -*-
"""
hooks.py —— 生命周期钩子（核心稳定，边缘可编程）

引擎实现五处生命周期钩子：
    PreToolUse   工具执行前（可否决）
    PostToolUse  工具执行后（观察点，不可撤销）
    PreCompact   压缩前（可钉住必须保留的消息）
    Stop         主代理收工前（物理质量门禁）
    SubagentStop 子代理收工前（校验产出格式）
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

HOOKS_CONFIG = Path(__file__).resolve().parent.parent / "config" / "hooks.json"
_MAX_LINT_BYTES = 1_048_576


def _load_config() -> dict[str, Any]:
    try:
        with open(HOOKS_CONFIG, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


# ---- 钩子实现 -------------------------------------------------------

def stop_gate_report_exists(ctx: dict[str, Any]) -> tuple[bool, str]:
    """Stop 钩子：主代理收工前，workspace 里必须已产出 report.md。"""
    report = Path(ctx["workspace"]) / "report.md"
    if report.exists():
        return True, "report.md 已存在，允许收工"
    return False, "Stop 钩子拦截：report.md 还没写出来，不许停——先完成报告再收工。"


def stop_gate_tests_pass(ctx: dict[str, Any]) -> tuple[bool, str]:
    """Stop 钩子（场景 C）：收工前真跑一遍 workspace/calc.py，exit 0 才放行。"""
    ws = Path(ctx["workspace"])
    script = ws / "calc.py"
    if not script.exists():
        return False, "Stop 钩子拦截：calc.py 还不存在，不许停。"
    with subprocess.Popen(
        [sys.executable, "calc.py"],
        cwd=ws,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    ) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            return False, "Stop 钩子拦截：calc.py 运行超时——修好再收工。"
        returncode = proc.returncode
    if returncode == 0:
        return True, "calc.py 运行通过（exit 0），允许收工"
    tail = (stderr or stdout or "").strip().splitlines()
    reason = tail[-1] if tail else "未知错误"
    return False, (
        f"Stop 钩子拦截：calc.py 运行失败（exit {returncode}: "
        f"{reason[:80]}）——修好再收工。"
    )


def subagent_format_gate(ctx: dict[str, Any]) -> tuple[bool, str]:
    """SubagentStop 钩子：子代理最终结论必须以「结论：」开头。"""
    last = str(ctx.get("final_text", ""))
    if last.strip().startswith("结论"):
        return True, "格式合格"
    return False, (
        "SubagentStop 钩子拦截：最终结论必须以「结论：」开头"
        "（主线要的是一页纸结论，不是散文）——请按格式重述。"
    )


def precompact_pin_decisions(ctx: dict[str, Any]) -> set[str]:
    """PreCompact 钩子：压缩前钉住「权限拒绝/审批拒绝」类教训消息。"""
    pin: set[str] = set()
    for m in ctx.get("messages", []):
        if (m.get("role") == "tool"
                and str(m.get("content", "")).startswith(("[权限拒绝]", "[审批拒绝]"))):
            tid = m.get("tool_call_id")
            if tid is not None:
                pin.add(str(tid))
    return pin


def protect_ideas_md(ctx: dict[str, Any]) -> tuple[bool, str]:
    """PreToolUse 钩子：否决对受保护文件 ideas.md 的写入（规范化路径防绕过）。"""
    if ctx.get("tool") == "write_file":
        raw_path = str((ctx.get("args") or {}).get("path", "")).strip()
        norm_path = Path(raw_path.replace("\\", "/")).as_posix().lstrip("./")
        if norm_path == "ideas.md":
            return False, "PreToolUse 钩子保护：ideas.md 是受保护文件（演示钩子否决）"
    return True, ""


def write_check(ctx: dict[str, Any]) -> tuple[bool, str]:
    """PostToolUse 钩子：write_file 落盘后自动检查（观察点，不撤销写入）。"""
    path = ctx.get("written_path")
    if not path:
        return True, ""
    try:
        p = Path(path)
        size = p.stat().st_size
        if size > _MAX_LINT_BYTES:
            return True, f"自动检查跳过：文件较大（{size} 字节）"
        data = p.read_text(encoding="utf-8")
        if not data.strip():
            return False, "自动检查：写入的文件是空的？"
        return True, f"自动检查通过：非空、UTF-8 可读（{len(data)} 字符）"
    except (OSError, UnicodeDecodeError) as e:
        return False, f"自动检查异常: {e}"


HOOK_REGISTRY: dict[str, Callable[[dict[str, Any]], Any]] = {
    "stop_gate_report_exists": stop_gate_report_exists,
    "stop_gate_tests_pass": stop_gate_tests_pass,
    "subagent_format_gate": subagent_format_gate,
    "precompact_pin_decisions": precompact_pin_decisions,
    "protect_ideas_md": protect_ideas_md,
    "write_check": write_check,
}


class HookRunner:
    def __init__(self, emit: Callable[..., Any], config: dict[str, Any] | None = None,
                 parent_of: Callable[[str], str | None] | None = None) -> None:
        self.emit = emit
        self.cfg: dict[str, Any] = config if config is not None else _load_config()
        self._parent_of: Callable[[str], str | None] = parent_of or (lambda _agent: None)

    def _emit_for(self, **kw: Any) -> Any:
        kw["parent"] = self._parent_of(kw.get("agent", "main"))
        return self.emit(**kw)

    def _use_list(self, event: str) -> list[str]:
        """enabled=false 时返回空列表——开关必须真的生效。"""
        block = (self.cfg.get("hooks") or {}).get(event) or {}
        if not block.get("enabled", False):
            return []
        return list(block.get("use") or [])

    def _run_gate_hooks(self, event: str, ctx: dict[str, Any], agent: str,
                        reject_word: str = "拦截",
                        extra: dict[str, Any] | None = None) -> tuple[bool, str]:
        for name in self._use_list(event):
            fn = HOOK_REGISTRY.get(name)
            if not fn:
                continue
            try:
                ok, reason = fn(ctx)
            except Exception as e:
                ok, reason = False, f"{event} 钩子 {name} 执行异常: {e}"
            payload = {
                "hook": name,
                "event": event,
                "allow": ok,
                "reason": reason,
                **(extra or {}),
            }
            self._emit_for(
                etype="hook_eval",
                title=f"{event} 钩子 {name} → {'放行' if ok else reject_word}",
                agent=agent,
                level="hook" if ok else "danger",
                **payload,
            )
            if not ok:
                return False, reason
        return True, ""

    def run_stop_hooks(self, ctx: dict[str, Any], agent: str) -> tuple[bool, str]:
        return self._run_gate_hooks("Stop", ctx, agent, reject_word="拦截")

    def run_subagent_stop_hooks(self, ctx: dict[str, Any], agent: str) -> tuple[bool, str]:
        return self._run_gate_hooks("SubagentStop", ctx, agent, reject_word="拦截")

    def run_precompact(self, messages: list[dict[str, Any]], agent: str) -> set[str]:
        pin: set[str] = set()
        used: list[str] = []
        for name in self._use_list("PreCompact"):
            fn = HOOK_REGISTRY.get(name)
            if not fn:
                continue
            got = fn({"messages": messages, "agent": agent})
            cleaned = {str(x) for x in (got or ()) if x is not None}
            if cleaned:
                used.append(name)
                pin |= cleaned
        if pin:
            hook_label = used[0] if len(used) == 1 else ",".join(used)
            self._emit_for(
                etype="hook_eval",
                title=f"PreCompact 钩子钉住 {len(pin)} 条消息不压缩",
                agent=agent,
                level="hook",
                hook=hook_label,
                event="PreCompact",
                allow=True,
                pinned=sorted(pin),
            )
        return pin

    def run_pre_tool_use(self, tool: str, args: dict[str, Any],
                         agent: str) -> tuple[bool, str]:
        return self._run_gate_hooks(
            "PreToolUse",
            {"tool": tool, "args": args, "agent": agent},
            agent,
            reject_word="否决",
            extra={"tool": tool},
        )

    def run_post_tool_use(self, tool: str, args: dict[str, Any],
                          written_path: str, result: str, agent: str) -> None:
        """PostToolUse：工具执行后观察点，不可撤销执行。"""
        for name in self._use_list("PostToolUse"):
            fn = HOOK_REGISTRY.get(name)
            if not fn:
                continue
            try:
                ok, message = fn({
                    "tool": tool,
                    "args": args,
                    "written_path": written_path,
                    "result": result,
                    "agent": agent,
                })
            except Exception as e:
                ok, message = False, f"PostToolUse 异常: {e}"
            if not message:
                continue
            self._emit_for(
                etype="hook_eval",
                title=f"PostToolUse 钩子 {name}：{message}",
                agent=agent,
                level="hook" if ok else "danger",
                hook=name,
                event="PostToolUse",
                allow=ok,
                message=message,
            )
