# 06 扩展机制：Hooks、Skills 与 MCP

## Hooks：核心稳定，边缘可编程

Hook 是挂载在引擎生命周期上的确定性代码拦截点——不依赖模型自觉、永不失手：

- **PreToolUse**：工具执行前介入，可按业务规则直接否决（例如保护 `ideas.md` 不被覆写）。
- **PostToolUse**：所有非报错工具执行后的统一观察点，适合接入自动 lint、格式化或审计记录。
- **PreCompact**：上下文微压缩前执行，返回需要钉住不被压缩的 `tool_call_id` 集合。
- **Stop / SubagentStop**：将质量验收从“口头提醒”升级为“物理拦截”（如必须产出 `report.md` 或跑通 `calc.py` 才允许收工）。

## MCP：跨进程标准化工具扩展

MCP（Model Context Protocol）通过标准 stdio JSON-RPC 2.0 协议实现跨进程工具扩展：

1. `initialize` 协商协议版本与能力
2. `notifications/initialized` 完成握手确认
3. `tools/list` 拉取远程工具 schema 并注册进统一 `ToolBox`
4. `tools/call` 透明执行跨进程调用，模型对本地工具与 MCP 工具无差别感知。
