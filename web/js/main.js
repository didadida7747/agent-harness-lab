import { closeSSE, openSSE } from "./api.js";
import { LEVELS, VIEW_ORDER } from "./constants.js";
import { $, esc, setStatus } from "./dom.js";
import { exportMd } from "./export.js";
import {
  bindPanelEvents,
  hideFinal,
  loadMcpTools,
  loadWorkspace,
  narrate,
  removeApproval,
  showApproval,
  showDetail,
  showFinal,
} from "./panels.js";
import { createReplayController, loadRuns } from "./replay.js";
import { S, getAgentCount, resetEventState } from "./state.js";
import {
  ensureGraphCanvas,
  graphConsume,
  rebuildGraph,
  startGraphLoop,
  stopGraph,
} from "./views/graph.js";
import {
  addCard,
  applyLaneFilters,
  clearLaneSelectionCache,
  ensureLane,
} from "./views/lanes.js";
import {
  ensureSpiralCanvas,
  startSpiralLoop,
  stopSpiral,
} from "./views/spiral.js";
import { scheduleWaterfall } from "./views/waterfall.js";

function stopCanvases() {
  stopGraph();
  stopSpiral();
}

function drawNotes() {
  const scenarios = S.meta.scenarios || [];
  const id = $("scenario").value;
  const sc = scenarios.find(s => s.id === id);
  $("mapNotes").innerHTML = sc
    ? `当前场景任务书：<b>${esc(sc.task)}</b>` +
      (sc.needs_mcp
        ? " ｜ 本场景会拉起 <b>MCP Server</b>（library_search / library_read / library_outline），子代理走 MCP 读精读文章。"
        : "")
    : "";
}

function buildFilters() {
  const host = $("filters");
  host.innerHTML = `<span class="chip on" data-f="">全部</span>` +
    LEVELS.map(([k, label]) => `<span class="chip" data-f="${esc(k)}">${esc(label)}</span>`).join("");
  // 严格限定在 #filters 内，绝不误伤 .subbar 中的视图切换 chip
  host.querySelectorAll(".chip").forEach(c => {
    c.onclick = () => {
      const f = c.dataset.f;
      host.querySelectorAll(".chip").forEach(x => x.classList.remove("on"));
      c.classList.add("on");
      S.filters = new Set(f ? [f] : []);
      if (S.view === "lanes") applyLaneFilters();
      else if (S.view === "waterfall") scheduleWaterfall(showDetail);
    };
  });
}

function buildLegend() {
  $("legend").innerHTML = LEVELS.map(
    ([, label, c]) => `<span><i style="background:${c}"></i>${esc(label)}</span>`,
  ).join("");
}

function bumpKPIs(ev) {
  const k = S.kpi;
  if (ev.type === "tool_call") k.calls++;
  if (ev.type === "tool_result" && ev.detail?.ok === false) k.denies++;
  if (ev.type === "hook_eval" && ev.detail?.allow === false && ev.detail?.event !== "PreToolUse") {
    k.denies++;
  }
  if (ev.type === "context_compact") k.compacts++;
  if (ev.type === "context_stats") k.tokPeak = Math.max(k.tokPeak, ev.detail?.tokens || 0);
  $("kCalls").textContent = String(k.calls);
  $("kDenies").textContent = String(k.denies);
  $("kCompacts").textContent = String(k.compacts);
  $("kTok").textContent = String(k.tokPeak);
}

function onLiveDone() {
  if (!S.replay.on) setStatus(S, "done", "已结束");
  $("btnStop").disabled = true;
  $("btnStart").disabled = false;
  loadWorkspace();
  loadRuns();
}

