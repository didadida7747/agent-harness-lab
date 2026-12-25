import { SUBTITLES } from "../constants.js";
import { $, esc } from "../dom.js";
import { S, visible } from "../state.js";

const TICK_MAP = {
  llm_response: ["tick", "think", 12],
  permission_check: ["tick", "perm", 20],
  hook_eval: ["tick", "hook", 20],
  context_compact: ["tick", "compact", 20],
  agent_register: ["tick", "spawn", 20],
  subagent_done: ["tick", "spawn", 20],
  mcp_connect: ["tick", "spawn", 20],
  run_end: ["tick", "spawn", 20],
  error: ["tick", "bad", 20],
};

let seqIndex = new Map();

export function scheduleWaterfall(onSelectEvent) {
  if (S.wfScheduled) return;
  S.wfScheduled = true;
  requestAnimationFrame(() => {
    S.wfScheduled = false;
    renderWaterfall(onSelectEvent);
  });
}

export function renderWaterfall(onSelectEvent) {
  if (S.view !== "waterfall") return;
  const evs = S.events;
  if (!evs.length) {
    $("lanes").innerHTML = `<div class="empty-tip">点击「▶ 开始运行」——横向瀑布图将按时间轴展示每个 agent 的工具调用 span 与关键事件。</div>`;
    return;
  }

  const t0 = evs[0].ts;
  const tEnd = Math.max(0.001, evs[evs.length - 1].ts - t0);
  const pct = ts => Math.max(0, Math.min(100, ((ts - t0) / tEnd) * 100));

  // 单趟 O(N) 按 agent 分组并建立 seq 索引，替代 O(N×agents) 重复 filter
  const order = [];
  const byAgent = new Map();
  const names = {};
  const isSubMap = {};
  seqIndex = new Map();

  for (const ev of evs) {
    seqIndex.set(ev.seq, ev);
    if (!byAgent.has(ev.agent)) {
      byAgent.set(ev.agent, []);
      order.push(ev.agent);
    }
    byAgent.get(ev.agent).push(ev);
    if (ev.type === "agent_register") {
      if (ev.detail?.name) names[ev.agent] = ev.detail.name;
      if (ev.detail?.is_subagent) isSubMap[ev.agent] = true;
    }
  }

  const openCalls = {};
  let html = `<div class="wf"><div class="wf-head"><b style="font-size:13px">📈 执行瀑布图</b>
    <span style="color:var(--faint);font-size:11px">${tEnd.toFixed(1)}s · 点色块看详情 · 紫条=工具span 蓝细线=模型提议 红点=拦截</span></div>
    <div class="wf-axis"><span style="left:0%">0s</span><span style="left:50%">${(tEnd / 2).toFixed(1)}s</span><span style="left:100%">${tEnd.toFixed(1)}s</span></div>`;

  for (const aid of order) {
    const lane = S.lanes[aid];
    const label = lane?.nameEl?.textContent || names[aid] || aid;
    const isSub = Boolean(isSubMap[aid] || lane?.badgeEl?.textContent === "子代理" || /^sub/.test(aid));
    html += `<div class="wf-row ${isSub ? "sub" : ""}">
      <div class="wf-label" title="${esc(aid)}">${esc(label)}<small>${esc(aid)}</small></div>
      <div class="wf-track">`;

    for (const ev of byAgent.get(aid)) {
      const t = ev.ts;
      const tip = `#${ev.seq} ${SUBTITLES[ev.type] || ev.type}: ${ev.title}`;
      if (ev.type === "tool_call" && ev.detail?.call_id != null) {
        openCalls[`${aid}|${ev.detail.call_id}`] = t;
        continue;
      }
      if (ev.type === "tool_result" && ev.detail?.call_id != null) {
        const key = `${aid}|${ev.detail.call_id}`;
        const start = openCalls[key] ?? t;
        delete openCalls[key];
        if (!visible(ev)) continue;
        const cls = ev.detail.ok === false ? "tool bad" : "tool";
        html += `<div class="wf-span ${cls}" data-seq="${esc(ev.seq)}"
          style="left:${pct(start)}%;width:${Math.max(0.6, pct(t) - pct(start))}%"
          title="${esc(tip)}（${(t - start).toFixed(2)}s）"></div>`;
        continue;
      }
      if (!visible(ev)) continue;
      const spec = TICK_MAP[ev.type];
      if (spec) {
        const [base, color, h] = spec;
        html += `<div class="wf-span ${base} ${color}" data-seq="${esc(ev.seq)}"
          style="left:${pct(t)}%;top:${Math.max(2, (34 - h) / 2)}px;height:${h}px"
          title="${esc(tip)}"></div>`;
      }
    }

    for (const [key, start] of Object.entries(openCalls)) {
      if (!key.startsWith(aid + "|")) continue;
      html += `<div class="wf-span tool" style="left:${pct(start)}%;width:${Math.max(0.6, 100 - pct(start))}%;opacity:.5"
        title="进行中…"></div>`;
    }
    html += `</div></div>`;
  }
  html += `</div>`;

  const host = $("lanes");
  host.innerHTML = html;
  host.onclick = e => {
    const span = e.target.closest(".wf-span[data-seq]");
    if (!span) return;
    const ev = seqIndex.get(Number(span.dataset.seq));
    if (ev) onSelectEvent(ev);
  };
}
