<p align="center">
  <img src="docs/images/banner.jpg" alt="Agent Harness Lab Banner" width="100%" />
</p>

<h1 align="center">Agent Harness Lab · Agent 引擎可视化实验室</h1>

<p align="center">
  <b>把 Claude Code 级多智能体运行时做成「打开引擎盖看得见」的透明实验室</b><br/>
  纯 Python 标准库 · 零第三方依赖 · 零前端构建（13 模块原生 ESM）· 17 种事件契约 · 4 视图实时渲染 · 原生 MCP 协议 · 73/73 测试全绿
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/Dependencies-0%20External-22c55e" alt="Zero External Dependencies" />
  <img src="https://img.shields.io/badge/Tests-73%2F73%20Passing-10b981" alt="73/73 Tests Passing" />
  <img src="https://img.shields.io/badge/MCP-JSON--RPC%202.0-8b5cf6" alt="MCP JSON-RPC 2.0" />
  <img src="https://img.shields.io/badge/Views-Star%20%7C%20Spiral%20%7C%20Lanes%20%7C%20Waterfall-38bdf8" alt="4 Views" />
</p>

> 前身是 417 行的 `toy_agent_harness.py`（教学版迷你 harness），本实验室把它升级为**多智能体引擎 + Web 实时执行轨迹直播 + 事件流回放 + 真实 MCP 协议接入**（内置脱敏示例语料 `sample_library/`，任意机器 `git clone` 即刻跑通全部三场景）。
>
> - **深度架构审计与重构报告**：[docs/REFACTOR_REPORT.md](docs/REFACTOR_REPORT.md)（73/73 全绿 · `-W error::ResourceWarning` 零告警）
> - **复盘与方法论**：[EXPERIENCE.md](EXPERIENCE.md) ｜ **15 分钟面试演示讲稿**：[docs/DEMO.md](docs/DEMO.md) ｜ **外部审计提示词框架**：[docs/AUDIT_PROMPTS.md](docs/AUDIT_PROMPTS.md) ｜ **协作复盘**：[docs/RETROSPECTIVE.md](docs/RETROSPECTIVE.md)

### ⚡ 30 秒零依赖上手

```bash
python engine_cli.py --scenario B        # 30 秒看懂多代理并行 + 原生 MCP 握手（终端 trace）
python server/app.py 8766                # 或者：启动 Web 观测台（http://127.0.0.1:8766）
python -W error::ResourceWarning -m unittest discover -s tests -v   # 73/73 回归与零资源泄漏验证
```

### 📸 四视图实机一览（同一条 JSON 事件流的四种渲染器）

| 🌌 动效星图（主/子代理拓扑 + Token 进度环 + MCP 节点） | 🌀 螺旋时间轴（角度=主循环轮次 · 卫星=并行子代理） |
| :---: | :---: |
| ![动效星图](docs/images/view-graph.png) | ![螺旋时间轴](docs/images/view-spiral.png) |
| **🧱 多泳道时间线（事件卡片流 + 钩子拦截 + 要点提炼）** | **📈 瀑布图（Langfuse 风 Span 耗时轴 + 并发对比）** |
| ![泳道视图](docs/images/view-lanes.png) | ![瀑布图视图](docs/images/view-waterfall.png) |

---

## 〇、他山之石（本项目的功能致敬清单）

调研了主流 agent 可观测性/可视化项目，把它们的招牌设计吸收进了本引擎：

