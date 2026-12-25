import { CANVAS_MONO_FONT, SP_LEVEL_COLOR, SP_SKIP_DOT } from "../constants.js";
import { $ } from "../dom.js";
import { S, visible } from "../state.js";
import {
  attachCanvasResizeObserver,
  detachCanvasResizeObserver,
  drawGridBackground,
  syncCanvasSize,
} from "./canvas-utils.js";

function invalidateSpiralCache() {
  S.spiral.cacheKey = "";
}

export function ensureSpiralCanvas(onSelectEvent) {
  if (S.spiral.canvas?.isConnected) return;
  $("lanes").innerHTML = `<canvas id="spcanvas"></canvas>`;
  const c = $("spcanvas");
  S.spiral.canvas = c;
  S.spiral.ctx = c.getContext("2d");
  invalidateSpiralCache();
  syncCanvasSize(c, S.spiral, invalidateSpiralCache);
  attachCanvasResizeObserver(c, S.spiral, invalidateSpiralCache);
  c.onclick = e => {
    const rect = c.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const d = spiralDerive();
    for (const a of d.agents) {
      for (const p of a.dots) {
        if (Math.hypot(mx - p.x, my - p.y) < 10) {
          onSelectEvent(p.ev);
          return;
        }
      }
    }
  };
}

export function spiralDerive() {
  const c = S.spiral.canvas;
  const W = c?.clientWidth || 0;
  const H = c?.clientHeight || 0;
  const lastSeq = S.events[S.events.length - 1]?.seq ?? 0;
  const key = `${S.events.length}_${lastSeq}_${W}_${H}`;
  if (S.spiral.cacheKey === key && S.spiral.cache) return S.spiral.cache;

  const byAgent = new Map();
  for (const ev of S.events) {
    if (!byAgent.has(ev.agent)) byAgent.set(ev.agent, []);
    byAgent.get(ev.agent).push(ev);
  }

  const aggs = [];
  for (const [aid, evs] of byAgent) {
    if (aid === "mcp") continue;
    const reg = evs.find(e => e.type === "agent_register");
    const turns = [];
    let cur = null;
    for (const ev of evs) {
      if (ev.type === "turn_start") {
        cur = { n: ev.detail?.turn ?? turns.length + 1, items: [] };
        turns.push(cur);
        continue;
      }
      if (SP_SKIP_DOT.has(ev.type)) continue;
      if (!cur) {
        cur = { n: 1, items: [] };
        turns.push(cur);
      }
      cur.items.push(ev);
    }
    if (!turns.length) continue;
    aggs.push({
      id: aid,
      name: reg?.detail?.name || aid,
      isSub: !!reg?.detail?.is_subagent,
      turns,
    });
  }

  const main = aggs.find(a => !a.isSub) || aggs[0];
  const subs = aggs.filter(a => a !== main);

  const place = (agg, ccx, ccy, maxR) => {
    const dots = [];
    for (const t of agg.turns) {
      for (const ev of t.items) dots.push({ ev, turn: t.n });
    }
    const total = Math.max(1, dots.length);
    const revs = Math.max(1, agg.turns.length);
    const r0 = Math.min(26, maxR * 0.16);
    const totalAngle = revs * Math.PI * 2;
    const bounds = [];
    let idx = 0;
    for (const t of agg.turns) {
      bounds.push({ n: t.n, at: idx / total });
      for (const ev of t.items) {
        const f = idx / total;
        const th = -Math.PI / 2 + f * totalAngle;
        const r = r0 + f * (maxR - r0);
        dots[idx].pt = {
          ev,
          turn: t.n,
          x: ccx + r * Math.cos(th),
          y: ccy + r * Math.sin(th),
          th,
          r,
          idx,
        };
        idx++;
      }
    }
    agg.cx = ccx;
    agg.cy = ccy;
    agg.maxR = maxR;
    agg.dots = dots.map(d => d.pt);
    agg.bounds = bounds;
  };

  const mainMaxR = Math.min(W * 0.30, H * 0.42);
  if (main) place(main, W * 0.42, H * 0.47, mainMaxR);
  subs.forEach((s, i) => {
    const sy = subs.length === 1 ? H * 0.5 : H * (0.24 + 0.52 * i / (subs.length - 1));
    place(s, W * 0.80, sy, Math.min(120, H * 0.2));
  });

  S.spiral.cache = { W, H, agents: main ? [main, ...subs] : subs, main };
  S.spiral.cacheKey = key;
  return S.spiral.cache;
}

