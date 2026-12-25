export const $ = id => document.getElementById(id);

const ESC_MAP = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};

export const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ESC_MAP[c]);

let audioCtx = null;

/** 复用单一 AudioContext 播放审批提示音，避免每次弹窗泄漏新的音频上下文。 */
export function ding() {
  try {
    const Ctor = window.AudioContext || window.webkitAudioContext;
    if (!Ctor) return;
    if (!audioCtx || audioCtx.state === "closed") {
      audioCtx = new Ctor();
    }
    if (audioCtx.state === "suspended") {
      audioCtx.resume().catch(() => {});
    }
    const o = audioCtx.createOscillator();
    const g = audioCtx.createGain();
    o.connect(g);
    g.connect(audioCtx.destination);
    o.frequency.value = 880;
    o.type = "sine";
    g.gain.setValueAtTime(0.08, audioCtx.currentTime);
    g.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + 0.35);
    o.start();
    o.stop(audioCtx.currentTime + 0.4);
  } catch (_) {}
}

export function setStatus(state, cls, text) {
  $("statusDot").className = "dot " + cls;
  $("statusText").textContent = text;
  state.status = cls;
}