| 来源项目 | 它的招牌 | 本引擎的落地 |
|---|---|---|
| [Langfuse](https://langfuse.com/docs/tracing)（trace timeline） | 嵌套 span 瀑布图：一条时间轴上看清谁在何时占了多久 | **瀑布图视图**：泳道/瀑布双视图切换（快捷键 `v`），工具调用 = 紫 span 条（含耗时），模型提议 = 蓝细线，拦截 = 红点，子代理生命周期 = 青色半透明区段 |
| [OpenHands](https://docs.openhands.dev/overview/introduction)（event stream 架构） | action → observation 严格成对的事件流渲染 | **配对渲染**：结果卡缩进挂在调用卡下，点击任一方高亮+滚动到对方 |
| [MCP Inspector](https://github.com/modelcontextprotocol/inspector)（官方 MCP 调试器） | 绕过 agent 直接连接 MCP server、浏览并试调工具 | **🧪 MCP 工具台**：面板直连资料库 MCP server，选工具、填 JSON 参数、直接调用看结果（走真实 initialize → tools/call 握手） |
| [LangGraph Studio](https://www.langchain.com/langgraph-studio)（interrupt + 状态检查） | human-in-the-loop 打断/恢复 + 逐步检查图状态 | **审批台**（default 模式的 interrupt 式人工门）+ **上下文组成条**（点开上下文计量卡：system/user/assistant/tool 各占多少 token 一目了然） |
| [Langfuse score](https://langfuse.com/docs/scores)（人工标注） | 轨迹之上叠加人工评分/备注，作为评估依据 | **运行验收**：收工后 👍/👎 + 备注落盘 `runs/feedback/`，历史列表可见——对接 ai-collab-kit「归档前验收」口径 |
| [AgentOps](https://github.com/AgentOps-AI/agentops)（session 指标） | 每次 session 的调用数/错误数/时长汇总 | **KPI 条**：agents / events / 工具调用 / 拦截 / 压缩 / tok 峰值 / 耗时，实时跳动 |

另有两条只借鉴思想未照搬实现：OpenTelemetry GenAI 语义约定（事件字段的命名自解释）、
ag-ui 协议（agent↔前端事件分型的思路——本引擎 17 种事件类型即同一思路的最小实现）。

---

## 一、这东西是什么

一个"打开引擎盖"的 Agent 运行时。你在 Web UI 上能实时看到：

| 你看到的 | 引擎里实际发生的（对应 Claude Code 机制） |
|---|---|
| 🌌 动效星图（默认视图） | agent 是会呼吸的星图节点（出生动画、token 进度环、辉光）；工具调用是飞出的粒子、结果是飞回的光点、拒绝是红色冲击波、子代理结论是飞回主线的青色光点——同一事件流的 canvas 渲染 |
| 🌀 螺旋时间轴 | 把**主循环的轮次**编码为角度（一圈 = 一轮）、时间编码为半径——循环结构一眼可见；子代理是按各自节奏旋转的卫星小螺旋，虚线挂接主线；雷达扫掠经过时事件点提亮。四视图中唯一展示"循环结构"的渲染器 |
| 💬 实时解说字幕 | 底部字幕条把每个事件翻译成人话（"🛡️ 拦截 rm -rf！理由已回填，模型会换路"）——非技术观众也能看懂正在发生什么 |
| 📝 要点自动提炼 | 收工时引擎从事件流提炼最多 6 条复盘要点（拦截/钩子/修复闭环/并行/MCP/上下文）+ 机制命中统计 chips——看完一场 run 一定带得走东西 |
| 每条泳道 = 一个 agent | 主代理 / 子代理，各自独立的上下文与账本 |
| 🧠 模型提议卡片 | 主循环里的 `llm.chat()`——模型只有提议权，harness 掌握执行权 |
| 🛡️ 权限门判定 | 执行前的一个函数：deny 规则 → allow 规则 → 按模式处理 |
| ⏸️ 底部审批台 | `default` 模式下未命中白名单的操作挂起等人工批准（批准/拒绝 + 备注回填给模型） |
| 🪝 钩子裁决卡片 | PreToolUse / PostToolUse / Stop / SubagentStop / PreCompact 生命周期钩子，deny 的 reason 注入对话把 agent 弹回循环；场景C 收工前真跑一遍 calc.py（测试门禁） |
| ⏳ 等待模型指示 | `llm_request` 事件：API 模式长等待时泳道头部亮起 ⏳，不再黑等 |
| 🗜️ 微压缩卡片 | 上下文预算触顶后，旧工具结果 → 占位符（PreCompact 钩子可钉住"权限拒绝"教训不压缩）；点开计量卡可看上下文按 role 的组成 |
| 🚀 多泳道并行 | `spawn_agent`（Task 工具）派发子代理：独立上下文、只读工具集、并行执行、结论回流 |
| 🔌 MCP 挂载卡片 | 引擎作为 MCP 客户端，与子进程 MCP Server 走真实 JSON-RPC 握手，把资料库变成可检索工具 |
| 📈 瀑布图视图 | 泳道/瀑布双视图：横向时间轴上工具 span、模型提议、拦截点一目了然 |
| 📖 机制解读 | 点开任意事件卡片：这个机制为什么存在（设计思想）→ 本项目哪行代码实现 → 一键读精读原文命中段落——**可视化界面即精读库的交互式索引** |
| ⏮ 上下文时间旅行 | 点开上下文计量卡：模型这一轮实际吞进的消息序列逐条展示（含被压缩成 🗜 占位符的老结果） |
| 📐 diff 与产物 | write_file 行级差异（详情抽屉）、workspace 产物面板（点开看文件内容） |
| 🩺 运行体检 | 收尾自动统计：工具数/轮次/拦截/压缩/tok 峰值/耗时 + 一句结论，写进 run_end 与录像索引 |
| ⬇ 轨迹报告 | 一键导出 Markdown（时间线 + 变更文件统计 + 最终回答）；收工后 👍/👎 验收落盘 |

每次运行自动录制为 `runs/run_*.jsonl`——**回放器**可以按事件间隔的节奏重放整场执行。

### toy harness → lab 对照表（从 417 行到现在的概念迁移）

读研习库 `06_代码实验室` 的 toy_agent_harness.py 时，本实验室是它的"毕业续作"——toy 的每个概念在这里的位置：

| toy_agent_harness.py | agent-harness-lab | 升级了什么 |
|---|---|---|
| `Harness.run()` 主循环 | `engine/agent.py` `Agent.run` | 主/子代理递归复用同一内核；Stop 钩子门禁 |
| `TOOLS` 字典 + `TOOL_PARAMS` | `engine/tools.py` `ToolBox` | 工具风险分级、MCP 工具同台注册、per-run 沙箱 |
| `permission_gate()` 函数 | `engine/permissions.py` | deny→allow→confirm 三段判定 + 人工审批队列（Web 弹窗） |
| `_maybe_compact()` 微压缩 | `engine/context.py` `ContextLedger` | token 计量事件化 + PreCompact 钩子钉住教训 |
| `MockLLM` 手写策略 | `engine/llm.py` 三个剧本策略 | 三场景编排（含自主修复闭环）；API 模式零改动互换 |
| `print()` trace | `engine/events.py` 事件总线 | 一条流五种渲染：CLI / 星图动画 / 螺旋时间轴 / 泳道 / 瀑布 + JSONL 录像回放 |
| （无） | `engine/hooks.py` · `mcp/` · `engine/mechanisms.py` | 新增：生命周期钩子、真实 MCP 协议、机制地图 |

## 二、30 秒上手

```bash
cd agent-harness-lab

# 方式 1：终端 trace（无需浏览器）
python engine_cli.py                      # 场景A：巡检报告（权限门+护栏+钩子）
python engine_cli.py --scenario B         # 场景B：MCP 资料库调研 + 双子代理并行（开箱内置 sample_library/）
python engine_cli.py --scenario C         # 场景C：自主修复循环 + 测试门禁
python engine_cli.py --compact-demo       # 调低预算，看上下文微压缩触发
python engine_cli.py --mode default       # 命令行里回答 y/N 体验人工审批

# 方式 2：Web 直播（推荐，面试演示用这个）
python server/app.py 8766                 # 启动后自动打开浏览器（加 --no-open 禁用自动打开）
# 浏览器打开 http://127.0.0.1:8766
#   - 勾选「慢速演示」→ 人眼可跟的事件节奏
#   - 场景B → 三条泳道并行 + MCP 挂载；「瀑布」视图看时间轴 span
#   - default 模式 → 底部弹出审批台，点批准/拒绝
#   - 🧪 MCP 台 → 绕过 agent 直接试调资料库 MCP 工具
#   - 跑完 → 👍/👎 验收 → 历史运行下拉框 → 回放（可调速、可拖进度条）
#   - 快捷键：v=四视图循环切换  space=回放暂停  ←/→=回放步进  1/2/3=倍速

# 方式 3：回归测试（73 个用例，纯标准库 unittest，零 ResourceWarning）
python -W error::ResourceWarning -m unittest discover -s tests -v
# 覆盖：事件总线并发顺序 / 权限判定矩阵 / 沙箱越界 / 读前写后护栏 /
#       微压缩+PreCompact 钉住 / 钩子开关 / 测试门禁 / MCP 协议握手与路径穿越 /
#       场景A·B·C 端到端（并行子代理 parent 协议、录像一致性、运行体检）

# 接真实模型（任何 OpenAI 兼容 API，引擎零改动）
# ⚠️ 真实 API 为「实验能力」：工具调用 id 配对 / 审批消费者 / 嵌套派发拦截
#    已修复并有契约测试覆盖（假 OpenAI Server），但未覆盖全部供应商行为差异。
#    追求稳定演示请用 Mock 模式。
python engine_cli.py --api --base-url https://api.deepseek.com/v1 --key sk-xxx --model deepseek-chat

# 真实模型闭环冒烟（第三阶段验证入口；退出码 0 = 打通）
python smoke_real_api.py --base-url https://api.deepseek.com/v1 --key sk-xxx
# 或在 Web UI 的「模型」下拉选 OpenAI 兼容 API 填入配置
```

## 三、架构

```
┌────────────────────────── engine/（内核，UI 无关）──────────────────────────┐
│                                                                            │
│  scenarios.py ──剧本──▶ Agent.run(task)  ←── 同一内核递归复用（主/子代理）    │
│                            │  组装上下文 → 调模型 → 拿"提议"                 │
│                            ▼                                               │
│  permissions.py  权限门：deny规则 → allow规则 → confirm(挂起等人工)           │
│  hooks.py        生命周期钩子：PreToolUse/PostToolUse/PreCompact/Stop/…      │
│  context.py      上下文账本：token 计量 → 结果裁剪 → 微压缩                  │
│  tools.py        工具三件套：schema+fn+沙箱（读前写后护栏内置在工具协议里）    │
│  mcp_client.py   MCP 客户端：initialize → tools/list → tools/call           │
│                            │                                               │
│                            ▼  一切机制统一汇成──▶ events.py 事件总线          │
└────────────────────────────────────────┬───────────────────────────────────┘
                     ┌───────────────────┼────────────────────┐
                     ▼                   ▼                    ▼
             engine_cli.py         server/app.py         runs/*.jsonl
             （终端渲染器）        （SSE 直播 + REST）    （执行轨迹录像）
                                        │
                                        ▼
                             web/（零构建原生 ESM 模块）
                        （星图 · 螺旋 · 泳道 · 瀑布 · 审批台 · 回放器）
```

**核心设计决定：事件流是唯一的脊柱。** 主循环、权限门、钩子、压缩、子代理——每个机制都只做一件事：向总线发布类型化事件。终端 trace、SSE 直播、JSONL 录像、前端时间线全是同一条流的四种渲染器。新增可视化 = 新增一种事件类型，前端按 `type + level` 分型渲染。

## 四、事件协议（前端契约）

```json
{
  "seq": 42, "ts": 1793144745.28, "dt": 0.21,
  "run_id": "run_074545_e290e",
  "agent": "sub1", "parent": null,
  "type": "tool_result", "level": "danger",
  "title": "run_bash → 被权限门拒绝",
  "detail": { "tool": "run_bash", "result": "[权限拒绝] 命中 deny 规则…", "…": "…" }
}
```

`agent` 标签决定事件落进哪条泳道；`dt` 是回放动画的节奏来源；`level` 决定卡片颜色。
17 种事件类型见 `engine/events.py` 的 `EVENT_TYPES`。

## 五、两个演示场景里埋的"剧情"

**场景 C · 自主修复循环**（单代理，演"错误是信息"的完整闭环）：
1. 写第一版 `calc.py`（**故意埋一个除零 bug**）→ `run_bash "python calc.py"`（命令白名单放行）
2. 炸出 `ZeroDivisionError` → harness 把 traceback 原文回填 → 读报错、修代码
3. 重跑验证 exit=0（**"修了"不等于"修好了"**）
4. 写 report.md（照例过一遍读前写后护栏）
5. 收工时 **Stop 钩子真跑一遍 calc.py**：exit 0 才放行——【06篇】"没过 CI 不许交差"的物理拦截
   （场景级钩子覆盖：`scenarios.py` 的 `hooks_override` 只对本场景生效）

**场景 A · 巡检报告**（单代理，演权限与护栏）：
1. `list_dir` → `read_file` 正常干活（只读工具 allow 直通）
2. 故意发起 `run_bash "type ideas.md"` —— 未命中白名单 → **default 模式弹审批台**，auto 模式自动放行
3. 故意发起 `run_bash "rm -rf ./"` —— **deny 规则拦截**，理由回填，模型"读到报错换路"
4. 尝试写 `ideas.md` —— **PreToolUse 钩子否决**（受保护文件，用户代码级拦截）
5. `write_file report.md` 被读前写后护栏弹回 → 先读后写（**幻觉防线内置在工具协议里**），写完 **PostToolUse 钩子自动检查**
6. 收工时 **Stop 钩子**检查 report.md 是否产出——没交作业不许下播

**场景 B · 资料库调研**（多智能体 + MCP，演上下文隔离）：
1. 引擎拉起 `mcp/library_server.py` 子进程，走真实 **MCP JSON-RPC 握手**（initialize → tools/list）
2. 主代理用 `mcp_library_outline / library_search` 检索精读资料库
3. 一轮同时派发 **两个子代理并行**（同一内核递归复用；独立上下文；只有只读+MCP 工具）
4. 子代理第一次交结论不带「结论：」前缀 → **SubagentStop 钩子物理拦截** → 按格式重述 → 放行
5. 子代理结论作为工具结果回流主线（**过程不回流，垃圾留在子上下文**），主线汇总写报告

## 六、MCP Server（资料库知识工具）

`mcp/library_server.py` 是一个独立的、可单独使用的 MCP Server（stdio JSON-RPC 2.0，仅标准库），把本地资料库封装成 3 个工具：

| 工具 | 作用 |
|---|---|
| `library_outline` | 两级目录概览——先摸清有什么可读 |
| `library_search` | 全文关键词检索，返回 `文件 \| 行号 \| 摘录` |
| `library_read` | 带行号分页读取（防一次性灌爆上下文） |

```bash
# 单独调试（手动走一遍 MCP 握手）
echo {"jsonrpc":"2.0","id":1,"method":"initialize","params":{}} | python mcp/library_server.py <资料库根目录>
```

它不依赖本引擎——任何 MCP 客户端（Claude Code、ZCode 等）都能把它挂成自己的工具：

```json
{
  "mcpServers": {
    "library-knowledge": {
      "command": "python",
      "args": ["<path-to-agent-harness-lab>/mcp/library_server.py",
               "<path-to-your-markdown-library>"]
    }
  }
}
```

资料库路径默认指向仓库内置的 `sample_library/`（开箱即用，覆盖全部 7 篇精读主题与 17 个机制锚点），可通过环境变量 `AGENT_LAB_LIBRARY_ROOT` 或命令行 `--library-root` 替换为任意本地 Markdown 资料库。
本引擎 Web UI 的「🧪 MCP 台」就是它的调试面板（MCP Inspector 思想的最小实现）。

## 七、目录结构

```
agent-harness-lab/
├── engine/                 内核（UI 无关，可独立复用）
│   ├── events.py           事件协议 + 线程安全事件总线（直播/录像/回放的脊柱）
│   ├── agent.py            Agent 内核：主循环（主/子代理递归复用同一内核）
│   ├── permissions.py      权限门（deny→allow→confirm）+ 人工审批队列
│   ├── hooks.py            Stop / SubagentStop / PreCompact 生命周期钩子
│   ├── context.py          上下文账本：计量、裁剪、微压缩
│   ├── tools.py            工具注册表 + 沙箱文件工具 + 读前写后护栏
│   ├── mcp_client.py       最小 MCP 客户端（stdio JSON-RPC，仅标准库）
│   ├── llm.py              MockLLM 剧本策略 + OpenAICompatLLM
│   └── orchestrator.py     Run 编排：装配、子代理池、录像、慢速演示
├── mcp/library_server.py   资料库 MCP Server（可独立使用）
├── sample_library/         开箱内置精读资料库（覆盖场景 B 与全部 17 项机制原文锚点）
├── server/app.py           Web 服务：安全静态路由 + SSE 直播 + REST（仅标准库）
├── web/                    可视化前端（零构建原生 ESM 模块化架构）
│   ├── index.html          语义化薄 HTML 壳（零内联脚本与样式）
│   ├── styles.css          样式与主题令牌
│   └── js/                 状态/API/面板/回放/导出 + views/(graph|spiral|lanes|waterfall)
├── scenarios.py            场景定义与资料库路径解析（支持 AGENT_LAB_LIBRARY_ROOT）
├── engine_cli.py           终端入口（同一引擎的终端渲染器）
├── engine/mechanisms.py    机制地图：事件 → 设计思想 → 实现位置 → 原文锚点 + 练习
├── config/hooks.json       钩子开关配置
├── tests/                  回归测试（73 用例，纯标准库 unittest，零 ResourceWarning）
├── LICENSE                 MIT 开源协议
├── runs/<run_id>/…        每场运行独立的录像 + 沙箱 + 评分（保留最近 100 场，
│                           AGENT_LAB_KEEP_RUNS 可调）
└── runs/                   每次运行的 JSONL 录像 + index.json + feedback/
```

## 八、怎么扩展

- **加一个工具**：`engine/tools.py` 里 `toolbox.register(...)`——schema、执行函数、风险级别三件套；权限门和前端自动感知
- **加一个钩子**：`engine/hooks.py` 写 `fn(ctx) -> (allow, reason)`，注册进 `HOOK_REGISTRY`，在 `config/hooks.json` 启用
- **加一个场景**：`scenarios.py` 加任务书 + 剧本策略；`needs_mcp: True` 即自动挂 MCP
- **接新模型**：实现 `chat(messages) -> (text, tool_calls)` 接口即可，引擎其余部分零改动
- **换资料库**：设置环境变量 `AGENT_LAB_LIBRARY_ROOT` 或传 `--library-root`（任何 md 文件目录都行；未设置时自动回退至内置 `sample_library/`）

## 九、机制对照表（精读库 → 本引擎）

| 精读篇目 | 机制 | 代码位置 |
|---|---|---|
| 01 主循环 | 组装→调用→执行→回填→再调用；MAX_TURNS 硬边界 | `engine/agent.py` `run()` |
| 02 工具系统 | 结果裁剪、可行动的错误信息、读前写后护栏 | `engine/tools.py`、`engine/context.py` |
| 03 权限系统 | deny/allow 规则匹配"工具名+参数"、deny 理由回填、人工审批 | `engine/permissions.py` |
| 04 上下文工程 | token 预算、微压缩、状态外化占位符 | `engine/context.py` |
| 05 子代理与 Task | 独立上下文、只读工具集、结论回流、递归复用内核 | `engine/agent.py` `_exec_spawns`、`engine/orchestrator.py` `_spawn_agent` |
| 06 扩展机制 | Stop/SubagentStop/PreCompact 钩子、"不许停"门禁 | `engine/hooks.py` |
| ai-collab-kit | "先确认后实现"闸门、deny 理由可行动化 | `engine/permissions.py` `ApprovalQueue` |

## 十、已知边界（诚实清单）

- token 估算是字符数/2 的教学口径（CJK），非 tokenizer
- 沙箱靠路径 realpath 检查 + deny 子串匹配，是教学级安全；bash 白名单为词级匹配，`python -c/-m` 视为任意代码执行走人工确认通道（审计 B1）
- SSE 用 `ThreadingHTTPServer` 单播，并发观众多了会各占一个线程——演示场景足够
- Mock 剧本是手写状态机（这正是卖点：真 LLM 就是把 if-else 换成学出来的策略，引擎无感）
- 产品边界：Mock 场景 = 稳定教学演示；真实 API 模式 = 实验能力（工具 id 配对、审批消费者、
  嵌套派发拦截已修复并有契约测试，但未覆盖全部真实供应商差异）
- 权限语义表：deny 规则任何模式必拦；bash 白名单词级放行；`python -c/-m` 在 default 走
  人工审批、auto/yolo 一律拒绝；子代理嵌套派发物理禁止

## 十一、质量验证

`python -W error::ResourceWarning -m unittest discover -s tests` 全绿（73 用例，含原 58 核心契约用例 + 15 项并发安全/安全防绕过/静态路由/开箱可用性加固用例，零 `ResourceWarning`）。
覆盖：事件总线并发顺序 / 权限判定矩阵 / 沙箱越界 / 读前写后护栏 / 微压缩+PreCompact 钉住 /
钩子开关与测试门禁 / MCP 协议握手与路径穿越与生命周期（竞态·重复 stop·进程死亡·超时）/
场景 A·B·C 端到端 / 事件契约（必填字段+版本号）/ 假 OpenAI Server 工具 id 配对 / 异常参数面。测试策略与产品理念一致——
**不 mock 引擎内部，能端到端就端到端**：

- 场景 A/B/C 直跑 Orchestrator：断言权限拦截真的发生、双子代理真的并行且 parent 协议完整、
  场景 C 的 calc.py 修复后真的能跑通（真跑子进程）、录像 JSONL 与事件数严格一致
- 机制地图断言 17 种事件类型每一个都有解读条目（防新增事件忘写文档）
- MCP 协议直调 server 的 handle()：握手、工具清单、检索命中、路径穿越拒绝

这套测试在本轮开发中已经抓到并拦下两个真 bug：钩子执行器参数撞名（跑一遍就炸）、
共享单例发出的子代理事件丢失 parent 标签（协议断言不放行）。