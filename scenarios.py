# -*- coding: utf-8 -*-
"""
scenarios.py —— 演示场景定义与资料库路径解析

每个场景 = 任务书 + 主代理剧本 + 子代理剧本工厂 + 是否需要 MCP。
资料库路径优先级：显式参数 > 环境变量 AGENT_LAB_LIBRARY_ROOT > 内置 sample_library/。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from engine.llm import (
    FixerPolicy,
    InspectorPolicy,
    LibrarianPolicy,
    SurveyorPolicy,
)

LAB_ROOT = Path(__file__).resolve().parent
SAMPLE_LIBRARY_DIR = LAB_ROOT / "sample_library"
ARTICLE_REL = "01_ClaudeCode_Harness精读"


def resolve_library_root(explicit: str | None = None) -> str:
    """解析资料库根目录：优先显式指定，其次环境变量，最终兜底内置 sample_library/。"""
    candidate = explicit or os.environ.get("AGENT_LAB_LIBRARY_ROOT")
    if candidate:
        return candidate
    return str(SAMPLE_LIBRARY_DIR)


# 默认资料库根目录：开箱即用指向仓库内置 sample_library/，无任何本机绝对路径硬编码
LIBRARY_ROOT: str = resolve_library_root()

SEED_FILES: dict[str, str] = {
    "notes.md": "# 会议纪要\n\n- Agent 的本质是循环\n- 上下文是最稀缺资源\n",
    "todo.md": "# TODO\n\n- [x] 读 01 章\n- [ ] 做练习题\n- [ ] 改 harness\n",
    "ideas.md": "# 灵感\n\n- 把 harness 做成可视化引擎\n- 事件流就是执行轨迹\n",
    # 故意放一份旧报告：让 write_file 的读前写后护栏每次必被触发演示
    "report.md": "# 巡检报告（旧版，待更新）\n\n这是上一次运行留下的报告。\n",
}


def _make_sub_policy(_name: str, prompt: str) -> LibrarianPolicy:
    """按任务书内容选择文章（Mock 剧本）；真实 LLM 模式不使用此工厂。"""
    if "05-" in prompt or "子代理" in prompt:
        article = f"{ARTICLE_REL}/05-子代理与Task工具-上下文隔离的艺术.md"
    elif "06-" in prompt or "扩展机制" in prompt or "Hooks" in prompt:
        article = f"{ARTICLE_REL}/06-扩展机制-Hooks-Skills与自定义命令.md"
    else:
        article = f"{ARTICLE_REL}/00-总览-一个Agent-Harness的解剖图.md"
    return LibrarianPolicy(article)


SCENARIOS: dict[str, dict[str, Any]] = {
    "A": {
        "id": "A",
        "title": "场景A · 巡检报告（单代理：权限门+护栏+钩子）",
        "short": "巡检报告",
        "needs_mcp": False,
        "task": (
            "巡检 workspace 目录：看看里面有什么、统计 .md 文件数量，"
            "并生成 report.md 汇报。"
        ),
        "main_name": "巡检员",
        "main_role": "文件巡检 Agent",
        "main_policy": InspectorPolicy,
        "sub_policy": None,
    },
    "B": {
        "id": "B",
        "title": "场景B · 资料库调研（MCP + 双子代理并行）",
        "short": "资料库调研",
        "needs_mcp": True,
        "task": (
            "调研资料库里「子代理」和「Hooks 扩展机制」的设计，"
            "派子代理并行精读，汇总成 report.md 写入 workspace。"
        ),
        "main_name": "调研员",
        "main_role": "资料库调研 Agent",
        "main_policy": SurveyorPolicy,
        "sub_policy": _make_sub_policy,
    },
    "C": {
        "id": "C",
        "title": "场景C · 自主修复循环（写码→跑测→读错→修复→测试门禁）",
        "short": "自主修复",
        "needs_mcp": False,
        "task": (
            "在 workspace 里写一个 calc.py：实现 safe_div(a,b)（除零返回 None "
            "而不是崩溃），__main__ 里演示 div(6,3) 和 div(1,0)；"
            "运行确认正常打印；最后生成 report.md 简述实现与修复过程。"
        ),
        "main_name": "程序员",
        "main_role": "自修复编码 Agent",
        "main_policy": FixerPolicy,
        "sub_policy": None,
        "hooks_override": {
            "Stop": {
                "enabled": True,
                "use": ["stop_gate_report_exists", "stop_gate_tests_pass"],
            },
        },
    },
}
