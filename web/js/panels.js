import { NARRATE, ROLE_COLORS, SUBTITLES } from "./constants.js";
import { $, ding, esc } from "./dom.js";
import { S } from "./state.js";

let narrRaf = 0;

/* ---------------- 审批台（事件委托，零内联 onclick） ---------------- */

export function bindPanelEvents() {
  $("btnMcpClose").onclick = () => $("mcpPanel").classList.remove("open");
  $("btnMcpRun").onclick = runMcpTool;
  $("btnDrawerClose").onclick = () => $("drawer").classList.remove("open");
  $("btnWsRefresh").onclick = loadWorkspace;
  $("rateUp").onclick = () => rate(1);
  $("rateDown").onclick = () => rate(-1);
  $("btnRateSubmit").onclick = submitRate;

  $("approvals").addEventListener("click", e => {
    const btn = e.target.closest("button[data-approval-id][data-decision]");
    if (!btn) return;
    resolveApproval(btn.dataset.approvalId, btn.dataset.decision);
  });

  $("dBody").addEventListener("click", e => {
    const btn = e.target.closest("button[data-mech-type]");
    if (!btn) return;
    loadMechArticle(btn.dataset.mechType);
  });

  $("wsList").addEventListener("click", e => {
    const el = e.target.closest("[data-file]");
    if (el) showWsFile(el.dataset.file);
  });
}

export function showApproval(ev) {
  ding();
  const d = ev.detail || {};
  const apId = String(d.approval_id || "");
  const card = document.createElement("div");
  card.className = "ap-card";
  card.id = "ap_" + apId;
  card.innerHTML = `
    <h4>⏸️ 权限闸门 · 等待人工确认（${esc(d.agent)} 想执行 ${esc(d.tool)}）</h4>
    <pre>${esc(JSON.stringify(d.args, null, 1))}</pre>
    <div style="color:var(--amber);font-size:12px">理由：${esc(d.reason)}</div>
    <div style="color:var(--faint);font-size:11px;margin-top:2px">⌛ 10 分钟内未处理将自动按拒绝处理；备注会原文回填给模型。</div>
    <div class="row">
      <input type="text" placeholder="备注（可选，会回填给模型）" data-approval-note="${esc(apId)}">
      <button class="primary" data-approval-id="${esc(apId)}" data-decision="allow">批准</button>
      <button class="danger" data-approval-id="${esc(apId)}" data-decision="deny">拒绝</button>
    </div>`;
  $("approvals").appendChild(card);
}

export function removeApproval(id) {
  document.getElementById("ap_" + id)?.remove();
}

