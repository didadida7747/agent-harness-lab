export const VIEW_ORDER = ["graph", "spiral", "lanes", "waterfall"];

export const CANVAS_MONO_FONT = 'ui-monospace, "Cascadia Code", Consolas, "JetBrains Mono", monospace';

export const LEVELS = [
  ["info", "模型发言", "var(--blue)"],
  ["tool", "工具", "var(--violet)"],
  ["perm", "权限", "var(--amber)"],
  ["compact", "上下文", "var(--teal)"],
  ["spawn", "多智能体", "var(--cyan)"],
  ["hook", "钩子", "var(--pink)"],
  ["danger", "拦截/异常", "var(--red)"],
];

export const VISIBLE_TYPES = {
  info: new Set(["llm_request", "llm_response", "turn_start", "run_start", "run_end"]),
  tool: new Set(["tool_call", "tool_result"]),
  perm: new Set(["permission_check", "approval_request", "approval_decision"]),
  compact: new Set(["context_stats", "context_compact"]),
  spawn: new Set(["agent_register", "subagent_done", "mcp_connect"]),
  hook: new Set(["hook_eval"]),
  danger: new Set(["error"]),
};

export const ICONS = {
  run_start: "🎬", agent_register: "🚀", turn_start: "↻", llm_request: "⏳",
  llm_response: "🧠", permission_check: "🛡️", approval_request: "⏸️",
  approval_decision: "⚖️", tool_call: "🔧", tool_result: "📥", hook_eval: "🪝",
  context_stats: "📊", context_compact: "🗜️", subagent_done: "📫",
  mcp_connect: "🔌", run_end: "🏁", error: "❌",
};

export const SUBTITLES = {
  run_start: "运行开始", agent_register: "agent 上场", turn_start: "进入循环",
  llm_request: "等待模型", llm_response: "模型提议", permission_check: "权限门",
  approval_request: "等待人工审批", approval_decision: "审批结果",
  tool_call: "工具调用", tool_result: "结果回填", hook_eval: "钩子裁决",
  context_stats: "上下文计量", context_compact: "微压缩",
  subagent_done: "子代理收工", mcp_connect: "MCP 挂载", run_end: "运行结束", error: "异常",
};

export const ROLE_COLORS = {
  system: "var(--violet)",
  user: "var(--blue)",
  assistant: "var(--green)",
  tool: "var(--amber)",
};

export const SP_LEVEL_COLOR = {
  info: "#6ea8ff",
  tool: "#b48cff",
  success: "#4ade80",
  perm: "#fbbf24",
  danger: "#f87171",
  compact: "#2dd4bf",
  spawn: "#37d5d0",
  hook: "#f472b6",
};

// mcp_connect 由编排器以 agent="main" 发出且先于首个 turn_start，跳过以避免幻影第 1 轮
export const SP_SKIP_DOT = new Set(["turn_start", "run_start", "agent_register", "mcp_connect"]);

export const NARRATE = {
  run_start: d => `🎬 任务开始（${d.mode} 模式 · 预算 ${d.compact_budget} tok）：${(d.task || "").slice(0, 30)}…`,
  agent_register: d => `🚀 ${d.name} 上场（${d.is_subagent ? "子代理：独立上下文 + 只读工具" : "主代理"}）`,
  turn_start: () => "↻ 进入下一轮循环",
  llm_request: () => "⏳ 等待模型响应…",
  llm_response: d => `🧠 模型提议：${(d.text || "").slice(0, 42)}`,
  permission_check: d => d.verdict === "allow"
    ? `🛡️ 放行 ${d.tool}（${d.rule}）`
    : d.verdict === "deny"
      ? `🛡️ 拦截 ${d.tool}！${d.rule}——理由已回填，模型会换路`
      : `🛡️ ${d.tool} 需要人工确认`,
  approval_request: d => `⏸️ ${d.agent} 想执行 ${d.tool}——等你拍板`,
  approval_decision: d => `⚖️ 人工决定：${d.allow ? "批准" : "拒绝"}${d.note ? `（${d.note}）` : ""}`,
  tool_call: d => `🔧 调用 ${d.tool}`,
  tool_result: d => d.ok === false
    ? `📥 失败也是信息：${String(d.result || "").slice(0, 44)}`
    : `📥 结果回填：${String(d.result || "").slice(0, 44)}`,
  hook_eval: d => `${d.allow ? "🪝 钩子放行" : "🪝 钩子拦截（物理门禁）"}：${d.hook}`,
  context_stats: d => `📊 上下文 ${d.tokens} tok / 预算 ${d.budget}（${d.messages} 条消息）`,
  context_compact: d => `🗜️ 微压缩：丢弃 ${d.dropped?.length || 0} 条旧结果，释放 ~${d.freed_tokens} tok`,
  subagent_done: () => "📫 子代理收工，结论回流主线（过程不回流）",
  mcp_connect: d => `🔌 MCP 已连接：${d.server?.name || ""}（${(d.tools || []).length} 个工具，跨进程 JSON-RPC）`,
  run_end: d => `🏁 运行结束（${d.reason}）`,
  error: d => `❌ ${d.message || "引擎异常"}`,
};
