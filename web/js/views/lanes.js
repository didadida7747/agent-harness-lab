import { ICONS, SUBTITLES } from "../constants.js";
import { $, esc } from "../dom.js";
import { S, getAgentCount, visible } from "../state.js";

let activeLaneEl = null;

export function ensureLane(agentId, meta = {}) {
  let lane = S.lanes[agentId];
  if (lane) {
    if (meta.name && lane.nameEl.textContent !== meta.name) {
      lane.nameEl.textContent = meta.name;
      lane.badgeEl.textContent = meta.is_subagent ? "子代理" : "主代理";
      lane.badgeEl.className = "badge " + (meta.is_subagent ? "sub" : "main");
      lane.metaEl.textContent = `${meta.role || ""} · 上限 ${meta.max_turns || "?"} 轮`;
    }
    return lane;
  }
  const div = document.createElement("div");
  div.className = "lane";
  div.innerHTML = `
    <div class="lane-head">
      <span class="nm">${esc(meta.name || agentId)}</span>
      <span class="badge ${meta.is_subagent ? "sub" : "main"}">${meta.is_subagent ? "子代理" : "主代理"}</span>
      <span class="llmwait" style="display:none" title="正在等待模型响应（API 模式下这段可能长达数秒）">⏳</span>
      <div class="meta">${esc(meta.role || "")}${meta.max_turns ? ` · 上限 ${esc(meta.max_turns)} 轮` : ""}</div>
      <div class="meter"><i></i></div>
    </div>
    <div class="lane-body"></div>`;
  $("lanes").querySelector(".empty-tip")?.remove();
  $("lanes").appendChild(div);
  lane = {
    div,
    body: div.querySelector(".lane-body"),
    meter: div.querySelector(".meter > i"),
    nameEl: div.querySelector(".nm"),
    badgeEl: div.querySelector(".badge"),
    waitEl: div.querySelector(".llmwait"),
    headEl: div.querySelector(".lane-head"),
    metaEl: div.querySelector(".meta"),
    turns: 0,
  };
  S.lanes[agentId] = lane;
  S.laneOrder.push(agentId);
  $("kAgents").textContent = String(getAgentCount());
  return lane;
}

export function flashPair(ev) {
  if ((ev.type !== "tool_call" && ev.type !== "tool_result") || ev.detail?.call_id == null) return;
  const p = S.pairs[`${ev.agent}|${ev.detail.call_id}`];
  if (!p) return;
  const mate = ev.type === "tool_call" ? p.res : p.call;
  if (!mate) return;
  mate.classList.add("flash");
  setTimeout(() => mate.classList.remove("flash"), 1200);
  mate.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

export function addCard(ev, agentId, onSelectEvent, { subtle = false, quiet = false } = {}) {
  if (S.view !== "lanes") return;
  const lane = S.lanes[agentId] || ensureLane(agentId, {});
  const el = document.createElement("div");
  el.className = `card ${subtle ? "turn" : ev.level} ${visible(ev) ? "" : "hidden"}`;
  const sub = SUBTITLES[ev.type] || ev.type;
  const extras = [];
  if (ev.detail?.tool) extras.push(esc(ev.detail.tool));
  if (ev.detail?.elapsed != null && ev.type === "tool_result") extras.push(esc(ev.detail.elapsed) + "s");
  if (ev.detail?.diff) extras.push("📐 有改动");
  el.innerHTML = `<div class="t">${ICONS[ev.type] || "·"} ${esc(ev.title || sub)}</div>
                  <div class="s">#${esc(ev.seq)} · ${esc(sub)}${extras.length ? " · " + extras.join(" · ") : ""}</div>`;
  el.onclick = () => {
    onSelectEvent(ev);
    flashPair(ev);
  };
  ev._el = el;
  lane.body.appendChild(el);
  if (!quiet) {
    lane.body.scrollTop = lane.body.scrollHeight;
  }

  if (ev.type === "tool_call" && ev.detail?.call_id != null) {
    const k = `${agentId}|${ev.detail.call_id}`;
    (S.pairs[k] = S.pairs[k] || {}).call = el;
  }
  if (ev.type === "tool_result" && ev.detail?.call_id != null) {
    const k = `${agentId}|${ev.detail.call_id}`;
    (S.pairs[k] = S.pairs[k] || {}).res = el;
    el.classList.add("paired");
  }

  if (activeLaneEl && activeLaneEl !== lane.div) {
    activeLaneEl.classList.remove("active");
  }
  lane.div.classList.add("active");
  activeLaneEl = lane.div;
  if (!quiet) {
    lane.div.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
}

export function applyLaneFilters() {
  for (const ev of S.events) {
    if (ev._el) ev._el.classList.toggle("hidden", !visible(ev));
  }
}

export function clearLaneSelectionCache() {
  activeLaneEl = null;
}