function drawSpiral(now) {
  const c = S.spiral.canvas;
  const ctx = S.spiral.ctx;
  if (!c || !ctx) return;
  syncCanvasSize(c, S.spiral, invalidateSpiralCache);
  const d = spiralDerive();
  const W = d.W;
  const H = d.H;
  if (!W || !H) return;

  ctx.setTransform(S.spiral.dpr, 0, 0, S.spiral.dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  drawGridBackground(ctx, W, H, "rgba(35,45,85,.3)");

  if (!d.agents.length) {
    ctx.fillStyle = "#5a668f";
    ctx.font = "14px 'Segoe UI', sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("点击「▶ 开始运行」——每一圈是一轮主循环，光点沿螺旋向外生长", W / 2, H / 2);
    return;
  }

  const sweep = (now / 3600) % (Math.PI * 2);
  for (const a of d.agents) {
    if (a.isSub && d.main) {
      ctx.save();
      ctx.setLineDash([5, 6]);
      ctx.strokeStyle = "rgba(55,213,208,.4)";
      ctx.beginPath();
      ctx.moveTo(d.main.cx, d.main.cy);
      ctx.lineTo(a.cx, a.cy);
      ctx.stroke();
      ctx.restore();
    }

    for (const b of a.bounds) {
      const th = -Math.PI / 2 + b.at * a.turns.length * Math.PI * 2;
      const rIn = a.maxR * 0.1;
      const rOut = a.maxR + (a.isSub ? 8 : 14);
      ctx.strokeStyle = a.isSub ? "rgba(138,151,196,.35)" : "rgba(138,151,196,.5)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(a.cx + rIn * Math.cos(th), a.cy + rIn * Math.sin(th));
      ctx.lineTo(a.cx + rOut * Math.cos(th), a.cy + rOut * Math.sin(th));
      ctx.stroke();
      ctx.fillStyle = a.isSub ? "rgba(138,151,196,.7)" : "#8a97c4";
      ctx.font = `${a.isSub ? 9 : 11}px ${CANVAS_MONO_FONT}`;
      ctx.textAlign = "center";
      ctx.fillText(
        a.isSub ? `·${b.n}` : `第${b.n}轮`,
        a.cx + (rOut + 12) * Math.cos(th),
        a.cy + (rOut + 12) * Math.sin(th) + 4,
      );
    }

    if (a.dots.length > 1) {
      ctx.strokeStyle = a.isSub ? "rgba(55,213,208,.5)" : "rgba(110,168,255,.55)";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(a.dots[0].x, a.dots[0].y);
      for (let i = 1; i < a.dots.length; i++) ctx.lineTo(a.dots[i].x, a.dots[i].y);
      ctx.stroke();
    }

    for (const p of a.dots) {
      const matched = visible(p.ev);
      const da = Math.abs(((p.th - sweep) % (Math.PI * 2) + Math.PI * 2) % (Math.PI * 2));
      const lit = Math.min(da, Math.PI * 2 - da) < 0.3;
      const rad = p.ev.level === "danger" ? 5.4 : p.ev.level === "spawn" ? 4.8 : 4;
      ctx.fillStyle = SP_LEVEL_COLOR[p.ev.level] || "#8a97c4";
      ctx.globalAlpha = matched ? (lit ? 1 : 0.85) : 0.16;
      ctx.shadowBlur = matched ? (lit ? 12 : 6) : 0;
      ctx.shadowColor = ctx.fillStyle;
      ctx.beginPath();
      ctx.arc(p.x, p.y, rad, 0, Math.PI * 2);
      ctx.fill();
      ctx.shadowBlur = 0;
      ctx.fillStyle = "#0b1020";
      ctx.beginPath();
      ctx.arc(p.x, p.y, 1.4, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 1;
    }

    let newest = null;
    for (const p of a.dots) {
      if (p.ev.seq > (newest?.ev.seq || 0)) newest = p;
    }
    if (newest) {
      const t = (now % 1100) / 1100;
      ctx.strokeStyle = "#dbe4ff";
      ctx.globalAlpha = 1 - t;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.arc(newest.x, newest.y, 5 + t * 12, 0, Math.PI * 2);
      ctx.stroke();
      ctx.globalAlpha = 1;
    }

    ctx.textAlign = "center";
    ctx.fillStyle = "#dbe4ff";
    ctx.font = "600 13px 'Segoe UI', sans-serif";
    ctx.fillText(a.name, a.cx, a.cy + 5);
    ctx.fillStyle = "#8a97c4";
    ctx.font = `10.5px ${CANVAS_MONO_FONT}`;
    ctx.fillText(`${a.id} · ${a.turns.length} 轮`, a.cx, a.cy + 20);
  }
}

function spiralLoop(ts) {
  if (S.view !== "spiral" || document.hidden) {
    S.spiral.raf = 0;
    return;
  }
  drawSpiral(ts || performance.now());
  S.spiral.raf = requestAnimationFrame(spiralLoop);
}

export function startSpiralLoop() {
  if (!S.spiral.raf && !document.hidden && S.view === "spiral") {
    S.spiral.raf = requestAnimationFrame(spiralLoop);
  }
}

export function stopSpiral() {
  if (S.spiral.raf) {
    cancelAnimationFrame(S.spiral.raf);
    S.spiral.raf = 0;
  }
  detachCanvasResizeObserver(S.spiral);
}
