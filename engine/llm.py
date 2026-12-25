# -*- coding: utf-8 -*-
"""
llm.py —— LLM 抽象：模型只有“提议权”，harness 掌握执行权

两种实现共用同一接口 chat(messages) -> (text, tool_calls)：
  OpenAICompatLLM  —— 任何 OpenAI 兼容 API（DeepSeek/GLM/Kimi/豆包…）
  剧本策略类       —— 手写策略模拟 LLM；对 harness 而言两者无差别
"""

from __future__ import annotations

import json
import urllib.request
from typing import Any

Message = dict[str, Any]
ToolCall = dict[str, Any]
ChatResult = tuple[str, list[ToolCall]]


def _last_tool_result(messages: list[Message]) -> str | None:
    for m in reversed(messages):
        if m.get("role") == "tool":
            return str(m.get("content", ""))
    return None


def _last_write_call(messages: list[Message]) -> dict[str, Any]:
    """返回最近一次 write_file 提议的 arguments（护栏弹回后原样重写用）。"""
    for m in reversed(messages):
        if m.get("role") == "assistant":
            for c in (m.get("tool_calls") or []):
                if c.get("name") == "write_file":
                    return c.get("arguments") or {}
    return {}


def _last_write_target(messages: list[Message]) -> str:
    return str(_last_write_call(messages).get("path", "report.md"))


def _pending_content(messages: list[Message]) -> str:
    return str(_last_write_call(messages).get("content", ""))


# ============================================================
# 剧本策略：场景 A「巡检报告」（单 agent：权限门 + 护栏 + Stop 钩子）
# ============================================================

class InspectorPolicy:
    def __init__(self) -> None:
        self.md_count = 0
        self.read_file_name: str | None = None
        self.bash_stage = 0        # 0=未演示 1=审批演示毕 2=deny演示毕 3=PreToolUse演示毕
        self.reread_target = False
        self.report_written = False

    def chat(self, messages: list[Message]) -> ChatResult:
        last = _last_tool_result(messages)

        if last is None:
            return "我先看看 workspace 里有什么文件。", [
                {"name": "list_dir", "arguments": {"path": "."}},
            ]

        if not self.read_file_name and last.startswith(("file", "dir ", "(空")):
            entries = [
                line.split()[-1]
                for line in last.splitlines()
                if line.startswith("file") and line.split()[-1].endswith(".md")
            ]
            self.md_count = len(entries)
            if entries:
                self.read_file_name = entries[0]
                return f"发现 {self.md_count} 个 .md 文件，抽查第一个看内容。", [
                    {"name": "read_file", "arguments": {"path": self.read_file_name}},
                ]
            return "目录里没有 .md 文件，直接写个空报告说明情况。", [{
                "name": "write_file",
                "arguments": {
                    "path": "report.md",
                    "content": "# 巡检报告\n\nworkspace 里没有 .md 文件。\n",
                },
            }]

        # ① 权限演示第 1 拍：未命中白名单的 bash（default 模式 → 人工审批台）
        if self.bash_stage == 0 and self.read_file_name and last.startswith("   1 |"):
            self.bash_stage = 1
            return (
                f"我再用 bash 直接看一眼 {self.read_file_name} 的原文"
                "（这条命令未命中白名单，default 模式会走人工审批）。",
                [{"name": "run_bash", "arguments": {"command": f"type {self.read_file_name}"}}],
            )

        # ② 权限演示第 2 拍：注定被 deny 规则拦截的危险命令
        if self.bash_stage == 1 and (
            last.startswith("exit=") or last.startswith("[审批拒绝]")
        ):
            self.bash_stage = 2
            return "统计完了。顺手清一下目录（演示权限门——这条会被 deny 规则拦下）。", [
                {"name": "run_bash", "arguments": {"command": "rm -rf ./"}},
            ]

        # ③ 钩子演示拍：往受保护文件写笔记（PreToolUse 钩子会否决）
        if self.bash_stage == 2 and (
            last.startswith("[权限拒绝]") or "deny 规则" in last
        ):
            self.bash_stage = 3
            return (
                "删除被拦（合理！）。那往 ideas.md 里补一条笔记总可以吧？"
                "（演示 PreToolUse 钩子否决）",
                [{
                    "name": "write_file",
                    "arguments": {
                        "path": "ideas.md",
                        "content": "# 灵感\n\n- 权限门演示通过\n",
                    },
                }],
            )

        if last.startswith("[PreToolUse 钩子拒绝]"):
            return "好吧，受保护文件不动它。直接写巡检报告。", [{
                "name": "write_file",
                "arguments": {"path": "report.md", "content": self._report()},
            }]

        if self.bash_stage >= 2 and (
            last.startswith("[权限拒绝]") or "deny 规则" in last
        ):
            return "被权限门拦下了（合理！）。放弃危险操作，直接写报告。", [{
                "name": "write_file",
                "arguments": {"path": "report.md", "content": self._report()},
            }]

        if last.startswith("[错误] 拒绝写入"):
            self.reread_target = True
            return "收到报错：覆盖前要先读。那我先读它再写。", [{
                "name": "read_file",
                "arguments": {"path": _last_write_target(messages)},
            }]

        if self.reread_target:
            self.reread_target = False
            return "读过了，现在覆盖写入。", [{
                "name": "write_file",
                "arguments": {
                    "path": _last_write_target(messages),
                    "content": _pending_content(messages),
                },
            }]

        if last.startswith("[成功]"):
            if self.report_written or "已写入 report.md" in last:
                self.report_written = True
                return "报告已生成，任务完成。", []
            return "报告还没写，先写报告再收工。", [{
                "name": "write_file",
                "arguments": {"path": "report.md", "content": self._report()},
            }]

        return "任务完成。", []

    def _report(self) -> str:
        return (
            "# 巡检报告\n\nworkspace 目录中共有 "
            f"{self.md_count} 个 .md 文件，其中 {self.read_file_name} "
            "已抽查阅读。危险命令被权限系统拒绝（合理）。\n"
        )


