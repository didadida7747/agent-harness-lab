import { SUBTITLES } from "./constants.js";
import { S, getAgentOrder } from "./state.js";

/** 从 S.events 推导完整轨迹报告，在任意四视图（星图/螺旋/泳道/瀑布）均可完整导出。 */
export function exportMd() {
  if (!S.events.length) return;
  const k = S.kpi;
  const agents = getAgentOrder();
  const start = S.events.find(e => e.type === "run_start");
  const end = S.events.find(e => e.type === "run_end");

  const lines = [
    "# Agent 引擎可视化实验室 · 执行轨迹报告",
    "",
    `- 运行: \`${S.runId || "回放"}\``,
    start ? `- 任务: ${start.detail?.task || ""}` : "",
    `- 事件: ${S.events.length} 条 ｜ agents: ${agents.length} ｜ 工具调用: ${k.calls} ｜ 拦截: ${k.denies} ｜ 微压缩: ${k.compacts} 次 ｜ token 峰值: ${k.tokPeak}`,
    end ? `- 结束原因: ${end.detail?.reason}` : "",
    "",
    "## 时间线",
    "",
  ];

  const nameOf = {};
  const byAgent = new Map();
  for (const ev of S.events) {
    if (ev.type === "agent_register" && ev.detail?.name) {
      nameOf[ev.agent] = ev.detail.name;
    }
    if (!byAgent.has(ev.agent)) byAgent.set(ev.agent, []);
    byAgent.get(ev.agent).push(ev);
  }

  for (const aid of agents) {
    lines.push(`### ${S.lanes[aid]?.nameEl?.textContent || nameOf[aid] || aid}`, "");
    for (const ev of byAgent.get(aid) || []) {
      lines.push(`- **#${ev.seq} ${SUBTITLES[ev.type] || ev.type}** ${ev.title}`);
      const d = ev.detail || {};
      if (ev.type === "tool_result" && d.result) {
        lines.push(`  - 结果: ${String(d.result).split("\n")[0]}`);
      }
      if (ev.type === "tool_call" && d.args) {
        lines.push(`  - 参数: \`${JSON.stringify(d.args)}\``);
      }
      if (ev.type === "permission_check" && d.rule) {
        lines.push(`  - 规则: ${d.rule}`);
      }
    }
    lines.push("");
  }

  const writes = S.events.filter(
    e => e.type === "tool_result" && e.detail?.tool === "write_file" && e.detail?.ok !== false,
  );
  const calls = S.events.filter(
    e => e.type === "tool_call" && e.detail?.tool === "write_file",
  );
  if (writes.length) {
    lines.push("## 变更文件", "");
    for (const w of writes) {
      const call = calls.find(
        c => c.agent === w.agent && c.detail?.call_id === w.detail?.call_id,
      );
      const path = call?.detail?.args?.path || "?";
      const diffLines = (w.detail?.diff || "").split("\n");
      const adds = diffLines.filter(l => l.startsWith("+") && !l.startsWith("+++")).length;
      const dels = diffLines.filter(l => l.startsWith("-") && !l.startsWith("---")).length;
      lines.push(`- \`${path}\` ｜ +${adds} / -${dels} 行 ｜ ${w.detail?.elapsed ?? "?"}s`);
    }
    lines.push("");
  }

  if (end?.detail?.final) {
    lines.push("## 最终回答", "", end.detail.final, "");
  }

  const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${(S.runId || "replay").replace(/[^\w-]/g, "_")}.md`;
  a.click();
  URL.revokeObjectURL(a.href);
}
