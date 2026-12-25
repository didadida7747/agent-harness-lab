import { VISIBLE_TYPES } from "./constants.js";

export const S = {
  runId: null,
  es: null,
  lanes: {},
  laneOrder: [],
  events: [],
  t0: 0,
  status: "idle",
  lastSeq: 0,
  view: "graph",
  pairs: {},
  wfScheduled: false,
  rateStars: 0,
  mcpTools: [],
  mechanisms: {},
  graph: {
    nodes: {},
    order: [],
    particles: [],
    floats: [],
    ripples: [],
    raf: 0,
    canvas: null,
    ctx: null,
    dpr: 1,
    ro: null,
  },
  spiral: {
    raf: 0,
    canvas: null,
    ctx: null,
    dpr: 1,
    ro: null,
    cacheKey: "",
    cache: null,
  },
  kpi: { calls: 0, denies: 0, compacts: 0, tokPeak: 0 },
  replay: { on: false, timer: null, idx: 0, paused: false, src: [] },
  filters: new Set(),
  meta: {},
  followAbort: null,
  runsReqSeq: 0,
};

export function visible(ev) {
  if (!S.filters.size) return true;
  for (const f of S.filters) {
    if (VISIBLE_TYPES[f]?.has(ev.type)) return true;
  }
  return false;
}

/** 从事件流推导真实 agent 出现顺序（排除虚拟 mcp 节点），四视图与导出共用。 */
export function getAgentOrder() {
  const seen = new Set();
  const order = [];
  for (const ev of S.events) {
    if (!ev.agent || ev.agent === "mcp") continue;
    if (!seen.has(ev.agent)) {
      seen.add(ev.agent);
      order.push(ev.agent);
    }
  }
  return order;
}

export function getAgentCount() {
  return getAgentOrder().length;
}

export function resetEventState() {
  S.lanes = {};
  S.laneOrder = [];
  S.events = [];
  S.t0 = 0;
  S.lastSeq = 0;
  S.pairs = {};
  S.rateStars = 0;
  S.graph.nodes = {};
  S.graph.order = [];
  S.graph.particles = [];
  S.graph.floats = [];
  S.graph.ripples = [];
  S.spiral.cache = null;
  S.spiral.cacheKey = "";
  S.kpi = { calls: 0, denies: 0, compacts: 0, tokPeak: 0 };
}
