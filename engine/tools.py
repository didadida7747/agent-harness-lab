# -*- coding: utf-8 -*-
"""
tools.py —— 工具系统：声明(schema) + 执行(fn) 三件套

设计要点：
  - read_file 带行号与分页，错误信息可行动
  - 读前写后护栏：覆盖已存在文件前必须先 read 过
  - 路径沙箱：所有文件操作严格限制在 workspace 目录内
  - 线程安全：并行子代理共享同一 ToolBox，通过 RLock 保护注册表与已读集合
"""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable

TOOL_RESULT_CHAR_LIMIT = 1200   # 工具结果裁剪阈值
BASH_TIMEOUT_SECONDS = 20


def _strip_win_extended_prefix(path: str) -> str:
    """剥离 Windows 扩展路径前缀（\\\\?\\ / \\\\?\\UNC\\），避免并发 realpath 误判越界。"""
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\"):
        return path[4:]
    return path


class ToolBox:
    """线程安全的工具注册表。每个工具: name -> {description, params, fn, risk}。"""

    def __init__(self, workspace: str | Path) -> None:
        self._ws_path = Path(_strip_win_extended_prefix(str(Path(workspace).resolve())))
        self.workspace = str(self._ws_path)
        self._ws_norm = os.path.normcase(self.workspace)
        self._lock = threading.RLock()
        self._registry: dict[str, dict[str, Any]] = {}
        self._read_before_write: dict[str, set[str]] = {}

        self.register(
            "list_dir", self.tool_list_dir, risk="read",
            params=["path"],
            description="列出沙箱内目录内容。参数: {path: 目录路径, 默认'.'}",
        )
        self.register(
            "read_file", self.tool_read_file, risk="read",
            params=["path", "offset", "limit"],
            description="读取文件（带行号，默认前50行，可 offset/limit 翻页）。"
                        "参数: {path, offset?, limit?}",
        )
        self.register(
            "write_file", self.tool_write_file, risk="write",
            params=["path", "content"],
            description="写入文本文件；覆盖已存在文件前必须先 read 过。"
                        "参数: {path, content}",
        )
        self.register(
            "run_bash", self.tool_run_bash, risk="exec",
            params=["command"],
            description="执行 shell 命令（危险！危险命令被 deny 规则拦截，"
                        "其余在 default 模式下需要人工审批）。参数: {command}",
        )
        self.register(
            "spawn_agent", self.tool_spawn_agent, risk="meta",
            params=["name", "prompt"],
            description="派发一个子代理（Task 工具）：给它一段自包含的任务书，"
                        "它在独立上下文里跑完自己的循环，最终结论作为工具结果"
                        "返回。参数: {name: 子代理名, prompt: 任务书}",
        )

    # ---- 注册与查询 --------------------------------------------------

    def register(self, name: str, fn: Callable[..., str], description: str,
                 params: list[str], risk: str = "read") -> None:
        with self._lock:
            self._registry[name] = {
                "fn": fn,
                "description": description,
                "params": list(params),
                "risk": risk,
            }

    def register_mcp(self, name: str, description: str, params: list[str],
                     caller: Callable[..., str], source: str) -> None:
        """MCP 工具与本地工具同台注册——模型视角无差别。"""
        with self._lock:
            self._registry[name] = {
                "fn": caller,
                "description": description,
                "params": list(params),
                "risk": "read",
                "mcp": source,
            }

    def get(self, name: str) -> dict[str, Any] | None:
        with self._lock:
            return self._registry.get(name)

    def names(self) -> list[str]:
        with self._lock:
            return list(self._registry)

    def openai_schema(self, allowed_tools: set[str] | None = None) -> list[dict[str, Any]]:
        """转 OpenAI tools 格式（description 即提示词工程）。"""
        with self._lock:
            items = list(self._registry.items())
        return [
            {
                "type": "function",
                "function": {
                    "name": n,
                    "description": t["description"],
                    "parameters": {
                        "type": "object",
                        "properties": {k: {"type": "string"} for k in t["params"]},
                    },
                },
            }
            for n, t in items
            if allowed_tools is None or n in allowed_tools
        ]

    # ---- 沙箱安检 ----------------------------------------------------

    def _sandbox_path(self, agent_id: str, path: str) -> str:
        ws_path = self._ws_path
        # 剥离 Windows 并发 realpath 可能附带的 \\?\ 扩展前缀后再做大小写无关前缀校验
        real = _strip_win_extended_prefix(os.path.realpath(os.path.join(self.workspace, path)))
        real_norm = os.path.normcase(real)
        if not (real_norm == self._ws_norm or real_norm.startswith(self._ws_norm + os.sep)):
            raise PermissionError(f"路径越界（沙箱只允许访问 {ws_path}）：{path}")
        with self._lock:
            self._read_before_write.setdefault(agent_id, set())
        return real

    def mark_read(self, agent_id: str, real_path: str) -> None:
        with self._lock:
            self._read_before_write.setdefault(agent_id, set()).add(real_path)

    def _has_read(self, agent_id: str, real_path: str) -> bool:
        with self._lock:
            return real_path in self._read_before_write.get(agent_id, set())

    def read_raw(self, agent_id: str, rel_path: str) -> str | None:
        """harness 侧读取原始内容（diff 用），不计入读前写后集合。"""
        try:
            real = self._sandbox_path(agent_id, rel_path)
            if not os.path.isfile(real):
                return None
            with open(real, "r", encoding="utf-8", errors="replace") as f:
                return f.read()
        except (OSError, PermissionError, ValueError, TypeError):
            return None

    # ---- 文件与命令工具 ----------------------------------------------

    def tool_list_dir(self, args: dict[str, Any], agent_id: str = "main") -> str:
        target = self._sandbox_path(agent_id, args.get("path", "."))
        if not os.path.isdir(target):
            return f"[错误] 目录不存在: {target}（提示：先用 path='.' 列出根目录）"
        lines: list[str] = []
        for name in sorted(os.listdir(target)):
            full = os.path.join(target, name)
            try:
                is_dir = os.path.isdir(full)
                kind = "dir " if is_dir else "file"
                size: int | str = "-" if is_dir else os.path.getsize(full)
            except OSError:
                continue
            lines.append(f"{kind} {size:>8}  {name}")
        return "\n".join(lines) or "(空目录)"

    def tool_read_file(self, args: dict[str, Any], agent_id: str = "main") -> str:
        path = self._sandbox_path(agent_id, args["path"])
        if not os.path.isfile(path):
            return f"[错误] 文件不存在: {path}（可以先用 list_dir 确认文件名）"
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        raw_offset = args.get("offset", 1)
        raw_limit = args.get("limit", 50)
        offset = max(int(1 if raw_offset in (None, "") else raw_offset), 1)
        limit = max(1, min(int(50 if raw_limit in (None, "") else raw_limit), 200))
        chunk = lines[offset - 1: offset - 1 + limit]
        body = "".join(f"{i:>4} | {line}" for i, line in enumerate(chunk, start=offset))
        if offset - 1 + limit < len(lines):
            remain = len(lines) - (offset - 1 + limit)
            body += f"\n…[截断] 共 {len(lines)} 行，还有 {remain} 行，可用 offset 翻页"
        self.mark_read(agent_id, path)
        return body or "(空文件)"

    def tool_write_file(self, args: dict[str, Any], agent_id: str = "main") -> str:
        path = self._sandbox_path(agent_id, args["path"])
        content = args["content"]
        exists = os.path.exists(path)
        if exists and not self._has_read(agent_id, path):
            return (
                "[错误] 拒绝写入：该文件已存在但你没有 read 过它。"
                "先 read_file 再 write，防止凭记忆覆盖新内容。"
            )
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        self.mark_read(agent_id, path)
        return f"[成功] 已写入 {args['path']}（{len(content)} 字符）"

    def tool_run_bash(self, args: dict[str, Any], agent_id: str = "main") -> str:
        del agent_id
        with subprocess.Popen(
            args["command"],
            shell=True,
            cwd=self.workspace,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        ) as proc:
            try:
                stdout, stderr = proc.communicate(timeout=BASH_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                return f"[错误] 命令执行超时（>{BASH_TIMEOUT_SECONDS}s）"
            out = (stdout or "") + (stderr or "")
            return f"exit={proc.returncode}\n{out}"

    def tool_spawn_agent(self, args: dict[str, Any], agent_id: str = "main") -> str:
        """占位实现——真正执行由 orchestrator 拦截。"""
        del args, agent_id
        return "[引擎内部错误] spawn_agent 应由 orchestrator 拦截执行"

    # ---- 系统提示词素材 ----------------------------------------------

    def describe_for_prompt(self, allowed_tools: set[str] | None = None) -> str:
        with self._lock:
            names = list(self._registry)
        if allowed_tools is not None:
            names = [n for n in names if n in allowed_tools]
        return ", ".join(names)
