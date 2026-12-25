# -*- coding: utf-8 -*-
"""
mcp_client.py —— 最小 MCP 客户端（仅标准库，stdio JSON-RPC 2.0）

三步标准握手（换行分帧）：
    1. initialize
    2. notifications/initialized
    3. tools/list
之后 tools/call 通过独立子进程执行，并对模型透明注册进 ToolBox。
"""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import threading
from typing import Any, Callable


class MCPClient:
    def __init__(self, emit: Callable[..., Any], server_cmd: list[str],
                 name: str = "mcp") -> None:
        self.emit = emit
        self.name = name
        self.server_cmd = list(server_cmd)
        self.proc: subprocess.Popen[str] | None = None
        self.tools: list[dict[str, Any]] = []
        self._pending: dict[int, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._ids = itertools.count(1)
        self._reader: threading.Thread | None = None
        self.server_info: dict[str, Any] = {}

    # ---- 上下文管理 --------------------------------------------------

    def __enter__(self) -> MCPClient:
        self.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.stop()

    # ---- 生命周期 ----------------------------------------------------

    def is_alive(self) -> bool:
        proc = self.proc
        return proc is not None and proc.poll() is None

    def start(self) -> list[dict[str, Any]]:
        # 强制子进程 stdin/stdout 走 UTF-8，避免中文 Windows 默认 GBK 导致握手解码失败
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        proc = subprocess.Popen(
            self.server_cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
        )
        self.proc = proc
        self._reader = threading.Thread(
            target=self._read_loop,
            args=(proc,),
            daemon=True,
            name=f"mcp-reader-{self.name}",
        )
        self._reader.start()

        try:
            resp = self._request("initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "agent-harness-lab", "version": "1.0"},
            }, timeout=15)
            self.server_info = (resp or {}).get("serverInfo", {})
            self._notify("notifications/initialized", {})
            resp = self._request("tools/list", {}, timeout=15)
            self.tools = (resp or {}).get("tools", [])
        except Exception:
            self.stop()
            raise

        self.emit(
            "mcp_connect",
            title=f"MCP 已连接：{self.server_info.get('name', self.name)}"
                  f"（{len(self.tools)} 个工具）",
            level="spawn",
            server=self.server_info,
            tools=[t["name"] for t in self.tools],
        )
        return self.tools

    def stop(self) -> None:
        """幂等停止子进程并回收全部管道，确保零 ResourceWarning。"""
        with self._write_lock:
            proc, self.proc = self.proc, None
        if proc is None:
            return

        try:
            if proc.stdin and not proc.stdin.closed:
                try:
                    proc.stdin.close()
                except (OSError, ValueError):
                    pass
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            else:
                proc.wait(timeout=5)
        finally:
            self._fail_all_pending("MCP client 已停止")
            reader = self._reader
            if reader and reader.is_alive() and reader is not threading.current_thread():
                reader.join(timeout=2)
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                if pipe and not pipe.closed:
                    try:
                        pipe.close()
                    except (OSError, ValueError):
                        pass

    # ---- JSON-RPC ----------------------------------------------------

    def _send(self, obj: dict[str, Any]) -> None:
        payload = json.dumps(obj, ensure_ascii=False) + "\n"
        with self._write_lock:
            proc = self.proc
            if proc is None or proc.stdin is None or proc.stdin.closed:
                raise RuntimeError("MCP server 进程未运行或已关闭")
            proc.stdin.write(payload)
            proc.stdin.flush()

    def _request(self, method: str, params: dict[str, Any],
                 timeout: float = 30) -> dict[str, Any] | None:
        rid = next(self._ids)
        holder: dict[str, Any] = {
            "event": threading.Event(),
            "msg": None,
            "done": False,
        }
        # 先登记等待槽再发送请求，杜绝超快响应竞态
        with self._lock:
            self._pending[rid] = holder
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            if not holder["event"].wait(timeout):
                raise TimeoutError(f"MCP 请求超时: {method}")
        finally:
            with self._lock:
                self._pending.pop(rid, None)

        with self._lock:
            result = holder["msg"]
        if isinstance(result, dict) and "error" in result:
            raise RuntimeError(f"MCP 错误: {result['error']}")
        return (result or {}).get("result") if isinstance(result, dict) else None

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _fail_all_pending(self, message: str) -> None:
        events: list[threading.Event] = []
        with self._lock:
            for holder in self._pending.values():
                if not holder["done"]:
                    holder["msg"] = {"error": {"message": message}}
                    holder["done"] = True
                    events.append(holder["event"])
        for ev in events:
            ev.set()

    def _read_loop(self, proc: subprocess.Popen[str]) -> None:
        """读者线程：按行收应答并按 id 唤醒调用方；EOF 时立即唤醒所有挂起请求。"""
        stdout = proc.stdout
        if stdout is None:
            self._fail_all_pending("MCP server stdout 不可用")
            return
        try:
            for line in stdout:
                text = line.strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                rid = msg.get("id")
                if rid is None:
                    continue
                ev: threading.Event | None = None
                with self._lock:
                    holder = self._pending.get(rid)
                    if holder is not None and not holder["done"]:
                        holder["msg"] = msg
                        holder["done"] = True
                        ev = holder["event"]
                if ev is not None:
                    ev.set()
        except (OSError, ValueError):
            pass
        finally:
            self._fail_all_pending("MCP server 进程已退出")

    # ---- 工具调用 ----------------------------------------------------

    def call(self, tool_name: str, arguments: dict[str, Any],
             timeout: float = 30) -> str:
        result = self._request(
            "tools/call",
            {"name": tool_name, "arguments": arguments},
            timeout=timeout,
        )
        content = (result or {}).get("content") or []
        parts = [c.get("text", "") for c in content if c.get("type") == "text"]
        return "\n".join(parts) or "(MCP 空结果)"

    def register_into(self, toolbox: Any, prefix: str = "mcp_") -> None:
        """把服务端工具清单注册进 ToolBox——跨进程工具对模型透明。"""
        source = str(self.server_info.get("name", self.name))
        for t in self.tools:
            name = prefix + t["name"]
            props = list((t.get("inputSchema") or {}).get("properties", {}))
            toolbox.register_mcp(
                name,
                f"[MCP:{source}] {t.get('description', '')}",
                props,
                lambda args, agent_id=None, _tn=t["name"]: self.call(_tn, args),
                source=source,
            )
