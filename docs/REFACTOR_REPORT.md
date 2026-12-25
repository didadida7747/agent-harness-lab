---
title: agent-harness-lab 深度架构审计与重构报告
aliases:
  - Refactor Report
  - 架构重构与性能优化报告
tags:
  - engineering/refactoring
  - agent/harness
  - architecture/audit
  - interview/case-study
created: 2026-12-25
updated: 2026-12-25
status: completed
---

# agent-harness-lab 深度架构审计、重构与性能优化报告

> [!abstract] 核心结论
> 在严格坚守 **「纯 Python 标准库 + 零第三方依赖 + 零前端构建链 + 零功能膨胀」** 四条红线的前提下，本次重构将早期弱模型拼凑的“能跑大泥球”升级为**分层清晰、线程安全、安全边界严密、全量零资源警告、任意陌生机器开箱即用**的开源工程范本：
> - **前端解耦**：`1,735` 行单文件巨兽 `web/index.html` 拆分为 `103` 行纯 HTML 壳 + `web/styles.css`（`235` 行）+ `web/js/` 下 **13 个高内聚原生 ESM 模块**，消除螺旋点击崩溃、筛选芯片误伤、Canvas 高 DPI 抖动、XSS 注入面与回放拖拽风暴。
> - **后端加固**：根治子代理 ID 并发竞态、MCP JSON-RPC 并发写交错、权限白名单复合命令绕过、`Orchestrator` 文件/子进程泄漏与 Windows `ntpath.realpath()` 并发 `\\?\` 前缀误判。
> - **开箱零硬编码**：彻底清除源码与公开文档中的全部本机绝对路径硬编码，内置覆盖 7 篇精读与 17 个机制锚点的 `sample_library/` 并补齐 MIT `LICENSE`。
> - **铁血验收**：回归测试从 `58` 扩至 **`73/73` 全绿**（`python -W error::ResourceWarning` 下 **0 警告、0 线程报错**）；CLI 三场景开箱退出码 `A=0 B=0 C=0`；实机浏览器全量回归 **0 Console 报错、0 个 404**。

---

## 一、重构前后架构对比

### 1.1 系统分层演进图

```mermaid
flowchart LR
  subgraph BEFORE["重构前 · 弱模型拼凑态"]
    direction TB
    B_HTML["web/index.html (1735行单文件)\nHTML + CSS + 4渲染器 + 状态机 + 回放 + XSS内联onclick"]
    B_SRV["server/app.py\nRUNS无锁读 · SSE吞错僵死 · run_id未校验 · 仅托管index.html"]
    B_ENG["engine/\n_children无锁竞态 · stdin无锁交错 · 复合命令绕过 · 无try/finally回收"]
    B_PATH["scenarios.py / mcp\n硬编码私人E盘绝对路径 · 缺LICENSE · 文档用例数52/55漂移"]
    B_HTML --> B_SRV --> B_ENG --> B_PATH
  end

  subgraph AFTER["重构后 · 分层工程态 (仍保持零依赖/零构建)"]
    direction TB
    A_WEB["web/ (原生 ESM 模块化)\nindex.html(103L) + styles.css + js/(state,api,panels,replay,export)\n+ views/(canvas-utils,graph,spiral,lanes,waterfall)"]
    A_SRV["server/app.py (加固服务端)\n防穿越静态路由 · 全端点run_id白名单 · RUNS锁+淘汰\nHTTP/1.1 SSE规范收尾 · 400输入校验 · MCP探针自愈"]
    A_ENG["engine/ (线程安全内核)\n原子子代理分配 · 写锁JSON-RPC · 统一安全管道\n复合命令封堵 · close()/with资源闭环 · 零ResourceWarning"]
    A_PORT["开箱即用资产\nsample_library/(7篇精读/17锚点) + resolve_library_root()\n+ MIT LICENSE + 73全绿回归用例"]
    A_WEB --> A_SRV --> A_ENG --> A_PORT
  end

  BEFORE ==>|"外科手术式分层重构"| AFTER
