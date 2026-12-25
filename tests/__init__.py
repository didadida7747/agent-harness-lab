# -*- coding: utf-8 -*-
"""agent-harness-lab 回归测试（纯标准库 unittest）。

运行（在项目根目录）：
    python -m unittest discover -s tests -v

设计口径：不 mock 引擎内部——能端到端就端到端（场景A/C 直跑 Orchestrator），
MCP 协议直调 server 的 handle()（不经子进程，快且稳）。
"""
