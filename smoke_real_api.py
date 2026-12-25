#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
smoke_real_api.py —— 真实模型最小闭环冒烟脚本

用途：持真实 API key 时，一键验证「真实 API 模式」的完整闭环——
多轮工具调用（wire id 配对）→ MCP 工具 → 并行子代理 → 写报告 → 停止钩子。
退出码 0 = 闭环打通；非 0 = 存在断点。

用法：
    python smoke_real_api.py --base-url https://api.deepseek.com/v1 \\
        --key sk-xxx --model deepseek-chat

    # 指定自定义资料库（默认使用仓库内置 sample_library/）：
    python smoke_real_api.py --library-root /path/to/notes ...
"""

from __future__ import annotations

import argparse
import os
import queue
import sys
import threading
from pathlib import Path

LAB = Path(__file__).resolve().parent
if str(LAB) not in sys.path:
    sys.path.insert(0, str(LAB))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import scenarios                                      # noqa: E402
from engine.orchestrator import Orchestrator          # noqa: E402

ICONS: dict[str, str] = {
    "tool_call": "🔧",
    "tool_result": "📥",
    "llm_response": "🧠",
    "permission_check": "🛡️",
    "spawn": "🚀",
    "error": "❌",
    "run_end": "🏁",
    "hook_eval": "🪝",
}


def main() -> int:
    ap = argparse.ArgumentParser(description="真实模型最小闭环冒烟")
    ap.add_argument("--base-url", default="https://api.deepseek.com/v1")
    ap.add_argument("--key", default=os.environ.get("OPENAI_API_KEY", ""))
    ap.add_argument("--model", default="deepseek-chat")
    ap.add_argument("--library-root", default=scenarios.resolve_library_root())
    ap.add_argument("--timeout", type=int, default=600)
    args = ap.parse_args()
    if not args.key:
        print("缺少 --key（或环境变量 OPENAI_API_KEY）")
        return 2

    orch = Orchestrator(
        scenarios.SCENARIOS["B"],
        mode="auto",
        llm_kind="api",
        api_cfg={"base_url": args.base_url, "key": args.key, "model": args.model},
        library_root=args.library_root,
        seed_files=scenarios.SEED_FILES,
    )
    ev_queue = orch.bus.subscribe()
    done_evt = threading.Event()

    def pump() -> None:
        while not (done_evt.is_set() and ev_queue.empty()):
            try:
                ev = ev_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            icon = ICONS.get(str(ev["type"]), "·")
            print(f"  {icon} [{ev['agent']}] {str(ev['title'])[:76]}")

    pump_thread = threading.Thread(target=pump, daemon=True, name="smoke-pump")
    pump_thread.start()

    timed_out = False
    try:
        orch.start()
        orch.join(args.timeout)
        if orch.thread is not None and orch.thread.is_alive():
            timed_out = True
            orch.stop()
            orch.join(timeout=10)
    finally:
        done_evt.set()
        pump_thread.join(timeout=3)
        orch.bus.unsubscribe(ev_queue)
        orch.close()

    evs = orch.bus.history_snapshot()
    report_path = Path(orch.workspace) / "report.md"
    report_text = report_path.read_text(encoding="utf-8", errors="replace") if report_path.exists() else ""

    checks = {
        "未超时且正常结束": (
            not timed_out
            and orch.status == "finished"
            and not any(e["type"] == "error" for e in evs)
        ),
        "双子代理完成": sum(1 for e in evs if e["type"] == "subagent_done") >= 2,
        "报告落盘且已更新": (
            report_path.exists()
            and bool(report_text.strip())
            and "旧版" not in report_text
        ),
        "工具 id 全链路一致": _wire_ids_ok(evs),
    }
    print()
    for name, ok in checks.items():
        print(f"  {'✅' if ok else '❌'} {name}")
    if all(checks.values()):
        print(f"\n✅ 真实模型最小闭环打通（{args.model} @ {args.base_url}）")
        return 0
    print("\n❌ 闭环存在断点——请检查上方事件流与校验项。")
    return 1


def _wire_ids_ok(evs: list[dict]) -> bool:
    """id 配对审计：每次模型提议（tool_call.wire）都有且仅有一次回填。"""
    proposed: dict[str, int] = {}
    answered: dict[str, int] = {}
    for e in evs:
        d = e.get("detail") or {}
        w = d.get("wire")
        if not w:
            continue
        if e["type"] == "tool_call":
            proposed[w] = proposed.get(w, 0) + 1
        if e["type"] == "tool_result":
            answered[w] = answered.get(w, 0) + 1
    return bool(proposed) and proposed == answered


if __name__ == "__main__":
    sys.exit(main())