```

### 1.2 核心指标对比表

| 维度 | 重构前 | 重构后 | 关键提升 |
| :--- | :--- | :--- | :--- |
| 前端入口 `web/index.html` | `1,735` 行巨型单文件 | **`103` 行**纯语义 HTML 壳 | 零内联 CSS/JS、零内联 `onclick` |
| 前端代码组织 | 1 个全局 `<script>` | `styles.css` + **13 个原生 ESM 模块** | 零构建链，四视图与面板彻底解耦 |
| 静态文件路由安全 | 仅硬编码 `/` 与 `/index.html` | `resolve_static_file()` 严格白名单 + `is_relative_to` | 封堵 `..` / `%2e%2e` / `\` / 隐藏文件穿越 |
| 并发与锁边界 | 6 处高危共享状态无锁读写 | `RUNS_LOCK` / `_state_lock` / `_write_lock` / `RLock` | 消除重复 `sub1`、JSON-RPC 写交错、字典遍历崩溃 |
| 安全边界 | Bash 白名单可被 `&&`/`;`/`|` 绕过 | 复合运算符拦截 + 大小写/空白归一化 + 路径规范化 | 封堵白名单注入、`./ideas.md` 绕过与 `run_id` 穿越 |
| 资源与 `ResourceWarning` | `Orchestrator` 缺 `try/finally`，测试爆 `WinError 10038` | `close()` + `__enter__/__exit__` + 先解绑再关文件 | `-W error::ResourceWarning` **0 警告、0 线程栈** |
| 开箱可用性 | 硬编码私人 `E:\` 路径，无 `LICENSE` | 内置 `sample_library/` + `resolve_library_root()` + MIT | 任意陌生机器 `engine_cli --scenario B` 直接跑通 |
| 自动化回归测试 | `58` 用例（文档漂移为 `52`/`55`） | **`73` 用例**（原 58 + 新补 15 项加固用例） | 文档口径全仓同步，覆盖并发/安全/路由/开箱 |

---

## 二、揪出的核心隐患与根治方案

### 2.1 并发安全与生命周期缺陷（后端引擎 & 服务端）

> [!danger] 面试高亮：并发竞态与 Windows CPython 底层坑
> 以下缺陷在单线程 Mock 脚本下完全隐身，只有在并发子代理、高频刷新或真实 HTTP/1.1 断开场景下才会集中爆发。

| 严重度 | 模块与定位 | 原始缺陷（坏味道） | 根治方案 |
| :--- | :--- | :--- | :--- |
| 🔴 高 | `engine/orchestrator.py` | `_children += 1` 与 `_parents[child_id]` 无锁操作，并行 `spawn_agent` 可能撞出重复 `sub1` | 新增 `_state_lock` 原子分配子代理 ID、父子拓扑与 `status` 属性 |
| 🔴 高 | `engine/mcp_client.py` | `_send()`/`_notify()` 写 `proc.stdin` 无锁；`_read_loop()` 读改 `holder` 列表无锁；握手失败泄漏子进程 | 独立 `_write_lock` 串行化 JSON-RPC 帧写入；`_lock` 保护结构化 waiter；`start()` 失败自动 `stop()`；支持 `with` 管理 |
| 🔴 高 | `engine/orchestrator.py` + `events.py` | `_run()` 缺少 `try/finally`；`_rec` 关闭前未从 `EventBus._recorders` 解绑，晚到事件触发 `ValueError: closed file` | 新增 `EventBus.detach_recorder()` 与 `Orchestrator.close()`，`_run()` 的 `finally` 保证先解绑再关句柄并回收 MCP |
| 🔴 高 | `engine/tools.py` | `_registry` 与 `_read_before_write` 跨并发子代理无锁；**Windows 并发 `mkdir` 时 `ntpath.realpath()` 偶发保留 `\\?\` 扩展前缀导致沙箱误判越界** | 增加 `threading.RLock`；新增 `_strip_win_extended_prefix()` 剥离 `\\?\` 与 `\\?\UNC\` 后做 `normcase` 归属校验 |
| 🔴 高 | `engine/agent.py` | `_exec_spawns` 发出的 `tool_call` 用递增 `call_id`，`tool_result` 却错用循环下标 `i`；单个子代理异常会孤立同批其他 `tool_call` | 抽取统一安全管道 `_authorize_tool()`；按原始递增 `call_id` 配对回传；`ThreadPoolExecutor` 单任务异常隔离 |
| 🟠 中 | `engine/permissions.py` | `ApprovalQueue.deny_all()` 在锁外改写 `decision`/`note`，与 `resolve()` 存在 TOCTOU 二次覆写竞态 | 锁内一次性决策门禁（`decision is not None` 即拒绝覆写），锁外触发 `Event.set()` |
| 🟠 中 | `server/app.py` | `RUNS` 仅写加锁、读全部无锁（迭代触发 `RuntimeError`）；SSE 裸 `except Exception` 吞错并卡死 6s+，HTTP/1.1 未设 `self.close_connection = True`；`_MCP_PROBE` 死后不自愈 | 全路径经 `_get_run`/`_snapshot_live_runs` 加锁并限容淘汰；SSE 仅捕获 `queue.Empty` + 0.5s 极速收尾 + 显式关连接；探针 `is_alive()` 自动重建 |
| 🟠 中 | `smoke_real_api.py` & `engine_cli.py` | `smoke_real_api.py` 漏掉 `import os` 启动即 `NameError`；`engine_cli.py` 轮询每秒新建 20 个 `threading.Event` 且异常结束也退出 0 | 补全 `import os` 并改用 `bus.subscribe()` 队列消费；`cli_approval` 响应结束事件与 `EOFError`；按 `run_end.reason` 返回准确退出码 |
| 🟡 低 | `tests/test_engine.py` | `TestOpenAIErrorSurface` 利用 `addCleanup`（LIFO）先 `server_close()` 再 `shutdown()`，导致后台线程必报 `OSError: [WinError 10038]` | 反转注册顺序（`server_close` → `t.join` → `shutdown`）并补齐全部假服务器线程 `join()` |

---

### 2.2 安全边界与输入校验加固

> [!warning] 规则引擎不能“防君子不防小人”
> 早期版本对命令白名单、路径规范化与 HTTP 参数均存在明显绕过面，本次全部封堵并写入 `tests/test_refactor_hardening.py` 钉死。

1. **Bash 白名单复合命令绕过（`engine/permissions.py`）**
   - **隐患**：词级匹配仅校验 `tokens[0]`，导致 `python calc.py && whoami`、`ls; id`、`echo x | cat`、`cat a > b` 直接命中 `allow`。同时 `DENY_PATTERNS` 区分大小写与制表符，`RM\t-RF /` 可绕过。
   - **修复**：`deny` 规则先做小写与空白折叠双匹配；`allow` 白名单前置 `_has_shell_chaining()` 检测，凡含 `&&`、`||`、`;`、`|`、`` ` ``、`$(`、`>`、`<`、换行符一律退出白名单，强制回落至模式判定（`default` 必须人工确认）。同步修正未知模式误报 `"未知工具"` 的文案 bug。
