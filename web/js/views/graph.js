import { CANVAS_MONO_FONT, SUBTITLES } from "../constants.js";
import { $, esc } from "../dom.js";
import { S, getAgentCount } from "../state.js";
import {
  attachCanvasResizeObserver,
  detachCanvasResizeObserver,
  drawGridBackground,
  syncCanvasSize,
} from "./canvas-utils.js";

const NODE_R = nd => (nd.isMcp ? 22 : nd.isSub ? 26 : 34);

function hashAngle(s) {
  let h = 0;
  for (const ch of String(s)) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return (h % 360) * Math.PI / 180;
}

function graphLayout() {
  const c = S.graph.canvas;
  if (!c || !c.clientWidth || !c.clientHeight) return;
  const W = c.clientWidth;
  const H = c.clientHeight;
  const m = S.graph.nodes["main"];
  if (m) { m.baseX = W * 0.20; m.baseY = H * 0.55; }
  const mk = S.graph.nodes["mcp"];
  if (mk) { mk.baseX = W * 0.20; mk.baseY = H * 0.14; }
  const subs = S.graph.order.filter(id => id !== "main" && id !== "mcp");
  subs.forEach((id, i) => {
    const nd = S.graph.nodes[id];
    nd.baseX = W * 0.72;
    nd.baseY = subs.length === 1 ? H * 0.5 : H * (0.16 + 0.68 * i / (subs.length - 1));
  });
}

function graphNode(id, meta, instant) {
  const g = S.graph;
  const now = performance.now();
  if (g.nodes[id]) {
    if (meta.name) g.nodes[id].name = meta.name;
    graphLayout();
    return g.nodes[id];
  }
  const parent = meta.is_subagent ? (g.nodes["main"] || null) : null;
  const nd = {
    id,
    name: meta.name || id,
    role: meta.role || "",
    isSub: !!meta.is_subagent,
    isMcp: id === "mcp",
    baseX: 0,
    baseY: 0,
    x: 0,
    y: 0,
    phase: Math.random() * Math.PI * 2,
    ring: 0,
    turns: 0,
    wait: false,
    done: false,
    bornAt: instant ? 0 : now,
    fromX: parent ? parent.x : undefined,
    fromY: parent ? parent.y : undefined,
    glowUntil: 0,
    badUntil: 0,
    amberUntil: 0,
    tealUntil: 0,
    parent: meta.is_subagent ? "main" : (id === "mcp" ? "main" : null),
  };
  g.nodes[id] = nd;
  g.order.push(id);
  $("kAgents").textContent = String(getAgentCount());
  graphLayout();
  if (parent && !instant) {
    nd.fromX = parent.baseX;
    nd.fromY = parent.baseY;
  }
  return nd;
}

function ndPos(nd, now) {
  let bx = nd.baseX;
  let by = nd.baseY;
  if (nd.bornAt && nd.fromX != null) {
    const t = Math.min(1, (now - nd.bornAt) / 700);
    const e = 1 - Math.pow(1 - t, 3);
    bx = nd.fromX + (bx - nd.fromX) * e;
    by = nd.fromY + (by - nd.fromY) * e;
    if (t >= 1) nd.fromX = undefined;
  }
  nd.x = bx;
  nd.y = by + Math.sin(now / 900 + nd.phase) * 4;
}

function orbitPoint(nd, angle) {
  return { x: nd.x + Math.cos(angle) * 72, y: nd.y + Math.sin(angle) * 72 };
}

function addParticle(p) {
  S.graph.particles.push({ t0: performance.now(), dur: 650, ...p });
  if (S.graph.particles.length > 90) S.graph.particles.splice(0, 30);
}

function addFloat(nd, text, color) {
  S.graph.floats.push({
    x: nd.x,
    y: nd.y - 40,
    text,
    color: color || "#dbe4ff",
    t0: performance.now(),
    dur: 1500,
  });
  if (S.graph.floats.length > 40) S.graph.floats.splice(0, 15);
}

function spawnCall(nd, angle, tool) {
  const p = orbitPoint(nd, angle);
  addParticle({ kind: "out", x0: nd.x, y0: nd.y, x1: p.x, y1: p.y, color: "#b48cff", label: tool });
}