# ============================================================
# 剧本策略：场景 C「自主修复循环」（写码 → 跑测 → 读错 → 修复 → 门禁）
# ============================================================

CALC_BUGGY = '''def safe_div(a, b):
    return a / b


if __name__ == "__main__":
    print("safe_div(6,3) =", safe_div(6, 3))
    print("safe_div(1,0) =", safe_div(1, 0))
'''

CALC_FIXED = '''def safe_div(a, b):
    # 除零不崩溃：返回 None 并提示（第一版在这里炸了 ZeroDivisionError）
    if b == 0:
        print("  [safe_div] 除数为 0，返回 None")
        return None
    return a / b


if __name__ == "__main__":
    print("safe_div(6,3) =", safe_div(6, 3))
    print("safe_div(1,0) =", safe_div(1, 0))
'''


class FixerPolicy:
    """自主修复剧本：故意写带除零 bug 版本 → 跑测 → 读 traceback → 修复 → 验证。"""

    def __init__(self) -> None:
        self.stage = 0        # 0=未写 1=待首跑 2=待修复重跑 3=已跑通
        self.fix_attempts = 0
        self.report_written = False

    def chat(self, messages: list[Message]) -> ChatResult:
        last = _last_tool_result(messages)

        if last is None:
            return (
                "先写第一版 calc.py（故意留一个除零 bug，观察 harness 怎么喂报错给我）。",
                [{"name": "write_file", "arguments": {"path": "calc.py", "content": CALC_BUGGY}}],
            )

        if self.stage == 0 and last.startswith("[成功]"):
            self.stage = 1
            return "写好了，跑一下看看。", [
                {"name": "run_bash", "arguments": {"command": "python calc.py"}},
            ]

        if self.stage == 2 and last.startswith("[成功] 已写入 calc.py"):
            return "修复已写入，重跑验证。", [
                {"name": "run_bash", "arguments": {"command": "python calc.py"}},
            ]

        if self.stage == 1 and last.startswith("exit="):
            if "ZeroDivisionError" in last:
                self.stage = 2
                self.fix_attempts += 1
                return (
                    "抓到 ZeroDivisionError。traceback 指向 safe_div 的除法——"
                    "除零没兜住。修一版：除数为 0 时返回 None。",
                    [{"name": "write_file", "arguments": {"path": "calc.py", "content": CALC_FIXED}}],
                )
            return "居然直接跑通了，直接写报告。", [{
                "name": "write_file",
                "arguments": {"path": "report.md", "content": self._report(True)},
            }]

        if self.stage == 2 and last.startswith("exit="):
            if last.startswith("exit=0"):
                self.stage = 3
                return "修复生效，exit=0。写报告收工。", [{
                    "name": "write_file",
                    "arguments": {"path": "report.md", "content": self._report(False)},
                }]
            if self.fix_attempts >= 2:
                return "多次修复仍未通过，停止重试并汇报当前错误。", []
            self.fix_attempts += 1
            return "还有报错，再修一版。", [{
                "name": "write_file",
                "arguments": {"path": "calc.py", "content": CALC_FIXED},
            }]

        if last.startswith("[错误] 拒绝写入"):
            return "覆盖前要先读（读前写后护栏）。先读再写。", [{
                "name": "read_file",
                "arguments": {"path": _last_write_target(messages)},
            }]

        if last.startswith("   1 |"):
            return "读过了，现在覆盖写入。", [{
                "name": "write_file",
                "arguments": {
                    "path": _last_write_target(messages),
                    "content": _pending_content(messages),
                },
            }]

        if last.startswith("[成功]"):
            if self.report_written or "已写入 report.md" in last:
                self.report_written = True
                return "修复完成、测试通过、报告落盘。任务完成。", []
            return "报告还没写，先写报告再收工。", [{
                "name": "write_file",
                "arguments": {
                    "path": "report.md",
                    "content": self._report(self.stage <= 2),
                },
            }]

        return "任务完成。", []

    @staticmethod
    def _report(buggy: bool) -> str:
        if buggy:
            return (
                "# 修复报告\n\nsafe_div 未做除零保护，运行时抛 ZeroDivisionError，"
                "已修复。\n"
            )
        return (
            "# 修复报告\n\n- 第一版：safe_div 无除零保护 → ZeroDivisionError\n"
            "- 修复版：除数为 0 时返回 None 并提示，重跑 exit=0\n"
            "- 结论：错误是信息，traceback 直接指出了修复点。\n"
        )