2. **PreToolUse 钩子路径变形绕过（`engine/hooks.py`）**
   - **隐患**：`protect_ideas_md` 直接比对 `path == "ideas.md"`，传入 `./ideas.md` 或 `.\ideas.md` 即可绕过；`precompact_pin_decisions` 未过滤 `None` 导致 `sorted(pin)` 抛 `TypeError`；`run_post_tool_use` 漏传 `agent`。
   - **修复**：统一 `Path(...).as_posix().lstrip("./")` 规范化；过滤 `None`；补传 `agent`；抽取共享 `_run_gate_hooks()` 消除 5 处重复循环并隔离钩子异常。
3. **Web 路由与路径穿越防线（`server/app.py` & `mcp/library_server.py`）**
   - **隐患**：`/api/runs/<id>` 与 `_ws_dir()` 未校验 `run_id`，`\` 与 `..` 可越界探测；`_api_feedback` 正则 `[\w\-.]+` 允许 `.` / `..`；`_body()` 吞掉非法 JSON 静默返回 `{}` 且无请求体上限。
   - **修复**：全端点强制校验 `^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$` 与精确路由段数；静态文件与 workspace 文件双重校验 `resolve().is_relative_to(...)`；请求体限 `1 MiB` 且非法 JSON/非法参数统一返回 HTTP `400`；`mcp/library_server.py` 改用 `is_relative_to` 并返回标准 JSON-RPC `-32700`/`-32600` 错误。

---

### 2.3 前端零构建原生 ESM 模块化与性能修复

> [!tip] 为什么坚持“零构建链原生 ESM”？
> 现代浏览器原生支持 `<script type="module">`，只需在 `server/app.py` 提供 `text/javascript; charset=utf-8` 静态路由，即可获得**严格模式、显式依赖图、无全局污染**的工程化拆分，完全不需要引入 Node / Vite / npm 破坏项目“零依赖”卖点。

#### 模块拆分结构

```text
web/
├── index.html                  (103L) 纯语义 HTML 壳（零内联样式/脚本/onclick）
├── styles.css                  (235L) 主题令牌与四视图/面板样式（清理死样式）
└── js/
    ├── constants.js            ( 77L) ICONS / SUBTITLES / LEVELS / NARRATE 常量契约
    ├── dom.js                  ( 38L) $ / esc(含单引号) / 单例 AudioContext ding()
    ├── state.js                ( 84L) 统一状态存储 S 与事件推导 getAgentOrder()
    ├── api.js                  ( 39L) fetchJson 与健壮 SSE 断连收口封装
    ├── panels.js               (284L) 审批台(事件委托)/详情抽屉/MCP台/产物/字幕/评分
    ├── replay.js               (166L) 历史列表防乱序/静默 seekTo/可取消 followSelected
    ├── export.js               ( 76L) 跨四视图通用的 Markdown 轨迹导出
    ├── main.js                 (377L) 启动编排/事件分发/四视图循环快捷键/可见性暂停
    └── views/
        ├── canvas-utils.js     ( 48L) 取整 HiDPI 缩放 + ResizeObserver + 网格绘制
        ├── graph.js            (426L) 动效星图渲染器（修复 ctx.font 与 agent 计数）
        ├── spiral.js           (242L) 螺旋时间轴渲染器（修复点击崩溃与高度缓存键）
        ├── lanes.js            (101L) 纵向泳道渲染器（修复筛选芯片误伤）
        └── waterfall.js        (106L) 横向瀑布渲染器（O(N) 分组 + 事件委托）
