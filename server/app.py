# -*- coding: utf-8 -*-
"""
app.py —— Web 服务（仅标准库 ThreadingHTTPServer）

路由：
    GET  / , /styles.css , /js/*    安全静态资源（严格防路径穿越）
    GET  /api/config                场景/模式清单 + 资料库路径
    POST /api/runs                  发起运行 {scenario, mode, llm, api, pacing, compact_demo}
    GET  /api/runs                  历史运行列表（实时态优先去重）
    GET  /api/runs/<id>             某次运行的完整事件流（回放数据）
    GET  /api/runs/<id>/events      SSE 实时直播（断线重连自动补历史）
    POST /api/runs/<id>/approve     审批 {approval_id, decision, note}
    POST /api/runs/<id>/stop        停止运行
    POST /api/runs/<id>/feedback    人工验收评分 {stars, note}
    GET  /api/runs/<id>/state       前端刷新后重同步（待审批 + 状态）
    GET  /api/workspace[ /file ]    按 run_id 读取沙箱产物
    GET  /api/mcp/tools , POST /api/mcp/call  MCP 工具探针
    GET  /api/mechanisms , /api/mechanism/<type>  机制地图与原文摘录
"""

from __future__ import annotations

import atexit
import json
import math
import os
import queue
import re
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

LAB_ROOT = Path(__file__).resolve().parent.parent
if str(LAB_ROOT) not in sys.path:
    sys.path.insert(0, str(LAB_ROOT))

import scenarios                                      # noqa: E402
from engine import mechanisms                         # noqa: E402
from engine.mcp_client import MCPClient               # noqa: E402
from engine.orchestrator import Orchestrator, RUNS_DIR  # noqa: E402

RUNS: dict[str, Orchestrator] = {}
RUNS_LOCK = threading.Lock()
_MAX_LIVE_RUNS = 64

WEB_DIR = (LAB_ROOT / "web").resolve()
FEEDBACK_DIR = RUNS_DIR / "feedback"

_VALID_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$")
_VALID_MODES = frozenset({"default", "auto", "yolo"})
_VALID_LLMS = frozenset({"mock", "api"})
_MAX_BODY_BYTES = 1_048_576  # 1 MiB

_STATIC_MIME: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".ico": "image/x-icon",
}


class _BadRequestError(ValueError):
    """请求体非法、超大或 JSON 解析失败。"""


def is_valid_run_id(run_id: str) -> bool:
    return bool(run_id and _VALID_RUN_ID.fullmatch(run_id))