function handleEvent(ev, opts = {}) {
  const quiet = typeof opts === "boolean" ? opts : !!opts.quiet;
  const countKpi = typeof opts === "boolean" ? !opts : (opts.countKpi ?? !quiet);

  if (ev.seq != null) {
    if (ev.seq <= S.lastSeq) return;
    S.lastSeq = ev.seq;
  }
  S.events.push(ev);
  $("btnExport").disabled = false;

  if (countKpi) {
    bumpKPIs(ev);
    $("kEvents").textContent = String(S.events.length);
    $("kAgents").textContent = String(getAgentCount());
  }

  switch (ev.type) {
    case "run_start":
      if (countKpi || !S.t0) S.t0 = ev.ts;
      addCard(ev, ev.agent, showDetail, { quiet });
      break;
    case "agent_register":
      if (S.view === "lanes") ensureLane(ev.agent, ev.detail || {});
      addCard(ev, ev.agent, showDetail, { quiet });
      break;
    case "context_stats": {
      const lane = S.lanes[ev.agent];
      if (lane) {
        const pct = Math.round((ev.detail?.ratio || 0) * 100);
        lane.meter.style.width = Math.min(100, pct) + "%";
        lane.meter.className = pct > 85 ? "fire" : pct > 60 ? "hot" : "";
        lane.metaEl.textContent = `第 ${lane.turns || 0} 轮 · ${ev.detail?.tokens ?? 0} tok / 预算 ${ev.detail?.budget ?? 0} · ${ev.detail?.messages ?? 0} 条消息`;
      }
      addCard(ev, ev.agent, showDetail, { subtle: true, quiet });
      break;
    }
    case "turn_start":
      if (S.lanes[ev.agent]) S.lanes[ev.agent].turns = ev.detail?.turn || 0;
      addCard(ev, ev.agent, showDetail, { subtle: true, quiet });
      break;
    case "llm_request":
      if (S.lanes[ev.agent]) S.lanes[ev.agent].waitEl.style.display = "";
      addCard(ev, ev.agent, showDetail, { subtle: true, quiet });
      break;
    case "llm_response":
      if (S.lanes[ev.agent]) S.lanes[ev.agent].waitEl.style.display = "none";
      addCard(ev, ev.agent, showDetail, { quiet });
      break;
    case "approval_request":
      if (!quiet && !S.replay.on) showApproval(ev);
      addCard(ev, ev.agent, showDetail, { quiet });
      break;
    case "approval_decision":
      removeApproval(ev.detail?.approval_id);
      addCard(ev, ev.agent, showDetail, { quiet });
      break;
    case "run_end":
      addCard(ev, ev.agent, showDetail, { quiet });
      if (!quiet) {
        if (!S.replay.on) {
          setStatus(S, "done", "已结束");
          closeSSE();
        }
        $("btnStop").disabled = true;
        $("btnStart").disabled = false;
        if (ev.detail?.final) {
          showFinal(
            ev.detail.final,
            ev.detail.reason,
            ev.detail.health,
            ev.detail.insights,
            ev.detail.mechanisms,
          );
        }
        loadWorkspace();
        loadRuns();
      }
      break;
    default:
      addCard(ev, ev.agent, showDetail, { quiet });
  }

  if (S.view === "waterfall") scheduleWaterfall(showDetail);
  if (S.view === "graph") graphConsume(ev, quiet);
  narrate(ev, quiet);
}

function renderCurrentView() {
  $("lanes").onclick = null;
  if (S.view === "waterfall") {
    stopCanvases();
    scheduleWaterfall(showDetail);
    return;
  }
  if (S.view === "graph") {
    stopSpiral();
    ensureGraphCanvas();
    rebuildGraph();
    startGraphLoop();
    return;
  }
  if (S.view === "spiral") {
    stopGraph();
    ensureSpiralCanvas(showDetail);
    startSpiralLoop();
    return;
  }
  stopCanvases();
  clearLaneSelectionCache();
  const evs = S.events;
  S.lanes = {};
  S.laneOrder = [];
  S.events = [];
  S.lastSeq = 0;
  S.pairs = {};
  $("lanes").innerHTML = evs.length ? "" : `<div class="empty-tip">点击「▶ 开始运行」——泳道视图将按 agent 分列展示实时事件流。</div>`;
  for (const ev of evs) handleEvent(ev, { quiet: true, countKpi: false });
}

function resetBoardDom() {
  resetEventState();
  clearLaneSelectionCache();
  ["kAgents", "kEvents", "kCalls", "kDenies", "kCompacts", "kTok"].forEach(id => {
    $(id).textContent = "0";
  });
  $("kElapsed").textContent = "0.0s";
  $("lanes").onclick = null;
  $("lanes").innerHTML = `<div class="empty-tip">画布已清空。</div>`;
  S.graph.canvas = null;
  S.graph.ctx = null;
  S.spiral.canvas = null;
  S.spiral.ctx = null;
  $("approvals").innerHTML = "";
  hideFinal();
}

let replayCtrl;

function ensureActiveCanvas() {
  if (S.view === "graph") {
    ensureGraphCanvas();
    startGraphLoop();
  } else if (S.view === "spiral") {
    ensureSpiralCanvas(showDetail);
    startSpiralLoop();
  }
}

function clearBoard() {
  S.followAbort?.abort();
  S.followAbort = null;
  replayCtrl?.stopReplayTimer();
  closeSSE();
  S.runId = null;
  stopCanvases();
  setStatus(S, "idle", "待命");
  $("btnStart").disabled = false;
  $("btnStop").disabled = true;
  $("btnExport").disabled = true;
  resetBoardDom();
  ensureActiveCanvas();
}

