#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
engine_cli.py —— 命令行入口：无浏览器也能跑同一台引擎

与 Web 版共用 engine/ 全部内核，只是把事件流渲染到终端：
    python engine_cli.py                          # 场景A · auto 模式
    python engine_cli.py --scenario B             # 场景B：MCP + 双子代理并行
    python engine_cli.py --mode default           # 权限门走命令行审批（y/n 问答）
    python engine_cli.py --compact-demo           # 调低预算，看上下文微压缩
    python engine_cli.py --api --base-url https://api.deepseek.com/v1 \
        --key sk-xxx --model deepseek-chat        # 接真实模型（引擎零改动）
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any

LAB_ROOT = Path(__file__).resolve().parent
if str(LAB_ROOT) not in sys.path:
    sys.path.insert(0, str(LAB_ROOT))

import scenarios                                      # noqa: E402
from engine.orchestrator import Orchestrator          # noqa: E402

COLORS: dict[str, str] = {
    "info": "\033[94m",
    "tool": "\033[95m",
    "perm": "\033[93m",
    "danger": "\033[91m",
    "success": "\033[92m",
    "compact": "\033[96m",
    "spawn": "\033[36m",
    "hook": "\033[35m",
}
RESET = "\033[0m"
ICONS: dict[str, str] = {
    "run_start": "🎬",
    "agent_register": "🚀",
    "turn_start": "↻",
    "llm_request": "⏳",
    "llm_response": "🧠",
    "permission_check": "🛡️ ",
    "approval_request": "⏸️ ",
    "approval_decision": "⚖️ ",
    "tool_call": "🔧",
    "tool_result": "📥",
    "hook_eval": "🪝 ",
    "context_stats": "📊",
    "context_compact": "🗜️ ",
    "subagent_done": "📫",
    "mcp_connect": "🔌",
    "run_end": "🏁",
    "error": "❌",
}

_PRINT_LOCK = threading.Lock()


def render(ev: dict[str, Any]) -> None:
    c = COLORS.get(str(ev.get("level", "")), "")
    agent = ev.get("agent", "main")
    icon = ICONS.get(str(ev.get("type", "")), "·")
    d = ev.get("detail") or {}
    with _PRINT_LOCK:
        print(f"{c}{icon} [{agent}] {ev.get('title', '')}{RESET}")
        if ev["type"] == "tool_result" and d.get("result"):
            first = str(d["result"]).splitlines()[0][:90]
            print(f"{c}     └ {first}{RESET}")
        if ev["type"] == "context_compact":
            for drop in (d.get("dropped") or [])[:4]:
                print(
                    f"{c}     └ 压缩 [{drop.get('tool')}] "
                    f"~{drop.get('tokens')} tok: {str(drop.get('preview', ''))[:40]}…{RESET}"
                )
        if ev["type"] == "mcp_connect":
            print(f"{c}     └ 工具: {', '.join(d.get('tools', []))}{RESET}")


def cli_approval(orch: Orchestrator, done_evt: threading.Event) -> None:
    """default 模式：命令行里人工审批（Web 版是底部审批台）。"""
    while not done_evt.is_set():
        pend = orch.approvals_pending()
        if not pend:
            done_evt.wait(0.15)
            continue
        for p in pend:
            with _PRINT_LOCK:
                print(
                    f"\n\033[93m⏸️  [{p['agent']}] 请求执行 {p['tool']}"
                    f" {json.dumps(p['args'], ensure_ascii=False)}\n"
                    f"   理由: {p['reason']}\033[0m"
                )
            try:
                ans = input("   批准? [y/N] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                orch.approvals.resolve(p["approval_id"], "deny", "终端输入中断")
                return
            orch.approvals.resolve(
                p["approval_id"],
                "allow" if ans == "y" else "deny",
            )
        time.sleep(0.05)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Agent 引擎可视化实验室 · CLI")
    ap.add_argument("--scenario", default="A", choices=list(scenarios.SCENARIOS))
    ap.add_argument("--mode", default="auto", choices=["default", "auto", "yolo"])
    ap.add_argument("--compact-demo", action="store_true",
                    help="调低压缩预算，观察微压缩触发")
    ap.add_argument("--api", action="store_true", help="接真实 OpenAI 兼容 API")
    ap.add_argument("--base-url", default="https://api.deepseek.com/v1")
    ap.add_argument("--key", default=os.environ.get("OPENAI_API_KEY", ""))
    ap.add_argument("--model", default="deepseek-chat")
    ap.add_argument(
        "--library-root",
        default=scenarios.resolve_library_root(),
        help="资料库根目录（MCP Server 检索/读取范围，默认内置 sample_library/）",
    )
    ap.add_argument("--quiet", action="store_true", help="只看关键事件")
    args = ap.parse_args()

    sc = scenarios.SCENARIOS[args.scenario]
    orch = Orchestrator(
        sc,
        mode=args.mode,
        llm_kind="api" if args.api else "mock",
        api_cfg={"base_url": args.base_url, "key": args.key, "model": args.model},
        compact_demo=args.compact_demo,
        library_root=args.library_root,
        seed_files=scenarios.SEED_FILES,
    )
    quiet_types = {"turn_start", "context_stats"}
    ev_queue = orch.bus.subscribe()
    done_evt = threading.Event()

    def pump() -> None:
        while not (done_evt.is_set() and ev_queue.empty()):
            try:
                ev = ev_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if not (args.quiet and ev["type"] in quiet_types):
                render(ev)

    pump_thread = threading.Thread(target=pump, daemon=True, name="cli-pump")
    pump_thread.start()

    if args.mode == "default":
        threading.Thread(
            target=cli_approval,
            args=(orch, done_evt),
            daemon=True,
            name="cli-approval",
        ).start()

    try:
        orch.start()
        orch.join()
    except KeyboardInterrupt:
        print("\n收到中断信号，正在停止运行…")
        orch.stop()
        orch.join(timeout=10)
    finally:
        done_evt.set()
        pump_thread.join(timeout=3)
        orch.bus.unsubscribe(ev_queue)
        orch.close()

    print(f"\n\033[36m录像已存档: runs/{orch.run_id}.jsonl（Web 版可回放）\033[0m")
    ends = [e for e in orch.bus.history_snapshot() if e["type"] == "run_end"]
    reason = ends[-1]["detail"].get("reason") if ends else "error"
    return 0 if reason == "finished" else 1


if __name__ == "__main__":
    sys.exit(main())