def merge_runs(live: list[dict[str, Any]],
               disk: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """按 run_id 合并内存运行与磁盘索引；同 id 时实时状态优先。"""
    merged: dict[str, dict[str, Any]] = {}
    for r in live:
        merged[r["run_id"]] = r
    for r in disk:
        merged.setdefault(r["run_id"], r)
    return merged


def _register_run(orch: Orchestrator) -> None:
    with RUNS_LOCK:
        RUNS[orch.run_id] = orch
        if len(RUNS) > _MAX_LIVE_RUNS:
            finished_ids = [
                rid for rid, o in RUNS.items()
                if rid != orch.run_id and o.status == "finished"
            ]
            for rid in finished_ids[: len(RUNS) - _MAX_LIVE_RUNS]:
                RUNS.pop(rid, None)


def _get_run(run_id: str) -> Orchestrator | None:
    with RUNS_LOCK:
        return RUNS.get(run_id)


def _snapshot_live_runs() -> list[dict[str, Any]]:
    with RUNS_LOCK:
        orchs = list(RUNS.values())
    return [
        {
            "run_id": o.run_id,
            "ts": o.started_ts,
            "scenario": o.scenario["id"],
            "scenario_title": o.scenario["short"],
            "mode": o.mode,
            "llm": o.llm_kind,
            "status": o.status,
            "events": o.bus.seq,
        }
        for o in orchs
    ]


# ---- MCP 探针（MCP Inspector 思想：不跑完整 agent 直接调试工具） --------

_MCP_PROBE: MCPClient | None = None
_MCP_LOCK = threading.Lock()


def _mcp_probe() -> MCPClient:
    global _MCP_PROBE
    with _MCP_LOCK:
        if _MCP_PROBE is not None and not _MCP_PROBE.is_alive():
            _MCP_PROBE.stop()
            _MCP_PROBE = None
        if _MCP_PROBE is None:
            probe = MCPClient(
                lambda *a, **k: None,
                [
                    sys.executable,
                    "-u",
                    str(LAB_ROOT / "mcp" / "library_server.py"),
                    scenarios.LIBRARY_ROOT,
                ],
                name="mcp-probe",
            )
            probe.start()
            _MCP_PROBE = probe
        return _MCP_PROBE


def _shutdown_resources() -> None:
    global _MCP_PROBE
    with _MCP_LOCK:
        probe, _MCP_PROBE = _MCP_PROBE, None
    if probe is not None:
        probe.stop()
    with RUNS_LOCK:
        active = list(RUNS.values())
    for orch in active:
        if orch.status != "finished":
            orch.stop()
        orch.close()


atexit.register(_shutdown_resources)


def resolve_static_file(url_path: str) -> tuple[Path, str] | None:
    """安全解析 web/ 下的静态文件，拒绝路径穿越、隐藏文件与未注册扩展名。"""
    clean = unquote(url_path)
    if clean in ("", "/"):
        clean = "/index.html"
    if "\x00" in clean or "\\" in clean:
        return None
    rel = clean.lstrip("/")
    rel_parts = Path(rel).parts
    if not rel_parts or any(p in ("", ".", "..") or p.startswith(".") for p in rel_parts):
        return None
    candidate = (WEB_DIR / rel).resolve()
    if not candidate.is_relative_to(WEB_DIR) or not candidate.is_file():
        return None
    ctype = _STATIC_MIME.get(candidate.suffix.lower())
    if not ctype:
        return None
    return candidate, ctype


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    # ---- 基础工具 ----------------------------------------------------

    def _send(self, code: int, body: bytes | str,
              ctype: str = "application/json; charset=utf-8") -> None:
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _json(self, obj: Any, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _body(self) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or raw_len == "":
            return {}
        try:
            n = int(raw_len)
        except ValueError as e:
            raise _BadRequestError("invalid Content-Length") from e
        if n < 0 or n > _MAX_BODY_BYTES:
            raise _BadRequestError("request body size out of range")
        if n == 0:
            return {}
        raw = self.rfile.read(n)
        parsed: Any = None
        for enc in ("utf-8", "gbk"):
            try:
                parsed = json.loads(raw.decode(enc))
                break
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
        if parsed is None or not isinstance(parsed, dict):
            raise _BadRequestError("invalid JSON object body")
        return parsed

    def log_message(self, fmt: str, *args: Any) -> None:
        del fmt, args

    # ---- 路由 --------------------------------------------------------

    def do_GET(self) -> None:
        url = urlparse(self.path)
        path = url.path
        parts = [p for p in path.split("/") if p]

        if not path.startswith("/api/"):
            resolved = resolve_static_file(path)
            if resolved is None:
                self._json({"error": "not found"}, 404)
                return
            file_path, ctype = resolved
            self._send(200, file_path.read_bytes(), ctype)
            return

        if parts == ["api", "config"]:
            self._api_config()
        elif parts == ["api", "runs"]:
            self._api_runs_list()
        elif parts == ["api", "workspace"]:
            run_id = (parse_qs(url.query).get("run_id") or [""])[0]
            self._api_workspace(run_id)
        elif parts == ["api", "workspace", "file"]:
            qs = parse_qs(url.query)
            name = (qs.get("name") or [""])[0]
            run_id = (qs.get("run_id") or [""])[0]
            self._api_workspace_file(name, run_id)
        elif parts == ["api", "mcp", "tools"]:
            self._api_mcp_tools()
        elif parts == ["api", "mechanisms"]:
            self._json({"mechanisms": mechanisms.MECHANISM_MAP})
        elif len(parts) == 3 and parts[:2] == ["api", "mechanism"]:
            self._api_mechanism_article(parts[2])
        elif len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "events":
            self._api_sse(parts[2])
        elif len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "state":
            self._api_state(parts[2])
        elif len(parts) == 3 and parts[:2] == ["api", "runs"]:
            self._run_detail(parts[2])
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        parts = [p for p in path.split("/") if p]
        try:
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "approve":
                self._api_approve(parts[2])
            elif len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "stop":
                self._api_stop(parts[2])
            elif len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "feedback":
                self._api_feedback(parts[2])
            elif parts == ["api", "mcp", "call"]:
                self._api_mcp_call()
            elif parts == ["api", "runs"]:
                self._api_create_run()
            else:
                self._json({"error": "not found"}, 404)
        except _BadRequestError as e:
            self._json({"error": str(e)}, 400)

    # ---- 各端点 ------------------------------------------------------

    def _api_config(self) -> None:
        self._json({
            "scenarios": [
                {
                    "id": s["id"],
                    "title": s["title"],
                    "needs_mcp": s["needs_mcp"],
                    "task": s["task"],
                }
                for s in scenarios.SCENARIOS.values()
            ],
            "modes": ["default", "auto", "yolo"],
            "library_root": scenarios.LIBRARY_ROOT,
        })

    def _api_create_run(self) -> None:
        b = self._body()
        sc = scenarios.SCENARIOS.get(str(b.get("scenario", "A")))
        if not sc:
            self._json({"error": "unknown scenario"}, 400)
            return
        mode = str(b.get("mode", "auto"))
        if mode not in _VALID_MODES:
            self._json({"error": f"invalid mode: {mode}"}, 400)
            return
        llm_kind = str(b.get("llm", "mock"))
        if llm_kind not in _VALID_LLMS:
            self._json({"error": f"invalid llm: {llm_kind}"}, 400)
            return
        raw_pacing = b.get("pacing") or 0
        try:
            pacing = float(raw_pacing)
        except (TypeError, ValueError):
            self._json({"error": "invalid pacing"}, 400)
            return
        if not math.isfinite(pacing) or pacing < 0 or pacing > 10:
            self._json({"error": "pacing must be between 0 and 10"}, 400)
            return
        api_cfg = b.get("api")
        if api_cfg is not None and not isinstance(api_cfg, dict):
            self._json({"error": "api must be an object"}, 400)
            return

        orch = Orchestrator(
            sc,
            mode=mode,
            llm_kind=llm_kind,
            api_cfg=api_cfg or {},
            compact_demo=bool(b.get("compact_demo")),
            pacing=pacing,
            library_root=scenarios.LIBRARY_ROOT,
            seed_files=scenarios.SEED_FILES,
        )
        _register_run(orch)
        orch.start()
        self._json({"run_id": orch.run_id})

    def _api_runs_list(self) -> None:
        disk_runs = Orchestrator.read_index()
        live_runs = _snapshot_live_runs()
        all_runs = list(merge_runs(live_runs, disk_runs).values())
        for r in all_runs:
            rid = str(r.get("run_id", ""))
            if not is_valid_run_id(rid):
                continue
            fb = FEEDBACK_DIR / f"{rid}.json"
            if fb.is_file():
                try:
                    r["feedback"] = json.loads(fb.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    pass
        self._json({"runs": all_runs})

    def _api_feedback(self, run_id: str) -> None:
        if not is_valid_run_id(run_id):
            self._json({"error": "bad run_id"}, 400)
            return
        b = self._body()
        data = {
            "run_id": run_id,
            "stars": 1 if b.get("stars") == 1 else -1,
            "note": str(b.get("note", ""))[:300],
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        FEEDBACK_DIR.mkdir(parents=True, exist_ok=True)
        (FEEDBACK_DIR / f"{run_id}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        self._json({"ok": True, "feedback": data})

    # ---- MCP 工具台 --------------------------------------------------

    def _api_mcp_tools(self) -> None:
        try:
            probe = _mcp_probe()
            self._json({
                "tools": [
                    {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "schema": t.get("inputSchema", {}),
                    }
                    for t in probe.tools
                ],
            })
        except Exception as e:
            self._json({"error": f"MCP 探针启动失败: {e}"}, 500)

    def _api_mcp_call(self) -> None:
        b = self._body()
        tool = b.get("tool")
        args = b.get("args") if b.get("args") is not None else {}
        if not isinstance(tool, str) or not tool.strip():
            self._json({"ok": False, "error": "missing tool name"}, 400)
            return
        if not isinstance(args, dict):
            self._json({"ok": False, "error": "args must be an object"}, 400)
            return
        try:
            probe = _mcp_probe()
            result = probe.call(tool, args, timeout=20)
            self._json({"ok": True, "result": result})
        except Exception as e:
            self._json({"ok": False, "error": str(e)}, 502)

    # ---- Run 详情与状态 ----------------------------------------------

    def _run_detail(self, run_id: str) -> None:
        if not is_valid_run_id(run_id):
            self._json({"error": "bad run_id"}, 400)
            return
        fp = (RUNS_DIR / f"{run_id}.jsonl").resolve()
        if not fp.is_relative_to(RUNS_DIR.resolve()) or not fp.is_file():
            self._json({"error": "run not found"}, 404)
            return
        events: list[dict[str, Any]] = []
        for line in fp.read_text(encoding="utf-8", errors="replace").splitlines():
            text = line.strip()
            if not text:
                continue
            try:
                events.append(json.loads(text))
            except json.JSONDecodeError:
                continue
        self._json({"run_id": run_id, "events": events})

    def _api_state(self, run_id: str) -> None:
        if not is_valid_run_id(run_id):
            self._json({"error": "bad run_id"}, 400)
            return
        orch = _get_run(run_id)
        if not orch:
            self._json({"error": "run not found"}, 404)
            return
        self._json({
            "status": orch.status,
            "pending_approvals": orch.approvals_pending(),
        })

    # ---- 机制地图 ----------------------------------------------------

    def _api_mechanism_article(self, etype: str) -> None:
        entry = mechanisms.MECHANISM_MAP.get(etype)
        if not entry:
            self._json({"error": "unknown mechanism"}, 404)
            return
        data = mechanisms.excerpt(scenarios.LIBRARY_ROOT, entry)
        data["name"] = entry["name"]
        data["idea"] = entry["idea"]
        data["code"] = entry["code"]
        data["exercise"] = entry.get("exercise", "")
        self._json(data)

    # ---- workspace 产物 ----------------------------------------------

    def _ws_dir(self, run_id: str) -> Path | None:
        if not run_id or not is_valid_run_id(run_id):
            return None
        orch = _get_run(run_id)
        if orch is not None:
            return Path(orch.workspace).resolve()
        cand = (RUNS_DIR / run_id / "workspace").resolve()
        if cand.is_relative_to(RUNS_DIR.resolve()) and cand.is_dir():
            return cand
        return None

    def _api_workspace(self, run_id: str) -> None:
        ws = self._ws_dir(run_id)
        files: list[dict[str, Any]] = []
        if ws and ws.is_dir():
            for f in sorted(ws.glob("*")):
                if f.is_file():
                    try:
                        st = f.stat()
                    except OSError:
                        continue
                    files.append({"name": f.name, "size": st.st_size, "mtime": st.st_mtime})
        self._json({"files": files})

    def _api_workspace_file(self, name: str, run_id: str) -> None:
        if (not name or "/" in name or "\\" in name or ".." in name
                or ":" in name or name.startswith(".")):
            self._json({"error": "bad name"}, 400)
            return
        ws = self._ws_dir(run_id)
        if ws is None:
            self._json({"error": "not found"}, 404)
            return
        f = (ws / name).resolve()
        if not f.is_relative_to(ws) or not f.is_file():
            self._json({"error": "not found"}, 404)
            return
        self._json({
            "name": name,
            "content": f.read_text(encoding="utf-8", errors="replace"),
        })

    # ---- 审批与停止 --------------------------------------------------

    def _api_approve(self, run_id: str) -> None:
        if not is_valid_run_id(run_id):
            self._json({"error": "bad run_id"}, 400)
            return
        orch = _get_run(run_id)
        if not orch:
            self._json({"error": "run not found"}, 404)
            return
        b = self._body()
        ok = orch.approvals.resolve(
            str(b.get("approval_id", "")),
            str(b.get("decision", "deny")),
            str(b.get("note", "")),
        )
        self._json({"ok": ok})

    def _api_stop(self, run_id: str) -> None:
        if not is_valid_run_id(run_id):
            self._json({"error": "bad run_id"}, 400)
            return
        orch = _get_run(run_id)
        if not orch:
            self._json({"error": "run not found"}, 404)
            return
        orch.stop()
        self._json({"ok": True})

    # ---- SSE 实时直播 ------------------------------------------------

    def _api_sse(self, run_id: str) -> None:
        if not is_valid_run_id(run_id):
            self._json({"error": "bad run_id"}, 400)
            return
        orch = _get_run(run_id)
        if not orch:
            self._json({"error": "run not found"}, 404)
            return
        # HTTP/1.1 无 Content-Length 流式响应必须关闭连接
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()

        q = orch.bus.subscribe()
        try:
            idle_ticks = 0
            while True:
                try:
                    ev = q.get(timeout=0.5)
                    payload = json.dumps(ev, ensure_ascii=False, default=str)
                    self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    idle_ticks = 0
                except queue.Empty:
                    idle_ticks += 1
                    if orch.status == "finished" and q.empty():
                        self.wfile.write(b"event: done\ndata: {}\n\n")
                        self.wfile.flush()
                        break
                    if idle_ticks % 6 == 0:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            orch.bus.unsubscribe(q)


def main() -> None:
    args = [a for a in sys.argv[1:] if a != "--no-open"]
    no_open = (
        "--no-open" in sys.argv[1:]
        or os.environ.get("AGENT_LAB_NO_BROWSER", "").lower() in ("1", "true", "yes")
    )
    port = int(args[0]) if args else 8765
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    url = f"http://127.0.0.1:{port}"
    print(f"agent-harness-lab 已就绪 → {url}")
    if no_open:
        print("已禁用自动打开浏览器。Ctrl+C 退出。")
    else:
        print("浏览器将自动打开（关掉重开本页即可）。Ctrl+C 退出。")

    browser_timer: threading.Timer | None = None
    if not no_open:
        browser_timer = threading.Timer(0.8, webbrowser.open, [url])
        browser_timer.daemon = True
        browser_timer.start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n再见。")
    finally:
        if browser_timer is not None:
            browser_timer.cancel()
        srv.server_close()
        _shutdown_resources()


if __name__ == "__main__":
    main()
