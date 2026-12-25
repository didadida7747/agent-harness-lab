import { openSSE } from "./api.js";
import { $, esc, setStatus } from "./dom.js";
import { loadWorkspace, narrate, showFinal } from "./panels.js";
import { S } from "./state.js";

export async function loadRuns() {
  const reqId = ++S.runsReqSeq;
  try {
    const { runs } = await (await fetch("/api/runs")).json();
    if (reqId !== S.runsReqSeq) return; // 丢弃乱序返回
    const sel = $("historySel");
    const prev = sel.value;
    sel.innerHTML = `<option value="">—— 历史运行 ——</option>` +
      (runs || []).map(r =>
        `<option value="${esc(r.run_id)}">${esc(r.ts)} · ${esc(r.scenario_title || r.scenario)} · ${esc(r.mode)}${r.status === "finished" ? " ✓" : " · 进行中"}</option>`).join("");
    if (prev && Array.from(sel.options).some(o => o.value === prev)) {
      sel.value = prev;
    }
    const has = !!sel.value;
    $("btnReplay").disabled = !has;
    $("btnFollow").disabled = !has;
  } catch (_) {}
}

export function createReplayController({
  clearBoard,
  resetBoardDom,
  ensureActiveCanvas,
  handleEvent,
  onLiveDone,
}) {
  function stopReplayTimer() {
    S.replay.on = false;
    if (S.replay.timer) {
      clearTimeout(S.replay.timer);
      S.replay.timer = null;
    }
    S.replay.src = [];
    S.replay.idx = 0;
    S.replay.paused = false;
    $("seek").style.display = "none";
    $("seek").max = "0";
    $("seek").value = "0";
    $("btnPause").disabled = true;
    $("btnPause").textContent = "⏸ 暂停";
  }

  function step() {
    if (!S.replay.on) return;
    if (S.replay.paused) {
      S.replay.timer = setTimeout(step, 200);
      return;
    }
    const src = S.replay.src;
    if (S.replay.idx >= src.length) {
      S.replay.on = false;
      setStatus(S, "done", "回放完毕");
      $("btnPause").disabled = true;
      return;
    }
    const ev = src[S.replay.idx++];
    $("seek").value = String(S.replay.idx);
    handleEvent(ev);
    const delay = Math.min(800, Math.max(60, (ev.dt || 0.15) * 1000)) / Number($("speed").value);
    S.replay.timer = setTimeout(step, delay);
  }

  function replay(events, runId) {
    clearBoard();
    S.runId = runId || null;
    S.replay.on = true;
    S.replay.idx = 0;
    S.replay.paused = false;
    S.replay.src = events || [];
    $("btnPause").textContent = "⏸ 暂停";
    $("seek").style.display = "";
    $("seek").max = String(S.replay.src.length);
    $("seek").value = "0";
    $("btnExport").disabled = !S.replay.src.length;
    setStatus(S, "live", "回放中");
    $("btnPause").disabled = false;
    step();
  }

  async function replaySelected() {
    const id = $("historySel").value;
    if (!id) return;
    const d = await (await fetch(`/api/runs/${encodeURIComponent(id)}`)).json();
    replay(d.events || [], id);
  }

  /** 拖拽进度条：中间帧 quiet=true（避免反复 fetch/reflow 风暴），终点一次性同步总结与字幕。 */
  function seekTo(idx) {
    const src = S.replay.src;
    if (!src.length) return;
    const target = Math.max(0, Math.min(idx, src.length - 1));
    resetBoardDom();
    ensureActiveCanvas();
    S.replay.idx = 0;
    let endEv = null;
    for (let i = 0; i <= target; i++) {
      const ev = src[i];
      handleEvent(ev, { quiet: true, countKpi: true });
      if (ev.type === "run_end") endEv = ev;
      S.replay.idx = i + 1;
    }
    $("seek").value = String(S.replay.idx);
    const lastEv = src[target];
    if (lastEv) {
      narrate(lastEv, false);
      if (S.t0) {
        $("kElapsed").textContent = (lastEv.ts - S.t0).toFixed(1) + "s";
      }
    }
    if (endEv?.detail?.final) {
      showFinal(
        endEv.detail.final,
        endEv.detail.reason,
        endEv.detail.health,
        endEv.detail.insights,
        endEv.detail.mechanisms,
      );
      loadWorkspace();
    }
  }

  function togglePause() {
    S.replay.paused = !S.replay.paused;
    $("btnPause").textContent = S.replay.paused ? "▶ 继续" : "⏸ 暂停";
  }

  async function followSelected() {
    const id = $("historySel").value;
    if (!id) return;
    S.followAbort?.abort();
    const ctrl = new AbortController();
    S.followAbort = ctrl;
    try {
      const st = await fetch(`/api/runs/${encodeURIComponent(id)}/state`, { signal: ctrl.signal });
      if (st.status === 404) {
        const res = await fetch(`/api/runs/${encodeURIComponent(id)}`, { signal: ctrl.signal });
        const d = await res.json();
        if (ctrl.signal.aborted) return;
        replay(d.events || [], id);
        return;
      }
      if (ctrl.signal.aborted) return;
      stopReplayTimer();
      resetBoardDom();
      ensureActiveCanvas();
      S.runId = id;
      setStatus(S, "live", "跟随直播 · " + id);
      $("btnStop").disabled = false;
      $("btnStart").disabled = true;
      openSSE(id, {
        onEvent: ev => handleEvent(ev),
        onDone: onLiveDone,
        onError: onLiveDone,
      });
    } catch (e) {
      if (e.name !== "AbortError") {
        setStatus(S, "idle", "跟随失败");
      }
    }
  }

  return {
    stopReplayTimer,
    replay,
    replaySelected,
    seekTo,
    togglePause,
    followSelected,
  };
}