function spawnResult(nd, angle, ok, result) {
  const p = orbitPoint(nd, angle);
  const col = ok ? "#4ade80" : "#f87171";
  addParticle({ kind: "in", x0: p.x, y0: p.y, x1: nd.x, y1: nd.y, color: col, ripple: true });
  if (!ok) addFloat(nd, "🚫 " + String(result || "").slice(0, 16), col);
}

function spawnMsg(from, to, color) {
  addParticle({ kind: "msg", x0: from.x, y0: from.y, x1: to.x, y1: to.y, color, size: 5, dur: 850 });
}

export function openGraphAgent(id) {
  const nd = S.graph.nodes[id];
  if (!nd) return;
  const evs = S.events.filter(e => e.agent === id).slice(-10).reverse();
  $("dTitle").textContent = `🛰️ ${nd.name}（${nd.id}${nd.isSub ? " · 子代理" : ""}）`;
  let html = `<div class="lbl">节点状态</div><pre>${esc(JSON.stringify({
    角色: nd.role || "-",
    轮次: nd.turns,
    token负载: Math.round(nd.ring * 100) + "%",
    状态: nd.done ? "已收工" : nd.wait ? "等待模型" : "运行中",
    最近事件: evs.map(e => `#${e.seq} ${SUBTITLES[e.type] || e.type} ${e.title}`).slice(0, 8),
  }, null, 1))}</pre>`;
  const mech = S.mechanisms?.[nd.isSub ? "agent_register" : "turn_start"];
  if (mech) {
    html += `<div class="lbl">机制解读</div><div style="font-size:12px;color:var(--dim)">${esc(mech.idea)}</div>`;
  }
  $("dBody").innerHTML = html;
  $("drawer").classList.add("open");
}

export function ensureGraphCanvas() {
  if (S.graph.canvas?.isConnected) return;
  $("lanes").innerHTML = `<canvas id="gcanvas"></canvas>`;
  const c = $("gcanvas");
  S.graph.canvas = c;
  S.graph.ctx = c.getContext("2d");
  syncCanvasSize(c, S.graph, graphLayout);
  attachCanvasResizeObserver(c, S.graph, graphLayout);
  c.onclick = e => {
    const rect = c.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    for (const id of S.graph.order) {
      const nd = S.graph.nodes[id];
      if (nd && Math.hypot(mx - nd.x, my - nd.y) < 44) {
        openGraphAgent(id);
        return;
      }
    }
  };
}

export function graphConsume(ev, quiet) {
  const g = S.graph;
  const now = performance.now();
  const nd = g.nodes[ev.agent];
  switch (ev.type) {
    case "agent_register":
      graphNode(ev.agent, ev.detail || {}, quiet);
      break;
    case "mcp_connect": {
      const m = graphNode("mcp", { name: "MCP · " + (ev.detail?.server?.name || "server") }, quiet);
      if (!quiet) addFloat(m, "🔌 已挂载", "#37d5d0");
      break;
    }
    case "turn_start":
      if (nd) nd.turns = ev.detail?.turn || nd.turns;
      break;
    case "llm_request":
      if (nd) nd.wait = true;
      break;
    case "llm_response":
      if (nd) {
        nd.wait = false;
        nd.glowUntil = now + 700;
        if (!quiet) addFloat(nd, "🧠 " + (ev.detail?.text || "").slice(0, 14), "#6ea8ff");
      }
      break;
    case "tool_call":
      if (nd && !quiet && ev.detail?.call_id != null && ev.detail.tool !== "spawn_agent") {
        spawnCall(nd, hashAngle(ev.detail.tool), ev.detail.tool);
      }
      break;
    case "tool_result":
      if (nd && !quiet && ev.detail?.call_id != null && ev.detail.tool !== "spawn_agent") {
        spawnResult(nd, hashAngle(ev.detail.tool), ev.detail.ok !== false, ev.detail.result);
      }
      break;
    case "permission_check":
      if (nd) {
        if (ev.detail?.verdict === "deny") {
          nd.badUntil = now + 900;
          if (!quiet) addFloat(nd, "🚫 deny", "#f87171");
        } else if (ev.detail?.verdict === "confirm") {
          nd.amberUntil = now + 1500;
        }
      }
      break;
    case "approval_request":
      if (nd) {
        nd.amberUntil = now + 999999;
        if (!quiet) addFloat(nd, "⏸️ 等人", "#fbbf24");
      }
      break;
    case "approval_decision":
      if (nd) {
        nd.amberUntil = 0;
        nd.glowUntil = now + 900;
      }
      break;
    case "hook_eval":
      if (nd) {
        if (ev.detail?.allow === false) {
          nd.badUntil = now + 900;
          if (!quiet) addFloat(nd, "🪝 拦截", "#f87171");
        } else if (!quiet) {
          addFloat(nd, "🪝 放行", "#f472b6");
        }
      }
      break;
    case "context_stats":
      if (nd) nd.ring = Math.min(1, ev.detail?.ratio || 0);
      break;
    case "context_compact":
      if (nd) {
        nd.tealUntil = now + 900;
        if (!quiet) addFloat(nd, "🗜️ -" + (ev.detail?.freed_tokens || 0) + " tok", "#2dd4bf");
      }
      break;
    case "subagent_done": {
      const child = nd;
      const par = g.nodes[child?.parent] || g.nodes["main"];
      if (!quiet && child && par) spawnMsg(child, par, "#37d5d0");
      if (child) child.done = true;
      if (par) par.glowUntil = now + 900;
      break;
    }
    case "run_end": {
      const m = g.nodes["main"];
      if (m && !quiet) {
        m.glowUntil = now + 1200;
        addFloat(m, "🏁", "#4ade80");
      }
      break;
    }
    case "error":
      if (nd) {
        nd.badUntil = now + 1200;
        if (!quiet) addFloat(nd, "❌", "#f87171");
      }
      break;
  }
}

export function rebuildGraph() {
  S.graph.nodes = {};
  S.graph.order = [];
  S.graph.particles = [];
  S.graph.floats = [];
  S.graph.ripples = [];
  graphLayout();
  for (const ev of S.events) graphConsume(ev, true);
}

function drawGraph(now) {
  const c = S.graph.canvas;
  const ctx = S.graph.ctx;
  if (!c || !ctx) return;
  syncCanvasSize(c, S.graph, graphLayout);
  const W = c.clientWidth;
  const H = c.clientHeight;
  if (!W || !H) return;

  ctx.setTransform(S.graph.dpr, 0, 0, S.graph.dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  drawGridBackground(ctx, W, H, "rgba(35,45,85,.35)");

  const nodes = S.graph.order.map(id => S.graph.nodes[id]);
  for (const nd of nodes) ndPos(nd, now);

  // 边：parent → child（贝塞尔曲线，MCP 为虚线）
  ctx.lineWidth = 1.6;
  for (const nd of nodes) {
    if (!nd.parent) continue;
    const p = S.graph.nodes[nd.parent];
    if (!p) continue;
    const prog = Math.min(1, (now - nd.bornAt) / 700);
    const mx = (p.x + nd.x) / 2;
    const my = (p.y + nd.y) / 2 - 60;
    ctx.save();
    if (nd.isMcp) ctx.setLineDash([6, 6]);
    ctx.strokeStyle = nd.isMcp ? "rgba(55,213,208,.5)" : "rgba(110,168,255,.45)";
    ctx.beginPath();
    ctx.moveTo(p.x, p.y);
    const ex = p.x + (nd.x - p.x) * prog;
    const ey = p.y + (nd.y - p.y) * prog;
    ctx.quadraticCurveTo(mx, my, ex, ey);
    ctx.stroke();
    ctx.restore();
  }

  // 粒子
  const nextParticles = [];
  for (const p of S.graph.particles) {
    const t = Math.min(1, (now - p.t0) / (p.dur || 650));
    const e = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
    const x = p.x0 + (p.x1 - p.x0) * e;
    const y = p.y0 + (p.y1 - p.y0) * e;
    ctx.globalAlpha = 1 - t * 0.25;
    ctx.fillStyle = p.color;
    ctx.beginPath();
    ctx.arc(x, y, p.size || 4.2, 0, Math.PI * 2);
    ctx.fill();
    ctx.globalAlpha = 1;
    if (t >= 1) {
      if (p.ripple) S.graph.ripples.push({ x: p.x1, y: p.y1, t0: now, color: p.color });
    } else {
      nextParticles.push(p);
    }
  }
  S.graph.particles = nextParticles;

  // 涟漪
  const nextRipples = [];
  for (const r of S.graph.ripples) {
    const t = (now - r.t0) / 500;
    if (t >= 1) continue;
    ctx.strokeStyle = r.color;
    ctx.globalAlpha = 1 - t;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(r.x, r.y, 10 + t * 34, 0, Math.PI * 2);
    ctx.stroke();
    ctx.globalAlpha = 1;
    nextRipples.push(r);
  }
  S.graph.ripples = nextRipples;

  // 节点
  for (const nd of nodes) {
    const r = NODE_R(nd);
    ctx.save();
    if (nd.done) ctx.globalAlpha = 0.55;
    ctx.fillStyle = "#131b38";
    ctx.beginPath();
    ctx.arc(nd.x, nd.y, r, 0, Math.PI * 2);
    ctx.fill();

    let ring = "#5a668f";
    if (now < nd.badUntil) ring = "#f87171";
    else if (now < nd.amberUntil) ring = "#fbbf24";
    else if (now < nd.tealUntil) ring = "#2dd4bf";
    else if (now < nd.glowUntil) ring = "#6ea8ff";

    ctx.shadowBlur = now < nd.glowUntil || now < nd.badUntil ? 18 : 8;
    ctx.shadowColor = ring;
    ctx.strokeStyle = ring;
    ctx.lineWidth = 2.4;
    ctx.beginPath();
    ctx.arc(nd.x, nd.y, r, 0, Math.PI * 2);
    ctx.stroke();
    ctx.shadowBlur = 0;

    if (nd.ring > 0) {
      ctx.strokeStyle = nd.ring > 0.85 ? "#f87171" : nd.ring > 0.6 ? "#fbbf24" : "#2dd4bf";
      ctx.lineWidth = 3.4;
      ctx.beginPath();
      ctx.arc(nd.x, nd.y, r + 6, -Math.PI / 2, -Math.PI / 2 + nd.ring * Math.PI * 2);
      ctx.stroke();
    }

    if (nd.wait) {
      ctx.strokeStyle = "#6ea8ff";
      ctx.lineWidth = 2;
      ctx.setLineDash([5, 7]);
      ctx.lineDashOffset = -(now / 24) % 12;
      ctx.beginPath();
      ctx.arc(nd.x, nd.y, r + 12, 0, Math.PI * 2);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    ctx.textAlign = "center";
    ctx.fillStyle = "#dbe4ff";
    ctx.font = "15px sans-serif";
    ctx.fillText(nd.isMcp ? "🔌" : nd.isSub ? "🛰️" : "🤖", nd.x, nd.y + 5);
    ctx.font = "600 13px 'Segoe UI', sans-serif";
    ctx.fillText(nd.name, nd.x, nd.y + r + 18);
    ctx.font = `10.5px ${CANVAS_MONO_FONT}`;
    ctx.fillStyle = "#8a97c4";
    ctx.fillText(`${nd.id}${nd.turns ? " · " + nd.turns + " 轮" : ""}`, nd.x, nd.y + r + 33);
    ctx.restore();
  }

  // 悬浮字
  const nextFloats = [];
  for (const f of S.graph.floats) {
    const t = (now - f.t0) / f.dur;
    if (t >= 1) continue;
    ctx.globalAlpha = 1 - t;
    ctx.fillStyle = f.color;
    ctx.font = "600 12.5px 'Segoe UI', sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(f.text, f.x, f.y - t * 30);
    ctx.globalAlpha = 1;
    nextFloats.push(f);
  }
  S.graph.floats = nextFloats;

  if (!nodes.length) {
    ctx.fillStyle = "#5a668f";
    ctx.font = "14px 'Segoe UI', sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("点击「▶ 开始运行」——agent 将作为星图节点登场", W / 2, H / 2);
  }
}

function graphLoop(ts) {
  if (S.view !== "graph" || document.hidden) {
    S.graph.raf = 0;
    return;
  }
  drawGraph(ts || performance.now());
  S.graph.raf = requestAnimationFrame(graphLoop);
}

export function startGraphLoop() {
  if (!S.graph.raf && !document.hidden && S.view === "graph") {
    S.graph.raf = requestAnimationFrame(graphLoop);
  }
}

export function stopGraph() {
  if (S.graph.raf) {
    cancelAnimationFrame(S.graph.raf);
    S.graph.raf = 0;
  }
  detachCanvasResizeObserver(S.graph);
}