```

#### 修复的 10 类前端硬伤

| 类别 | 原始缺陷 | 根治方案 |
| :--- | :--- | :--- |
| **功能崩溃** | 螺旋视图点击遍历不存在的 `t.pts`，每次点击必抛 `TypeError` | 改为遍历 `a.dots` 命中测试，实机点击打开详情抽屉零报错 |
| **交互错乱** | `buildFilters()` 选择器 `.chip` 误伤 `.subbar .chip[data-view]`，点筛选丢失视图高亮；`v` 键仅切两视图 | 严格限定 `#filters .chip` 作用域，筛选联动泳道/瀑布/螺旋；`v` 键循环四视图 |
| **导出空洞** | `exportMd()` 遍历 `S.laneOrder`，未切过泳道视图时导出空时间线 | 统一由 `S.events` 推导 `getAgentOrder()`，任意视图导出均完整 |
| **Canvas 渲染** | 无 `ResizeObserver`；忽略高度变化且未取整导致小数 DPR 抖动；`ctx.font` 用 `var(--mono)` 失效；切后台仍 60fps 空转 | `canvas-utils.js` 统一 `Math.round(w*dpr)` 宽高校验 + `ResizeObserver` + `CANVAS_MONO_FONT` + `document.hidden` 自动休眠 |
| **性能与回流** | 瀑布图嵌套 `.filter()` 为 $O(N \times A)$ 且逐 span 绑监听；字幕 `void bar.offsetWidth` 每事件触发同步回流；`seekTo()` 拖拽逐帧触发网络请求 | 瀑布图单趟 $O(N)$ 分组 + 单一事件委托；字幕改用 `requestAnimationFrame`；`seekTo()` 中间帧静默重建，终点一次性同步 |
| **资源泄漏** | 每次审批新建未关闭的 `AudioContext`；`clearBoard()` 未复位按钮态；`followSelected()` 存在竞态 | 单例复用 `AudioContext`；`clearBoard()` 完整复位按钮与计时器；`AbortController` + 序号防乱序 |
| **XSS 防护** | `esc()` 未转义单引号 `'`；审批与机制按钮使用内联 `onclick="..."` 字符串拼接；多处 `innerHTML` 未转义 | `esc()` 补齐 `&#39;`；全站零内联 `onclick`，改用 `data-*` 事件委托 + 全字段转义 |