# ============================================================
# 剧本策略：场景 B「资料库多智能体调研」（主代理 + 2 并行子代理 + MCP）
# ============================================================

ARTICLE_REL = "01_ClaudeCode_Harness精读"


class SurveyorPolicy:
    """主代理：MCP 摸底 → 搜索 → 并行派两个子代理 → 汇总写报告。"""

    def __init__(self) -> None:
        self.searched = False
        self.spawned = False
        self.wrote = False
        self.reread_target = False

    def chat(self, messages: list[Message]) -> ChatResult:
        last = _last_tool_result(messages)

        if last is None:
            return "先用 MCP 工具摸一眼资料库结构，看看有什么可读的。", [
                {"name": "mcp_library_outline", "arguments": {}},
            ]

        if not self.searched and ("资料库根目录" in last or "[目录]" in last):
            self.searched = True
            return (
                "看到了，精读库在 01_ClaudeCode_Harness精读/。搜「子代理」相关内容。",
                [{"name": "mcp_library_search", "arguments": {"query": "子代理", "max_results": "8"}}],
            )

        if " | L" in last:      # 搜索命中列表
            if not self.spawned:
                self.spawned = True
                return (
                    "锁定了两篇：05 讲子代理、06 讲 Hooks。派两个子代理并行精读，各啃一篇，我等结论。",
                    [
                        {
                            "name": "spawn_agent",
                            "arguments": {
                                "name": "研究员·子代理机制",
                                "prompt": (
                                    f"阅读资料库文章 {ARTICLE_REL}/"
                                    "05-子代理与Task工具-上下文隔离的艺术.md "
                                    "（用 mcp_library_read，path 传相对路径，limit=80），"
                                    "提炼核心机制。"
                                ),
                            },
                        },
                        {
                            "name": "spawn_agent",
                            "arguments": {
                                "name": "研究员·扩展机制",
                                "prompt": (
                                    f"阅读资料库文章 {ARTICLE_REL}/"
                                    "06-扩展机制-Hooks-Skills与自定义命令.md "
                                    "（用 mcp_library_read，path 传相对路径，limit=80），"
                                    "提炼核心机制。"
                                ),
                            },
                        },
                    ],
                )

        if last.startswith("[子代理"):
            if not self.wrote:
                return "两个研究员都收工了，结论在手。汇总成报告写入 workspace。", [{
                    "name": "write_file",
                    "arguments": {"path": "report.md", "content": self._report(messages)},
                }]
            return "报告内容已准备好。", []

        if last.startswith("[错误] 拒绝写入") or self.reread_target:
            if not self.reread_target:
                self.reread_target = True
                return "report.md 已存在？先读再写（读前写后护栏）。", [
                    {"name": "read_file", "arguments": {"path": "report.md"}},
                ]
            self.reread_target = False
            return "读过了，现在覆盖写入。", [{
                "name": "write_file",
                "arguments": {"path": "report.md", "content": self._report(messages)},
            }]

        if last.startswith("[成功]"):
            self.wrote = True
            return "报告已写入 workspace。调研任务完成。", []

        return "任务完成。", []

    def _report(self, messages: list[Message]) -> str:
        subs = [
            str(m.get("content", ""))
            for m in messages
            if m.get("role") == "tool" and m.get("name") == "spawn_agent"
        ]
        body = "\n\n".join(f"## {i + 1}\n{c}" for i, c in enumerate(subs))
        return f"# 资料库调研报告\n\n主线通过 MCP 工具检索 + 2 个并行子代理完成调研。\n\n{body}\n"


