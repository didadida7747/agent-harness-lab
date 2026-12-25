import { S } from "./state.js";

export async function fetchJson(url, options = {}) {
  const res = await fetch(url, options);
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.error || `HTTP ${res.status}`);
  }
  return data;
}

export function closeSSE() {
  if (S.es) {
    S.es.close();
    S.es = null;
  }
}

export function openSSE(runId, { onEvent, onDone, onError }) {
  closeSSE();
  const es = new EventSource(`/api/runs/${encodeURIComponent(runId)}/events`);
  S.es = es;
  let finished = false;

  es.onmessage = e => {
    try {
      const ev = JSON.parse(e.data);
      onEvent(ev);
    } catch (_) {}
  };

  es.addEventListener("done", () => {
    finished = true;
    closeSSE();
    onDone?.();
  });

  es.onerror = () => {
    // 若服务端已断开且浏览器标记 CLOSED（如 404/服务停止），立即退出“直播中”避免界面卡死
    if (!finished && es.readyState === EventSource.CLOSED) {
      closeSSE();
      onError?.();
    }
  };
  return es;
}