export async function resolveApproval(id, decision) {
  if (!S.runId) return;
  const card = document.getElementById("ap_" + id);
  const note = card?.querySelector("input[data-approval-note]")?.value || "";
  await fetch(`/api/runs/${encodeURIComponent(S.runId)}/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ approval_id: id, decision, note }),
  });
}

/* ---------------- 详情抽屉（含 diff 与机制原文） ---------------- */

export function renderDiff(text) {
  return String(text).split("\n").map(line => {
    const c = line.startsWith("+++") || line.startsWith("---")
      ? "var(--faint)"
      : line.startsWith("@@")
        ? "var(--blue)"
        : line.startsWith("+")
          ? "var(--green)"
          : line.startsWith("-")
            ? "var(--red)"
            : "var(--dim)";
    return `<span style="color:${c}">${esc(line) || " "}</span>`;
  }).join("\n");
}

export function showDetail(ev) {
  $("dTitle").textContent = `#${ev.seq} ${SUBTITLES[ev.type] || ev.type} · ${ev.agent}`;
  const d = { ...(ev.detail || {}) };
  const diff = d.diff; delete d.diff;
  const comp = d.composition; delete d.composition;
  const preview = d.messages_preview; delete d.messages_preview;

  let html = "";
  const mech = S.mechanisms?.[ev.type];
  if (mech) {
    html += `<div class="lbl">机制解读 · ${esc(mech.name)}</div>
      <div style="font-size:12px;color:var(--dim);margin-bottom:4px">${esc(mech.idea)}</div>
      <div style="font-size:11px;color:var(--faint)">实现：<code style="color:var(--teal)">${esc(mech.code)}</code></div>
      ${mech.exercise ? `<div style="font-size:12px;color:var(--dim);margin:6px 0 2px">🧪 <b style="color:var(--fg)">动手练习</b>：${esc(mech.exercise)}</div>` : ""}
      <button style="margin:6px 0;padding:4px 10px;font-size:11.5px" data-mech-type="${esc(ev.type)}">📖 读精读原文相关段落</button>
      <div id="mechArticle"></div>`;
  }

  if (Array.isArray(comp) && comp.length) {
    const total = comp.reduce((s, x) => s + (x.tokens || 0), 0) || 1;
    const bars = comp.map(x => {
      const color = ROLE_COLORS[x.role] || "var(--faint)";
      const pct = ((x.tokens || 0) / total * 100).toFixed(1);
      return `<i style="width:${pct}%;background:${color}" title="${esc(x.role)}: ${esc(x.tokens)} tok"></i>`;
    }).join("");
    const legend = comp.map(x => {
      const color = ROLE_COLORS[x.role] || "var(--faint)";
      return `<span><i style="background:${color}"></i>${esc(x.role)} ${esc(x.tokens)} tok</span>`;
    }).join("");
    html += `<div class="lbl">上下文组成（按 role）</div>
             <div class="ctxbar">${bars}</div><div class="ctxlegend">${legend}</div>`;
  }

  if (Array.isArray(preview) && preview.length) {
    const items = preview.map(m => {
      const squeezed = String(m.preview || "").startsWith("[已压缩]");
      const c = ROLE_COLORS[m.role] || "var(--faint)";
      return `<div style="margin:3px 0;font:11px var(--mono);color:var(--dim)">
        <b style="color:${c}">${esc(m.role)}</b>
        <span style="color:var(--faint)">(${esc(m.tokens)}t)</span>
        ${squeezed ? "🗜️ " : ""}${esc(m.preview)}</div>`;
    }).join("");
    html += `<div class="lbl">上下文时间旅行 · 模型这一轮看到的 ${esc(preview.length)} 条消息</div>
             <pre style="max-height:260px">${items}</pre>`;
  }

  if (Object.keys(d).length) {
    html += `<div class="lbl">事件负载</div><pre>${esc(JSON.stringify(d, null, 1))}</pre>`;
  }
  if (diff) {
    html += `<div class="lbl">写入差异（unified diff）</div><pre>${renderDiff(diff)}</pre>`;
  }
  if (!html) html = "<pre>（无负载）</pre>";

  $("dBody").innerHTML = html;
  $("drawer").classList.add("open");
}

export async function loadMechArticle(etype) {
  const box = document.getElementById("mechArticle");
  if (!box) return;
  box.innerHTML = "<div style='color:var(--faint);font-size:11px'>检索原文中…</div>";
  try {
    const d = await (await fetch(`/api/mechanism/${encodeURIComponent(etype)}`)).json();
    if (d.error) {
      box.innerHTML = `<pre>${esc(d.error)}</pre>`;
      return;
    }
    box.innerHTML = `<div style="font-size:11px;color:var(--cyan);margin:4px 0">
        📖 ${esc(d.article)} ｜ ${esc(d.note || "")}</div>
      <pre>${esc((d.lines || []).join("\n"))}</pre>`;
  } catch (e) {
    box.innerHTML = `<pre>加载失败: ${esc(e)}</pre>`;
  }
}

/* ---------------- MCP 工具台 ---------------- */

export async function loadMcpTools() {
  try {
    const d = await (await fetch("/api/mcp/tools")).json();
    if (d.error) {
      $("mcpResult").textContent = d.error;
      return;
    }
    S.mcpTools = d.tools || [];
    $("mcpTool").innerHTML = S.mcpTools.map((t, i) =>
      `<option value="${i}" title="${esc(t.description)}">${esc(t.name)}</option>`).join("");
    $("mcpTool").onchange = onMcpToolChange;
    onMcpToolChange();
  } catch (e) {
    $("mcpResult").textContent = "加载失败: " + e;
  }
}

function onMcpToolChange() {
  const t = (S.mcpTools || [])[Number($("mcpTool").value)];
  const props = Object.keys(t?.schema?.properties || {});
  $("mcpArgs").value = JSON.stringify(
    Object.fromEntries(props.map(p => [p, ""])),
    null,
    1,
  );
}

export async function runMcpTool() {
  const t = (S.mcpTools || [])[Number($("mcpTool").value)];
  if (!t) {
    $("mcpResult").textContent = "请先选择工具";
    return;
  }
  let args;
  try {
    args = JSON.parse($("mcpArgs").value || "{}");
  } catch (e) {
    $("mcpResult").textContent = "参数 JSON 解析失败: " + e;
    return;
  }
  $("mcpResult").textContent = "调用中…";
  try {
    const d = await (await fetch("/api/mcp/call", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tool: t.name, args }),
    })).json();
    $("mcpResult").textContent = d.ok ? d.result : ("错误: " + d.error);
  } catch (e) {
    $("mcpResult").textContent = "请求失败: " + e;
  }
}