async function startRun() {
  clearBoard();
  hideFinal();
  const body = {
    scenario: $("scenario").value,
    mode: $("mode").value,
    llm: $("llm").value,
    compact_demo: $("compactDemo").checked,
    pacing: $("pacing").checked ? 0.45 : 0,
    api: {
      base_url: $("baseUrl").value,
      key: $("apiKey").value,
      model: $("model").value,
    },
  };
  try {
    const res = await fetch("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok || !data.run_id) {
      setStatus(S, "idle", "启动失败: " + (data.error || res.status));
      return;
    }
    S.runId = data.run_id;
    setStatus(S, "live", "直播中 · " + data.run_id);
    $("btnStop").disabled = false;
    $("btnStart").disabled = true;
    openSSE(data.run_id, {
      onEvent: ev => handleEvent(ev),
      onDone: onLiveDone,
      onError: onLiveDone,
    });
    loadRuns();
  } catch (e) {
    setStatus(S, "idle", "请求失败: " + e);
  }
}

async function stopRun() {
  if (!S.runId) return;
  await fetch(`/api/runs/${encodeURIComponent(S.runId)}/stop`, { method: "POST" });
}

function tickKPIs() {
  if (document.hidden || !S.t0 || !S.events.length) return;
  const last = S.events[S.events.length - 1];
  $("kElapsed").textContent = (last.ts - S.t0).toFixed(1) + "s";
}

function switchView(viewName) {
  document.querySelectorAll(".subbar .chip[data-view]").forEach(x => {
    x.classList.toggle("on", x.dataset.view === viewName);
  });
  S.view = viewName;
  renderCurrentView();
}

async function init() {
  bindPanelEvents();
  replayCtrl = createReplayController({
    clearBoard,
    resetBoardDom,
    ensureActiveCanvas,
    handleEvent,
    onLiveDone,
  });

  const cfg = await (await fetch("/api/config")).json();
  S.meta = cfg;
  try {
    S.mechanisms = (await (await fetch("/api/mechanisms")).json()).mechanisms || {};
  } catch (_) {
    S.mechanisms = {};
  }

  $("scenario").innerHTML = (cfg.scenarios || []).map(
    s => `<option value="${esc(s.id)}">${esc(s.title)}</option>`,
  ).join("");
  $("scenario").onchange = drawNotes;
  drawNotes();
  buildFilters();
  buildLegend();

  $("llm").onchange = () => $("apifields").classList.toggle("show", $("llm").value === "api");
  $("btnStart").onclick = startRun;
  $("btnStop").onclick = stopRun;
  $("btnClear").onclick = clearBoard;
  $("btnReplay").onclick = replayCtrl.replaySelected;
  $("btnFollow").onclick = replayCtrl.followSelected;
  $("btnPause").onclick = replayCtrl.togglePause;
  $("btnExport").onclick = exportMd;
  $("seek").oninput = e => replayCtrl.seekTo(Number(e.target.value));
  $("historySel").onchange = () => {
    const has = !!$("historySel").value;
    $("btnReplay").disabled = !has;
    $("btnFollow").disabled = !has;
  };

  document.querySelectorAll(".subbar .chip[data-view]").forEach(c => {
    c.onclick = () => switchView(c.dataset.view);
  });

  $("btnMcp").onclick = () => {
    const opened = $("mcpPanel").classList.toggle("open");
    if (opened) loadMcpTools();
  };

  document.addEventListener("keydown", e => {
    if (["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
    if (e.code === "Space" && !$("btnPause").disabled) {
      e.preventDefault();
      replayCtrl.togglePause();
    } else if (e.key === "ArrowLeft" && S.replay.on) {
      replayCtrl.seekTo(Math.max(0, S.replay.idx - 6));
    } else if (e.key === "ArrowRight" && S.replay.on) {
      replayCtrl.seekTo(Math.min(S.replay.src.length - 1, S.replay.idx + 4));
    } else if (["1", "2", "3"].includes(e.key)) {
      $("speed").value = { "1": "1", "2": "2", "3": "4" }[e.key];
    } else if (e.key === "v" || e.key === "V") {
      const nextIdx = (VIEW_ORDER.indexOf(S.view) + 1) % VIEW_ORDER.length;
      switchView(VIEW_ORDER[nextIdx]);
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      if (S.view === "graph") startGraphLoop();
      else if (S.view === "spiral") startSpiralLoop();
      tickKPIs();
    }
  });

  // 默认进入动效星图画布
  renderCurrentView();
  loadRuns();
  loadWorkspace();
  setInterval(tickKPIs, 500);
}

init();