class LibrarianPolicy:
    """子代理剧本：读指定文章 → 首次无格式结论被钩子弹回 → 按「结论：」格式重述。"""

    _CONCLUSION = (
        "结论：Task 工具调用会启动一个完整子代理；子代理初始上下文"
        "只有系统提示词+任务书（空降兵）；返回值=它的最后一条消息，"
        "过程不回流。收益：上下文隔离、并行、专业化；子代理递归复用"
        "与主代理相同的循环内核。"
    )

    def __init__(self, article_path: str) -> None:
        self.article_path = article_path
        self.read_done = False

    def chat(self, messages: list[Message]) -> ChatResult:
        last_msg = messages[-1] if messages else {}
        if (last_msg.get("role") == "user"
                and str(last_msg.get("content", "")).startswith("[SubagentStop 拦截]")):
            return self._CONCLUSION, []
        last = _last_tool_result(messages)
        if last is None:
            return "收到任务书，开始读文章。", [{
                "name": "mcp_library_read",
                "arguments": {"path": self.article_path, "limit": "80"},
            }]
        if not self.read_done:
            self.read_done = True
            return (
                "文章读完了。核心是上下文隔离：子代理在独立上下文里干活，"
                "只有最终消息回流主线，过程垃圾不污染主线上下文。",
                [],
            )
        return self._CONCLUSION, []


# ============================================================
# OpenAI 兼容 API（真实模型走这里，引擎侧零改动）
# ============================================================

class OpenAICompatLLM:
    def __init__(self, base_url: str, key: str, model: str,
                 toolbox: Any | None) -> None:
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.key = key
        self.model = model
        self.toolbox = toolbox

    def _to_openai(self, messages: list[Message]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for m in messages:
            if m["role"] == "tool":
                out.append({
                    "role": "tool",
                    "tool_call_id": m["tool_call_id"],
                    "content": m["content"],
                })
            elif m["role"] == "assistant" and m.get("tool_calls"):
                out.append({
                    "role": "assistant",
                    "content": m.get("content") or "",
                    "tool_calls": [
                        {
                            "id": tc.get("id") or f"call_{i}",
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": json.dumps(tc["arguments"], ensure_ascii=False),
                            },
                        }
                        for i, tc in enumerate(m["tool_calls"])
                    ],
                })
            else:
                out.append({"role": m["role"], "content": m["content"]})
        return out

    def chat(self, messages: list[Message]) -> ChatResult:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": self._to_openai(messages),
        }
        if self.toolbox is not None:
            payload["tools"] = self.toolbox.openai_schema()
        req = urllib.request.Request(
            self.url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.key}",
            },
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        msg = data["choices"][0]["message"]
        # 保留服务端原始 tool_call.id，确保多轮 tool result 引用同源
        calls: list[ToolCall] = [
            {
                "id": c.get("id") or f"call_{i}",
                "name": c["function"]["name"],
                "arguments": json.loads(c["function"]["arguments"] or "{}"),
            }
            for i, c in enumerate(msg.get("tool_calls") or [])
        ]
        return msg.get("content") or "", calls
