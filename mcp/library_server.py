# -*- coding: utf-8 -*-
"""
library_server.py —— 资料库 MCP Server（stdio JSON-RPC 2.0，仅标准库）

把本地 Markdown 资料库封装成 3 个标准 MCP 工具：
    library_outline  两级目录概览（有什么可读的）
    library_search   全文关键词检索（file | 行号 | 摘录）
    library_read     分页读取（带行号，防一次性灌爆上下文）

默认使用环境变量 AGENT_LAB_LIBRARY_ROOT 或仓库内置 sample_library/，零硬编码。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Callable

_LAB_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ROOT: str = (
    os.environ.get("AGENT_LAB_LIBRARY_ROOT")
    or str(_LAB_ROOT / "sample_library")
)
ROOT: str = DEFAULT_ROOT

SERVER_INFO: dict[str, str] = {"name": "library-knowledge", "version": "1.0"}

TOOL_DEFS: list[dict[str, Any]] = [
    {
        "name": "library_outline",
        "description": (
            "列出资料库两级目录概览（目录名 + md 文件清单），"
            "用于先摸清有什么可读。参数: {}"
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "library_search",
        "description": (
            "全文关键词检索（大小写不敏感），返回 file | 行号 | 摘录，"
            "最多 20 条。参数: {query: 关键词, max_results?: 数字}"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer"},
            },
        },
    },
    {
        "name": "library_read",
        "description": (
            "读取资料库中一个 md 文件（带行号，默认前 60 行，可翻页）。"
            "参数: {path: 相对路径, offset?: 行号, limit?: 行数}"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "offset": {"type": "integer"},
                "limit": {"type": "integer"},
            },
        },
    },
]


def _safe(path: str) -> Path:
    """路径安检：只许读资料库根目录内的文件。"""
    root = Path(ROOT).resolve()
    real = (root / path).resolve()
    if not real.is_relative_to(root):
        raise PermissionError(f"路径越界: {path}")
    return real


def tool_outline(_args: dict[str, Any]) -> str:
    root = Path(ROOT)
    if not root.is_dir():
        return f"[错误] 资料库目录不存在: {ROOT}"
    lines = [f"资料库根目录: {ROOT}"]
    top_mds = sorted(root.glob("*.md"))[:20]
    for f in top_mds:
        lines.append(f"  {f.name}  ({f.stat().st_size // 1024}KB)")
    for d in sorted(root.iterdir()):
        if d.is_dir() and not d.name.startswith("."):
            lines.append(f"[目录] {d.name}/")
            for f in sorted(d.glob("*.md"))[:20]:
                lines.append(f"    {f.name}  ({f.stat().st_size // 1024}KB)")
    return "\n".join(lines)


def tool_search(args: dict[str, Any]) -> str:
    query = str(args.get("query") or "").strip()
    if not query:
        return "[错误] 缺少 query"
    raw_max = args.get("max_results")
    max_results = max(1, min(int(20 if raw_max in (None, "") else raw_max), 100))
    q = query.lower()
    root = Path(ROOT)
    if not root.is_dir():
        return f"[错误] 资料库目录不存在: {ROOT}"
    hits: list[str] = []
    for md in sorted(root.rglob("*.md")):
        if len(hits) >= max_results:
            break
        try:
            with open(md, "r", encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f, 1):
                    if q in line.lower():
                        rel = md.relative_to(root).as_posix()
                        hits.append(f"{rel} | L{i} | {line.strip()[:80]}")
                        if len(hits) >= max_results:
                            break
        except OSError:
            continue
    return "\n".join(hits) or f"(没有命中「{query}」的段落)"


def tool_read(args: dict[str, Any]) -> str:
    path = args.get("path")
    if not path:
        return "[错误] 缺少 path"
    real = _safe(str(path))
    if not real.is_file():
        return f"[错误] 文件不存在: {path}（可用 library_search / library_outline 找文件名）"
    lines = real.read_text(encoding="utf-8", errors="replace").splitlines()
    raw_offset = args.get("offset")
    raw_limit = args.get("limit")
    offset = max(int(1 if raw_offset in (None, "") else raw_offset), 1)
    limit = max(1, min(int(60 if raw_limit in (None, "") else raw_limit), 200))
    chunk = lines[offset - 1: offset - 1 + limit]
    body = "\n".join(f"{i:>4} | {line}" for i, line in enumerate(chunk, start=offset))
    if offset - 1 + limit < len(lines):
        body += f"\n…[截断] 共 {len(lines)} 行，可用 offset 翻页"
    return body or "(空文件)"


HANDLERS: dict[str, Callable[[dict[str, Any]], str]] = {
    "library_outline": tool_outline,
    "library_search": tool_search,
    "library_read": tool_read,
}


def handle(msg: Any) -> dict[str, Any] | None:
    """处理一条 JSON-RPC 2.0 请求；通知类（notifications/*）返回 None。"""
    if not isinstance(msg, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request"},
        }
    method = str(msg.get("method") or "")
    if method.startswith("notifications/"):
        return None
    if method == "initialize":
        result: dict[str, Any] = {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        }
    elif method == "tools/list":
        result = {"tools": TOOL_DEFS}
    elif method == "tools/call":
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        name = params.get("name")
        arguments = params.get("arguments")
        if not isinstance(arguments, dict):
            arguments = {}
        fn = HANDLERS.get(str(name))
        try:
            text = fn(arguments) if fn else f"[错误] 未知工具: {name}"
            result = {"content": [{"type": "text", "text": text}]}
        except Exception as e:
            result = {
                "content": [{"type": "text", "text": f"[异常] {type(e).__name__}: {e}"}],
                "isError": True,
            }
    elif method == "ping":
        result = {}
    else:
        return {
            "jsonrpc": "2.0",
            "id": msg.get("id"),
            "error": {"code": -32601, "message": f"unknown method: {method}"},
        }
    return {"jsonrpc": "2.0", "id": msg.get("id"), "result": result}


def main() -> None:
    global ROOT
    ROOT = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_ROOT
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        try:
            msg = json.loads(text)
        except json.JSONDecodeError:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error"},
            }
            sys.stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        out = handle(msg)
        if out is not None:
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