---

## 三、开箱可用性与工程卫生治理

- **彻底清理本机绝对路径硬编码**：
  - `scenarios.py` 新增 `resolve_library_root()`（优先级：`显式参数 > AGENT_LAB_LIBRARY_ROOT > 内置 sample_library/`）；
  - `mcp/library_server.py` 同步回退至 `sample_library/`；
  - 新建 `sample_library/01_ClaudeCode_Harness精读/` 全部 7 篇精读摘要，覆盖 `MECHANISM_MAP` 全部 17 个事件锚点，并补齐 `llm_request` 的动手练习；
  - 清理 `README.md`、`EXPERIENCE.md`、`docs/RETROSPECTIVE.md`、`engine/mechanisms.py` 中的私人盘符路径。
- **开源协议与文档口径同步**：
  - 根目录新增标准 MIT `LICENSE`；
  - 修正 `README.md`、`EXPERIENCE.md`、`docs/DEMO.md`、`docs/AUDIT_PROMPTS.md` 中漂移的 `52`/`55` 用例数至最新实测 `73` 用例，并同步更新目录树。

---

## 四、铁血回归验收证据

> [!important] 全链路实测 100% 通过
> 所有验证均在清理 `AGENT_LAB_LIBRARY_ROOT`（纯陌生机器视角）条件下执行。

| 验收项 | 执行命令 / 路径 | 实测结果 |
| :--- | :--- | :--- |
| **全量单元测试 + 零资源警告** | `python -W error::ResourceWarning -m unittest discover -s tests -v` | **`73/73 OK`**（耗时 `6.06s`，**0 `ResourceWarning`**、**0 `WinError 10038`**） |
| **CLI 场景 A / B / C 开箱实跑** | `engine_cli.py --scenario A/B/C --quiet`（未设私人路径环境变量） | **`EXIT_CODES: A=0 B=0 C=0`**；场景 B 成功挂载 `sample_library/` 完成双子代理调研 |
| **Web 静态资源与 ESM 加载** | 临时启动 `server/app.py 8766 --no-open`，实机浏览器访问 | **19/19 首屏资源 HTTP 200**，**0 个 404**，**0 Console 报错** |
| **四视图与交互面板全量回归** | 实机执行场景 B 慢速演示 + 切换星图/螺旋(点击圆点)/泳道(筛选+读原文)/瀑布 + 场景 A `default` 审批 + MCP 台调用 + 历史回放拖拽 | **全部 PASS**；螺旋圆点点击打开 `#14` 详情无报错；筛选保持泳道高亮；视觉与 `docs/images/` 完全一致 |
| **本机路径残留扫描** | 正则扫描全仓源码与公开文档（排除 `.gitignore` 的 `runs/`） | **0 处源码/公开文档残留** |
| **临时进程清理** | `Get-NetTCPConnection -LocalPort 8766` | `PORT_8766_OPEN=False`（临时服务已彻底关闭） |

---

> [!note]- 面试复盘话术：如何系统重构与治理 AI 生成代码？
> 1. **先建契约防线，再动架构手术**：先运行基线测试并锁定不变量（17 种事件契约、机制地图双向校验、前端常量契约、`ResourceWarning` 升级为错误），确保每一刀重构都有客观红绿灯。
> 2. **专抓“Mock 全绿但真跑必炸”的并发与安全盲区**：弱模型拼凑代码最容易在锁边界（无锁递增/无锁写管道）、输入边界（复合命令绕过、路径变形、非法 JSON）、资源释放（缺 `try/finally`、LIFO 清理顺序）上埋雷——必须针对性补写多线程并发与负向安全用例（本次新增的并发测试甚至直接抓出 Windows `ntpath.realpath()` 的 `\\?\` 并发坑）。
> 3. **克制技术栈膨胀，用平台原生能力解耦**：拆解 1735 行前端巨文件时不盲目引入 React/Vite，而是用浏览器原生 ESM + 服务端安全静态路由，既守住“零依赖零构建”核心卖点，又实现与现代工程同等的可维护性。
