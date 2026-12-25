# -*- coding: utf-8 -*-
"""架构重构与边界条件回归测试（覆盖并发安全、安全防绕过、静态路由与开箱可用性）。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path

LAB_ROOT = Path(__file__).resolve().parent.parent
if str(LAB_ROOT) not in sys.path:
    sys.path.insert(0, str(LAB_ROOT))

import scenarios                                      # noqa: E402
from engine import mechanisms                         # noqa: E402
from engine.agent import Agent                        # noqa: E402
from engine.context import ContextLedger, estimate_tokens  # noqa: E402
from engine.events import EVENT_TYPES, EventBus       # noqa: E402
from engine.hooks import HOOK_REGISTRY, HookRunner    # noqa: E402
from engine.orchestrator import Orchestrator          # noqa: E402
from engine.permissions import ApprovalQueue, PermissionGate  # noqa: E402
from engine.tools import ToolBox                      # noqa: E402
from server import app as server_app                  # noqa: E402


def _noop(*_a, **_k):
    pass


class _ScriptedLLM:
    def __init__(self, script):
        self.script = list(script)
        self.idx = 0

    def chat(self, _messages):
        if self.idx < len(self.script):
            item = self.script[self.idx]
            self.idx += 1
            return item
        return "完成", []


class TestConcurrencyAndLifecycleHardening(unittest.TestCase):
    def test_parallel_spawn_allocates_unique_subagent_ids_and_matching_call_ids(self):
        """高并发派发多个子代理：子代理 ID 唯一且 tool_call/tool_result call_id 严格对齐。"""
        with Orchestrator(
            scenarios.SCENARIOS["A"],
            mode="auto",
            llm_kind="mock",
            library_root=str(scenarios.SAMPLE_LIBRARY_DIR),
            seed_files=scenarios.SEED_FILES,
        ) as orch:
            orch.toolbox = ToolBox(orch.workspace)
            orch.llm = _ScriptedLLM([("结论：完成", [])])
            orch.scenario = {**scenarios.SCENARIOS["A"], "sub_policy": lambda _n, _p: _ScriptedLLM([("结论：ok", [])])}
            calls = [
                {"name": "spawn_agent", "arguments": {"name": f"worker-{i}", "prompt": f"task-{i}"}}
                for i in range(6)
            ]
            main = Agent(
                "main", "主控", "协调", _ScriptedLLM([("并发派发", calls), ("全部完成", [])]),
                orch.toolbox, orch.gate, orch.approvals,
                HookRunner(orch.bus.publish, config={"hooks": {}}, parent_of=orch._parent_of),
                orch.bus, orch.workspace, mode="auto", spawn_fn=orch._spawn_agent,
            )
            main.run("并发测试")
            evs = orch.bus.history_snapshot()
            sub_ids = {e["agent"] for e in evs if e["agent"].startswith("sub")}
            self.assertEqual(len(sub_ids), 6)
            call_ids = sorted(
                e["detail"]["call_id"] for e in evs
                if e["type"] == "tool_call" and e["detail"]["tool"] == "spawn_agent"
            )
            res_ids = sorted(
                e["detail"]["call_id"] for e in evs
                if e["type"] == "tool_result" and e["detail"]["tool"] == "spawn_agent"
            )
            self.assertEqual(call_ids, res_ids)

    def test_orchestrator_close_detaches_recorder_cleanly(self):
        """close() 先解绑 recorder 再关文件：后续 publish 不抛 ValueError(closed file)。"""
        orch = Orchestrator(
            scenarios.SCENARIOS["A"],
            mode="auto",
            llm_kind="mock",
            seed_files=scenarios.SEED_FILES,
        )
        orch.close()
        orch.close()  # 幂等
        ev = orch.bus.publish("turn_start", title="late", turn=1)
        self.assertEqual(ev["seq"], 1)

    def test_approval_queue_single_decision_no_overwrite(self):
        """ApprovalQueue 决策后原子锁定：deny_all/resolve 不可二次覆盖。"""
        q = ApprovalQueue(_noop, timeout=5)
        result_holder = []

        def requester():
            result_holder.append(q.request("main", "run_bash", {"command": "x"}, "r"))

        t = threading.Thread(target=requester, daemon=True)
        t.start()
        ap_id = ""
        for _ in range(100):
            pend = q.pending_list()
            if pend:
                ap_id = pend[0]["approval_id"]
                break
            threading.Event().wait(0.01)
        self.assertTrue(ap_id)
        self.assertTrue(q.resolve(ap_id, "allow", "approved"))
        self.assertFalse(q.resolve(ap_id, "deny", "too late"))
        q.deny_all("late stop")
        t.join(timeout=5)
        self.assertEqual(result_holder[0][:2], (True, "approved"))

    def test_toolbox_thread_safety_under_parallel_reads_and_writes(self):
        tmp = tempfile.mkdtemp(prefix="harness_tb_")
        (Path(tmp) / "shared.md").write_text("hello\n", encoding="utf-8")
        box = ToolBox(tmp)

        def worker(i: int) -> str:
            aid = f"sub{i}"
            box.tool_read_file({"path": "shared.md"}, agent_id=aid)
            return box.tool_write_file(
                {"path": f"nested/out_{i}.md", "content": f"body-{i}"},
                agent_id=aid,
            )

        with ThreadPoolExecutor(max_workers=6) as ex:
            outs = list(ex.map(worker, range(6)))
        self.assertTrue(all(o.startswith("[成功]") for o in outs))


class TestSecurityAndBoundaryHardening(unittest.TestCase):
    def setUp(self):
        self.gate = PermissionGate(_noop)

    def test_shell_chaining_cannot_bypass_bash_allowlist(self):
        """复合命令运算符（&& / ; / | / > / `）不得借白名单首词绕过确认。"""
        for cmd in (
            "python calc.py && whoami",
            "ls; echo pwn",
            "echo hi | cat",
            "cat notes.md > report.md",
            "pip list && rm -rf /",
        ):
            v, _ = self.gate._decide("run_bash", {"command": cmd}, "default")
            self.assertNotEqual(v, "allow", f"复合命令绕过白名单: {cmd}")

    def test_deny_rule_case_and_whitespace_normalized(self):
        for cmd in ("RM -RF /", "rm\t-rf ./", "SHUTDOWN /s"):
            v, reason = self.gate._decide("run_bash", {"command": cmd}, "yolo")
            self.assertEqual(v, "deny", cmd)
            self.assertIn("deny 规则", reason)

    def test_unknown_mode_returns_accurate_reason(self):
        v, reason = self.gate._decide("custom_tool", {}, "invalid_mode")
        self.assertEqual(v, "deny")
        self.assertIn("未知权限模式", reason)

    def test_protect_ideas_md_normalizes_dot_slash_and_backslash(self):
        for p in ("ideas.md", "./ideas.md", ".\\ideas.md"):
            ok, _ = HOOK_REGISTRY["protect_ideas_md"](
                {"tool": "write_file", "args": {"path": p}},
            )
            self.assertFalse(ok, f"路径变形绕过 protect_ideas_md: {p}")

    def test_precompact_ignores_none_tool_call_id_and_post_tool_receives_agent(self):
        pin = HOOK_REGISTRY["precompact_pin_decisions"]({
            "messages": [
                {"role": "tool", "content": "[权限拒绝] x"},
                {"role": "tool", "tool_call_id": "c9", "content": "[审批拒绝] y"},
            ],
        })
        self.assertEqual(pin, {"c9"})

        captured = []
        HOOK_REGISTRY["_cap_agent"] = lambda ctx: (captured.append(ctx.get("agent")), "")[-1::-1]
        try:
            hr = HookRunner(_noop, config={"hooks": {
                "PostToolUse": {"enabled": True, "use": ["_cap_agent"]},
            }})
            hr.run_post_tool_use("list_dir", {}, "", "ok", "sub2")
        finally:
            HOOK_REGISTRY.pop("_cap_agent", None)
        self.assertEqual(captured, ["sub2"])

    def test_context_ledger_edge_cases(self):
        self.assertEqual(estimate_tokens(None), 1)
        led = ContextLedger(budget_chars=0, emit=_noop)
        msgs = [
            {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": "a" * 500},
            {"role": "tool", "tool_call_id": "c2", "name": "read_file", "content": "b" * 500},
        ]
        led.stats(msgs, "main")
        self.assertTrue(led.maybe_compact(msgs, "main", keep_recent=0))
        self.assertTrue(all(m["content"].startswith("[已压缩]") for m in msgs))


class TestServerAndStaticRouting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server_app.Handler)
        cls.srv.daemon_threads = True
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.thread.join(timeout=5)
        cls.srv.server_close()

    def _req(self, path: str, method: str = "GET", body: bytes | None = None):
        req = urllib.request.Request(
            self.base + path,
            data=body,
            method=method,
            headers={"Content-Type": "application/json"} if body is not None else {},
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as e:
            data = e.read()
            e.close()
            return e.code, e.headers.get("Content-Type", ""), data

    def test_static_assets_served_with_correct_mime(self):
        code, ct, body = self._req("/")
        self.assertEqual(code, 200)
        self.assertIn("text/html", ct)
        self.assertIn(b'/js/main.js', body)

        code, ct, _ = self._req("/styles.css")
        self.assertEqual(code, 200)
        self.assertIn("text/css", ct)

        code, ct, _ = self._req("/js/main.js")
        self.assertEqual(code, 200)
        self.assertIn("text/javascript", ct)

    def test_static_path_traversal_and_bad_routes_blocked(self):
        for bad in ("/../server/app.py", "/%2e%2e/scenarios.py", "/js/../../README.md", "/api/runs/a/b/events"):
            code, _, _ = self._req(bad)
            self.assertEqual(code, 404, bad)

    def test_api_input_validation_returns_400(self):
        code, _, _ = self._req("/api/runs", method="POST", body=b"{bad json")
        self.assertEqual(code, 400)

        code, _, _ = self._req("/api/runs", method="POST", body=b'{"scenario":"A","mode":"evil"}')
        self.assertEqual(code, 400)

        code, _, _ = self._req("/api/runs/..%5cindex")
        self.assertEqual(code, 400)

        code, _, _ = self._req("/api/runs/../feedback", method="POST", body=b'{"stars":1}')
        self.assertIn(code, (400, 404))


class TestSampleLibraryPortability(unittest.TestCase):
    def test_sample_library_covers_all_17_mechanisms_and_scenario_b(self):
        self.assertTrue(scenarios.SAMPLE_LIBRARY_DIR.is_dir())
        self.assertEqual(len(mechanisms.MECHANISM_MAP), len(EVENT_TYPES))
        for etype, entry in mechanisms.MECHANISM_MAP.items():
            ex = mechanisms.excerpt(scenarios.SAMPLE_LIBRARY_DIR, entry)
            self.assertTrue(ex["lines"], f"sample_library 缺少机制 {etype} 的原文摘录")
            self.assertIn("exercise", entry, f"机制 {etype} 缺少动手练习")

        with Orchestrator(
            scenarios.SCENARIOS["B"],
            mode="auto",
            llm_kind="mock",
            pacing=0,
            library_root=str(scenarios.SAMPLE_LIBRARY_DIR),
            seed_files=scenarios.SEED_FILES,
        ) as orch:
            orch.start()
            orch.join(timeout=60)
            self.assertEqual(orch.status, "finished")
            self.assertTrue((Path(orch.workspace) / "report.md").exists())

    def test_smoke_real_api_imports_cleanly_without_nameerror(self):
        import smoke_real_api
        self.assertTrue(hasattr(smoke_real_api, "main"))
        self.assertTrue(hasattr(smoke_real_api, "os"))


if __name__ == "__main__":
    unittest.main()
