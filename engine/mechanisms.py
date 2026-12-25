# -*- coding: utf-8 -*-
"""
mechanisms.py —— 机制地图：把“引擎里的机制”映射回“精读原文与动手实验”

可视化的每一张卡片不仅展示“发生了什么”，还回答“为什么 harness 要这么设计”：
    事件类型 → 一句话设计思想（idea）
            → 本项目实现位置（code）
            → 资料库原文出处（article + anchor）
            → 配套动手练习（exercise）
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

LIB = "01_ClaudeCode_Harness精读"

EXERCISES: dict[str, str] = {
    "tool_call": (
        "练习 1：给 harness 加一个 search_text 工具——lab 对位是 "
        "toolbox.register() 三件套；进阶给你的 MCP Server 加第四个工具。"
    ),
    "tool_result": (
        "lab 实验：跑两遍场景 A，对比 --compact-demo 下「结果裁剪」与"
        "「微压缩」的分工；想想为什么错误信息必须可行动。"
    ),
    "permission_check": (
        "练习 2：把权限门升级成规则配置——本项目的 PermissionGate + config "
        "就是参考答案；试试修改规则让某条命令被放行或拦截。"
    ),
    "approval_request": (
        "lab 实验：default 模式跑场景 A，在审批台拒绝第一次请求并写备注，"
        "观察拒绝理由如何被模型消化。"
    ),
    "approval_decision": (
        "lab 实验：同上——重点用「上下文时间旅行」验证你的备注原话如何进入模型上下文。"
    ),
    "hook_eval": (
        "lab 实验：仿写一个 protect_report_md 的 PreToolUse 钩子注册进 "
        "config/hooks.json 即生效；再给 run_bash 注册 PostToolUse 验证全工具触发。"
    ),
    "context_stats": (
        "练习 3：实现真·压缩（auto-compact 摘要替换历史）——ContextLedger 是"
        "微压缩版参考答案；用「上下文时间旅行」观察压缩前后的消息序列。"
    ),
    "context_compact": (
        "lab 实验：勾选「压缩演示」跑场景 A，观察 PreCompact 钩子钉住「权限拒绝」"
        "教训不被压缩——想想为什么这条不能压。"
    ),
    "agent_register": (
        "lab 实验：读 orchestrator.py 的 _spawn_agent，回答「子代理白名单里"
        "为什么没有 spawn_agent」；再试着放开嵌套派发看后果。"
    ),
    "subagent_done": (
        "05 篇思考题：子代理发现任务书前提错了怎么办？给 LibrarianPolicy 制造一次"
        "错误任务书，看钩子之外有无向上反馈通道。"
    ),
    "mcp_connect": (
        "练习 4（毕业设计）：把自定义工具改造成独立 MCP Server——"
        "mcp/library_server.py 就是手写 stdio JSON-RPC 的完整参考答案。"
    ),
    "turn_start": (
        "lab 实验：把 Agent.run 的 MAX_TURNS 改成 3 跑场景 B，观察主代理在哪个节拍"
        "被硬边界切断——防止死循环烧光费用。"
    ),
    "llm_request": (
        "lab 实验：切 API 模式接真实模型，观察 llm_request 到 llm_response 的真实"
        "耗时区间如何在动效星图旋转弧与瀑布图里呈现。"
    ),
    "llm_response": (
        "lab 实验：切 API 模式接真模型跑场景 A，对比 Mock 剧本与真策略在"
        "同一权限门前的行为差异——引擎应零改动。"
    ),
    "run_start": (
        "lab 实验：开两个窗口同时跑场景 A 和场景 C，验证 workspace 按 run 隔离"
        "且互不污染产物。"
    ),
    "run_end": (
        "lab 实验：场景 C 里把 CALC_FIXED 改回有 bug 的版本——观察 Stop 测试门禁"
        "如何拒绝收工、agent 被弹回第几轮。"
    ),
    "error": (
        "lab 实验：将资料库路径指向不存在目录后跑场景 B——对比「大声失败」"
        "（reason=mcp_unavailable）与静默空跑的差别。"
    ),
}

_BASE_MECHANISMS: dict[str, dict[str, str]] = {
    "run_start": {
        "name": "一次运行（Run）",
        "idea": "harness 把一次完整任务做成可录制的 Run：事件流既是直播源也是黑匣子，回放/审计/体检共享同一份数据。",
        "code": "engine/orchestrator.py · Orchestrator._run",
        "article": f"{LIB}/00-总览-一个Agent-Harness的解剖图.md",
        "anchor": "解剖图",
    },
    "agent_register": {
        "name": "Agent 实例化",
        "idea": "主代理与子代理递归复用同一个内核（自相似原则）：一个正确的抽象在各层级重复使用，维护成本最低。",
        "code": "engine/agent.py · Agent.run / orchestrator.py · _spawn_agent",
        "article": f"{LIB}/05-子代理与Task工具-上下文隔离的艺术.md",
        "anchor": "同一个循环",
    },
    "turn_start": {
        "name": "主循环的一轮",
        "idea": "整个系统的心脏就是这几行：组装上下文→调模型→执行→回填→再调。MAX_TURNS 是防烧钱的硬边界。",
        "code": "engine/agent.py · Agent.run",
        "article": f"{LIB}/01-Agent主循环-整个系统的心脏.md",
        "anchor": "主循环",
    },
    "llm_request": {
        "name": "请求模型",
        "idea": "模型调用是整个循环里最慢的一步（秒级）。把'等待'本身做成事件，API 模式的长等待才有可观测性。",
        "code": "engine/agent.py · Agent.run（llm.chat 之前）",
        "article": f"{LIB}/01-Agent主循环-整个系统的心脏.md",
        "anchor": "组装",
    },
    "llm_response": {
        "name": "模型提议",
        "idea": "【世界观1】模型从头到尾只生成文本（+tool_calls 提议），干活的是 harness——模型有提议权，执行权在 harness 手里。",
        "code": "engine/llm.py · chat() / engine/agent.py · llm.chat 调用点",
        "article": f"{LIB}/01-Agent主循环-整个系统的心脏.md",
        "anchor": "提议",
    },
    "tool_call": {
        "name": "工具调用",
        "idea": "工具 = 声明(schema) + 执行(fn) 三件套。description 即提示词工程——模型读的就是它。",
        "code": "engine/tools.py · ToolBox",
        "article": f"{LIB}/02-工具系统-决定模型能做什么.md",
        "anchor": "三件套",
    },
    "tool_result": {
        "name": "结果回填",
        "idea": "错误是信息，不是异常：报错原文回填对话，模型读了会换路而不是崩掉。结果过大先裁剪——上下文是预算。",
        "code": "engine/agent.py · _exec_single",
        "article": f"{LIB}/02-工具系统-决定模型能做什么.md",
        "anchor": "裁剪",
    },
    "permission_check": {
        "name": "权限门",
        "idea": "执行前的一个函数：先 deny 后 allow，匹配'工具名+参数'而不是'意图'。deny 理由回填给模型。",
        "code": "engine/permissions.py · PermissionGate",
        "article": f"{LIB}/03-权限系统-安全与效率的tradeoff.md",
        "anchor": "deny",
    },
    "approval_request": {
        "name": "人工审批（interrupt）",
        "idea": "“先确认后实现”的人工闸门：高风险或未白名单操作挂起等人工批准，真实产品在这里弹窗。",
        "code": "engine/permissions.py · ApprovalQueue",
        "article": f"{LIB}/03-权限系统-安全与效率的tradeoff.md",
        "anchor": "确认",
    },
    "approval_decision": {
        "name": "审批回填",
        "idea": "批准/拒绝 + 人工备注原文回填进对话——人的意志通过同一条消息通道进入模型上下文。",
        "code": "engine/permissions.py · ApprovalQueue.resolve",
        "article": f"{LIB}/03-权限系统-安全与效率的tradeoff.md",
        "anchor": "确认",
    },
    "hook_eval": {
        "name": "生命周期钩子",
        "idea": "核心稳定，边缘可编程。Hook 是确定性的代码拦截——不信任模型、永不失手；Stop 钩子把质量门禁从'提醒'升级成'物理拦截'。",
        "code": "engine/hooks.py · HookRunner",
        "article": f"{LIB}/06-扩展机制-Hooks-Skills与自定义命令.md",
        "anchor": "PreToolUse",
    },
    "context_stats": {
        "name": "上下文计量",
        "idea": "上下文是最稀缺资源。每轮计量 token 与消息数，是压缩决策和成本意识的数据底座。",
        "code": "engine/context.py · ContextLedger.stats",
        "article": f"{LIB}/04-上下文工程-压缩记忆与CLAUDEMD.md",
        "anchor": "预算",
    },
    "context_compact": {
        "name": "微压缩",
        "idea": "老工具结果是上下文里信息密度最低的部分：丢弃可再生信息（文件可重读），保留模型自己的决策。PreCompact 钩子可钉住'权限拒绝'这类教训。",
        "code": "engine/context.py · ContextLedger.maybe_compact",
        "article": f"{LIB}/04-上下文工程-压缩记忆与CLAUDEMD.md",
        "anchor": "压缩",
    },
    "subagent_done": {
        "name": "子代理收工",
        "idea": "Task 的返回值 = 子代理的最后一条消息，过程不回流——上下文隔离是多代理的全部意义。",
        "code": "engine/agent.py · Agent._try_finish",
        "article": f"{LIB}/05-子代理与Task工具-上下文隔离的艺术.md",
        "anchor": "返回值",
    },
    "mcp_connect": {
        "name": "MCP 挂载",
        "idea": "MCP 扩展的是'工具'本身，跨客户端通用。initialize → tools/list 握手后，跨进程工具对模型无差别。",
        "code": "engine/mcp_client.py · MCPClient",
        "article": f"{LIB}/06-扩展机制-Hooks-Skills与自定义命令.md",
        "anchor": "MCP",
    },
    "run_end": {
        "name": "运行收尾",
        "idea": "终止条件：模型不再要工具=认为完成——但 Stop 钩子可以说'不许停'。录像落盘，Run 可回放。",
        "code": "engine/agent.py · _try_finish / orchestrator.py · _run",
        "article": f"{LIB}/01-Agent主循环-整个系统的心脏.md",
        "anchor": "终止",
    },
    "error": {
        "name": "引擎异常",
        "idea": "harness 层的兜底：任何异常都转成事件而不是崩掉进程——引擎自己也要遵守'错误是信息'。",
        "code": "engine/orchestrator.py · _run 的 except 分支",
        "article": f"{LIB}/01-Agent主循环-整个系统的心脏.md",
        "anchor": "错误是信息",
    },
}

MECHANISM_MAP: dict[str, dict[str, str]] = {
    k: {**v, "exercise": EXERCISES[k]} if k in EXERCISES else dict(v)
    for k, v in _BASE_MECHANISMS.items()
}


def excerpt(library_root: str | Path, entry: dict[str, str],
            window: int = 7) -> dict[str, Any]:
    """在精读文章里检索 anchor，返回命中行±window 行（grep -C 风格）。
    找不到 anchor 时退回文章开头——保证按钮永远有东西可看。"""
    path = Path(library_root) / entry["article"]
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as e:
        return {"article": entry["article"], "lines": [],
                "note": f"文章读取失败: {e}"}
    anchor = entry["anchor"]
    hit = next((i for i, line in enumerate(lines) if anchor in line), None)
    if hit is None:
        return {
            "article": entry["article"],
            "anchor_line": None,
            "lines": [f"{i + 1:>4} | {line}" for i, line in enumerate(lines[:15])],
            "note": f"未找到锚点「{anchor}」，显示文章开头",
        }
    lo = max(0, hit - window)
    hi = min(len(lines), hit + window + 1)
    body = [f"{i + 1:>4} | {lines[i]}" for i in range(lo, hi)]
    return {
        "article": entry["article"],
        "anchor_line": hit + 1,
        "lines": body,
        "note": f"锚点「{anchor}」@ L{hit + 1}",
    }
