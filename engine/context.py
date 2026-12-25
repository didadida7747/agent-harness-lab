# -*- coding: utf-8 -*-
"""
context.py —— 上下文账本：预算计量、结果裁剪、微压缩

上下文是稀缺预算。本模块把“预算”做成可观测的账本：
  - estimate_tokens: 粗估（CJK ≈ 2 字符/token，教学口径）
  - truncate:        工具结果裁剪（结果过大→裁剪+引导翻页）
  - maybe_compact:   微压缩。优先丢弃可再生的老工具结果，保留模型决策文本与
                     PreCompact 钩子钉住的教训消息。
"""

from __future__ import annotations

from typing import Any, Callable

COMPACT_KEEP_RECENT = 2   # 微压缩时保留最近 N 条工具结果不动
DEFAULT_BUDGET_CHARS = 6000
DEFAULT_TRUNCATE_LIMIT = 1200


def estimate_tokens(s: Any) -> int:
    text = "" if s is None else str(s)
    return max(1, len(text) // 2)


class ContextLedger:
    """一个 agent 一本账。budget 为字符预算（粗估 token = 字符/2）。"""

    def __init__(self, budget_chars: int = DEFAULT_BUDGET_CHARS,
                 emit: Callable[..., Any] | None = None) -> None:
        raw_budget = DEFAULT_BUDGET_CHARS if budget_chars is None else budget_chars
        self.budget = max(1, int(raw_budget))
        self.emit: Callable[..., Any] = emit or (lambda *a, **k: None)
        self.tokens_est = 0
        self.compactions = 0

    @staticmethod
    def estimate(s: Any) -> int:
        return estimate_tokens(s)

    # ---- 计量 -------------------------------------------------------

    def stats(self, messages: list[dict[str, Any]], agent: str = "main") -> None:
        del agent  # 事件由 Agent._emit 统一附加 agent 标签，保留参数兼容外部调用
        self.tokens_est = sum(estimate_tokens(m.get("content", "")) for m in messages)
        comp: dict[str, int] = {}
        preview: list[dict[str, Any]] = []
        for m in messages:
            role = str(m.get("role", "?"))
            content = "" if m.get("content") is None else str(m.get("content"))
            tok = estimate_tokens(content)
            comp[role] = comp.get(role, 0) + tok
            preview.append({
                "role": role,
                "tokens": tok,
                "preview": (content[:80] + "…") if len(content) > 80 else content,
            })
        self.emit(
            "context_stats",
            title=f"上下文 {self.tokens_est} tok / {len(messages)} 条消息",
            level="compact",
            tokens=self.tokens_est,
            budget=self.budget,
            messages=len(messages),
            composition=[{"role": r, "tokens": t} for r, t in comp.items()],
            messages_preview=preview,
            ratio=round(min(1.0, self.tokens_est / self.budget), 2),
        )

    # ---- 结果裁剪 ---------------------------------------------------

    def truncate(self, text: Any, limit: int = DEFAULT_TRUNCATE_LIMIT) -> str:
        s = "" if text is None else str(text)
        if len(s) > limit:
            return s[:limit] + f"\n…[harness裁剪] 原始 {len(s)} 字符"
        return s

    # ---- 微压缩 -----------------------------------------------------

    def maybe_compact(self, messages: list[dict[str, Any]], agent: str = "main",
                      pin: set[str] | None = None,
                      keep_recent: int = COMPACT_KEEP_RECENT) -> bool:
        """老工具结果 → 占位符。pin: 需钉住（不压缩）的 tool_call_id 集合。"""
        del agent
        self.tokens_est = sum(estimate_tokens(m.get("content", "")) for m in messages)
        if self.tokens_est <= self.budget // 2:
            return False

        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        targets = tool_msgs if keep_recent <= 0 else tool_msgs[:-keep_recent]
        dropped: list[dict[str, Any]] = []
        freed = 0
        for m in targets:
            content = "" if m.get("content") is None else str(m.get("content"))
            if content.startswith("[已压缩]"):
                continue
            if pin and m.get("tool_call_id") in pin:
                continue
            tok = estimate_tokens(content)
            dropped.append({
                "tool": m.get("name"),
                "tokens": tok,
                "preview": content[:60],
            })
            freed += tok
            m["content"] = (
                "[已压缩] " + content[:80] + "...（如需可重新读取/重新搜索）"
            )
        if dropped:
            self.compactions += 1
            self.emit(
                "context_compact",
                title=f"微压缩：丢弃 {len(dropped)} 条旧工具结果，释放 ~{freed} tok",
                level="compact",
                dropped=dropped,
                freed_tokens=freed,
                keep_recent=keep_recent,
            )
        return bool(dropped)