/* ---------------- 实时解说字幕条（rAF 去同步回流） ---------------- */

export function narrate(ev, quiet) {
  if (quiet) return;
  const tpl = NARRATE[ev.type];
  if (!tpl) return;
  let text;
  try { text = tpl(ev.detail || {}, ev); } catch (_) { text = ev.title; }
  $("narrText").textContent = text;
  const bar = $("narration");
  bar.classList.remove("pop");
  if (narrRaf) cancelAnimationFrame(narrRaf);
  narrRaf = requestAnimationFrame(() => {
    narrRaf = 0;
    bar.classList.add("pop");
  });
}

/* ---------------- 运行总结 / 验收评分 ---------------- */

export function rate(stars) {
  S.rateStars = stars;
  $("rateUp").classList.toggle("on", stars === 1);
  $("rateDown").classList.toggle("on", stars === -1);
}

export async function submitRate() {
  if (!S.runId || !S.rateStars) {
    $("rateNote").placeholder = "先点 👍 或 👎 再提交";
    return;
  }
  const note = $("rateNote").value || "";
  await fetch(`/api/runs/${encodeURIComponent(S.runId)}/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ stars: S.rateStars, note }),
  });
  $("rateNote").value = "";
  $("rateNote").placeholder = "✓ 已记录到 runs/feedback（历史运行列表可见）";
}

export function showFinal(text, reason, health, insights, mechs) {
  $("final").style.display = "block";
  $("finalText").textContent = text + (reason && reason !== "finished" ? `\n\n（结束原因: ${reason}）` : "");

  const fi = $("finalInsights");
  if (insights?.length) {
    fi.style.display = "block";
    fi.innerHTML = `<div class="lbl" style="color:var(--faint);font-size:11px;margin-bottom:4px">本次运行要点（引擎自动提炼）</div>` +
      insights.map(i => `<div class="ins"><span>${esc(i.icon)}</span>${esc(i.text)}</div>`).join("") +
      (mechs && Object.keys(mechs).length
        ? `<div class="ctxlegend" style="margin-top:7px"><span style="color:var(--faint)">命中机制：</span>` +
          Object.entries(mechs).filter(([t]) => S.mechanisms?.[t]).map(([t, c]) =>
            `<span class="chip" style="cursor:default" title="${esc(S.mechanisms[t].idea)}">${esc(S.mechanisms[t].name)} ×${esc(c)}</span>`).join("") +
          `</div>`
        : "");
  } else {
    fi.style.display = "none";
  }

  const h = $("finalHealth");
  if (health) {
    h.style.display = "block";
    h.innerHTML = `<span style="color:var(--faint)">体检：</span>` +
      `工具 ${esc(health.tools)} 次 · ${esc(health.turns)} 轮 · 拦截 ${esc(health.denies)} · 压缩 ${esc(health.compactions)} · tok峰值 ${esc(health.tokens_peak)} · ${esc(health.duration_s)}s` +
      `<br><span style="color:var(--teal)">${esc(health.verdict || "")}</span>`;
  } else {
    h.style.display = "none";
  }
  $("rateBox").style.display = "flex";
}

export function hideFinal() {
  $("final").style.display = "none";
  $("rateUp").classList.remove("on");
  $("rateDown").classList.remove("on");
}

/* ---------------- workspace 产物面板 ---------------- */

function wsQuery() {
  return S.runId ? `?run_id=${encodeURIComponent(S.runId)}` : "";
}

export async function loadWorkspace() {
  try {
    const { files } = await (await fetch("/api/workspace" + wsQuery())).json();
    $("wsList").innerHTML = files?.length
      ? files.map(f => `<div data-file="${esc(f.name)}" title="点击查看内容">
          <span>${esc(f.name)}</span><span style="color:var(--faint)">${esc(f.size)}B</span></div>`).join("")
      : `<div class="empty">（空）</div>`;
  } catch (_) {}
}

export async function showWsFile(name) {
  const url = `/api/workspace/file?name=${encodeURIComponent(name)}&run_id=${encodeURIComponent(S.runId || "")}`;
  const d = await (await fetch(url)).json();
  $("dTitle").textContent = `📦 workspace / ${d.name || name}`;
  $("dBody").innerHTML = `<div class="lbl">文件内容</div><pre>${esc(d.content ?? d.error)}</pre>`;
  $("drawer").classList.add("open");
}
