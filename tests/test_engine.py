# -*- coding: utf-8 -*-
"""引擎回归测试。运行：python -m unittest discover -s tests -v"""

import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

LAB_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(LAB_ROOT))

# 录像写入临时目录，不污染真实 runs/（必须在导入 orchestrator 之前设置）
_TMP_RUNS = Path(tempfile.mkdtemp(prefix="harness_lab_runs_"))
os.environ["AGENT_LAB_RUNS_DIR"] = str(_TMP_RUNS)

import scenarios                                        # noqa: E402
from engine.events import EventBus
from engine.agent import Agent                      # noqa: E402
from engine.tools import ToolBox                        # noqa: E402
from engine.permissions import PermissionGate, ApprovalQueue           # noqa: E402
from engine.context import ContextLedger                # noqa: E402
from engine.hooks import HookRunner, HOOK_REGISTRY      # noqa: E402
from engine.orchestrator import Orchestrator            # noqa: E402
from engine import mechanisms                           # noqa: E402


def _noop(*a, **k):
    pass


def make_fixture_library():
    """审计 F5：构造最小资料库 fixture——协议测试不再依赖私人 E 盘路径。
    文件名与研习库结构一致，供场景 B 的剧本/子代理引用。"""
    root = Path(tempfile.mkdtemp(prefix="harness_lib_"))
    d = root / "01_ClaudeCode_Harness精读"
    d.mkdir(parents=True)
    pad = "\n".join(f"填充行 {i:02d}" for i in range(14))
    (d / "03-权限系统-安全与效率的tradeoff.md").write_text(
        "# 权限系统\n\n执行前的一个函数。\n\n## 规则形如\n\n"
        '{"allow": ["list_dir"], "deny": ["rm"]}\n\n'
        "deny 优先于 allow，deny 理由回填给模型。\n" + pad + "\n",
        encoding="utf-8")
    (d / "05-子代理与Task工具-上下文隔离的艺术.md").write_text(
        "# 子代理与 Task 工具\n\n调用 Task 会再启动一个完整的子代理。\n"
        "子代理的返回值 = 它的最后一条消息，过程不回流。\n"
        "收益：上下文隔离、并行、专业化。\n" + pad + "\n", encoding="utf-8")
    (d / "06-扩展机制-Hooks-Skills与自定义命令.md").write_text(
        "# 扩展机制\n\nPreToolUse 钩子可以在工具执行前拦截。\n"
        "Stop 钩子可以说不许停。\nMCP 扩展的是工具本身。\n" + pad + "\n",
        encoding="utf-8")
    return root


FIXTURE_ROOT = make_fixture_library()


def run_scenario(scenario_id, timeout=60):
    """端到端直跑一场 Mock 运行（fixture 资料库，零延迟）。"""
    orch = Orchestrator(scenarios.SCENARIOS[scenario_id], mode="auto",
                        llm_kind="mock", pacing=0,
                        library_root=str(FIXTURE_ROOT),
                        seed_files=scenarios.SEED_FILES)
    orch.start()
    orch.thread.join(timeout)
    return orch


class ScriptedLLM:
    """剧本替身：按脚本逐轮返回 (text, tool_calls)。"""
    def __init__(self, script):
        self.script = list(script)
        self.i = 0

    def chat(self, messages):
        if self.i < len(self.script):
            item = self.script[self.i]
            self.i += 1
            return item if isinstance(item, tuple) else (item, [])
        return "任务完成。", []


class TestEventBus(unittest.TestCase):
    def test_seq_strictly_ordered_under_threads(self):
        """多线程并发发布：seq 必须严格递增且 history 顺序一致。"""
        bus = EventBus("test_run")
        def worker():
            for _ in range(25):
                bus.publish("tool_call", title="x")
        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads: t.start()
        for t in threads: t.join()
        seqs = [e["seq"] for e in bus.history]
        self.assertEqual(seqs, list(range(1, 101)))

    def test_subscriber_receives_history_then_live(self):
        bus = EventBus("test_run")
        bus.publish("run_start", title="a")
        q = bus.subscribe()
        bus.publish("run_end", title="b")
        got = [q.get(), q.get()]
        self.assertEqual([e["type"] for e in got], ["run_start", "run_end"])


class TestPermissionGate(unittest.TestCase):
    def setUp(self):
        self.gate = PermissionGate(_noop)

    def test_deny_rule_beats_everything(self):
        for mode in ("default", "auto", "yolo"):
            v, reason = self.gate.check("run_bash", {"command": "rm -rf /"}, mode)
            self.assertEqual(v, "deny", mode)
            self.assertIn("deny 规则", reason)

    def test_readonly_allow(self):
        v, _ = self.gate.check("list_dir", {"path": "."}, "default")
        self.assertEqual(v, "allow")

    def test_unlisted_bash_requires_human_in_default(self):
        v, reason = self.gate.check("run_bash", {"command": "type x.md"}, "default")
        self.assertEqual(v, "confirm")
        self.assertIn("人工确认", reason)

    def test_auto_allows_non_dangerous(self):
        v, _ = self.gate.check("run_bash", {"command": "type x.md"}, "auto")
        self.assertEqual(v, "allow")


class TestSandboxAndGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="harness_ws_")
        (Path(self.tmp) / "a.md").write_text("# old\n", encoding="utf-8")
        self.box = ToolBox(self.tmp)

    def test_path_escape_rejected(self):
        with self.assertRaises(PermissionError):
            self.box._sandbox_path("main", "../outside.txt")
        with self.assertRaises(PermissionError):
            self.box._sandbox_path("main", "..\\outside.txt")

    def test_write_guard_requires_read_first(self):
        r = self.box.tool_write_file({"path": "a.md", "content": "# new"}, agent_id="m")
        self.assertTrue(r.startswith("[错误] 拒绝写入"))
        self.box.tool_read_file({"path": "a.md"}, agent_id="m")
        r = self.box.tool_write_file({"path": "a.md", "content": "# new"}, agent_id="m")
        self.assertTrue(r.startswith("[成功]"))

    def test_error_messages_are_actionable(self):
        r = self.box.tool_read_file({"path": "ghost.md"}, agent_id="m")
        self.assertIn("list_dir", r)          # 告诉模型下一步该干什么


class TestContextLedger(unittest.TestCase):
    def _msgs(self):
        big = "x" * 400
        return [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "task"},
            {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": big},
            {"role": "tool", "tool_call_id": "c2", "name": "list_dir", "content": big},
            {"role": "tool", "tool_call_id": "c3", "name": "read_file", "content": big},
            {"role": "tool", "tool_call_id": "c4", "name": "read_file", "content": big},
        ]

    def test_compaction_drops_old_keeps_recent(self):
        led = ContextLedger(budget_chars=100, emit=_noop)
        msgs = self._msgs()
        led.stats(msgs, "main")
        led.maybe_compact(msgs, "main")
        self.assertTrue(msgs[2]["content"].startswith("[已压缩]"))
        self.assertFalse(msgs[4]["content"].startswith("[已压缩]"))   # 最近 N 条不动
        self.assertFalse(msgs[5]["content"].startswith("[已压缩]"))

    def test_precompact_pin_protects_denial_lessons(self):
        led = ContextLedger(budget_chars=100, emit=_noop)
        msgs = self._msgs()
        msgs[2]["content"] = "[权限拒绝] 命中 deny 规则" + msgs[2]["content"]
        led.stats(msgs, "main")
        led.maybe_compact(msgs, "main", pin={"c1"})
        self.assertFalse(msgs[2]["content"].startswith("[已压缩]"))


class TestHooks(unittest.TestCase):
    def test_disabled_hook_is_off(self):
        hr = HookRunner(_noop, config={"hooks": {
            "Stop": {"enabled": False, "use": ["stop_gate_report_exists"]}}})
        ok, _ = hr.run_stop_hooks({"workspace": "/nope"}, "main")
        self.assertTrue(ok)   # 开关关了就必须真的不拦

    def test_stop_gate_blocks_without_report(self):
        tmp = tempfile.mkdtemp()
        ok, reason = HOOK_REGISTRY["stop_gate_report_exists"]({"workspace": tmp})
        self.assertFalse(ok)
        self.assertIn("不许停", reason)

    def test_subagent_format_gate(self):
        ok, _ = HOOK_REGISTRY["subagent_format_gate"]({"final_text": "结论：xxx"})
        self.assertTrue(ok)
        ok, reason = HOOK_REGISTRY["subagent_format_gate"]({"final_text": "文章读完了"})
        self.assertFalse(ok)

    def test_scenario_c_tests_gate(self):
        """测试门禁：calc.py 跑不通就不许收工（真跑子进程）。"""
        tmp = tempfile.mkdtemp()
        (Path(tmp) / "calc.py").write_text("raise SystemExit(1)", encoding="utf-8")
        ok, reason = HOOK_REGISTRY["stop_gate_tests_pass"]({"workspace": tmp})
        self.assertFalse(ok)
        (Path(tmp) / "calc.py").write_text("print('ok')", encoding="utf-8")
        ok, _ = HOOK_REGISTRY["stop_gate_tests_pass"]({"workspace": tmp})
        self.assertTrue(ok)


class TestMCPServerProtocol(unittest.TestCase):
    """直调 library_server.handle()：协议正确性不经子进程验证。
    审计 F5：使用 fixture 资料库，不依赖私人 E 盘。"""

    def setUp(self):
        import mcp.library_server as lib
        lib.ROOT = str(FIXTURE_ROOT)
        self.lib = lib

    def _rpc(self, method, params=None, id=1):
        return self.lib.handle({"jsonrpc": "2.0", "id": id,
                                "method": method, "params": params or {}})

    def test_handshake_and_tool_list(self):
        r = self._rpc("initialize")
        self.assertEqual(r["result"]["serverInfo"]["name"], "library-knowledge")
        r = self._rpc("tools/list")
        names = [t["name"] for t in r["result"]["tools"]]
        self.assertEqual(names, ["library_outline", "library_search", "library_read"])

    def test_search_returns_hits(self):
        r = self._rpc("tools/call", {"name": "library_search",
                                     "arguments": {"query": "子代理", "max_results": "5"}})
        text = r["result"]["content"][0]["text"]
        self.assertIn("| L", text)          # file | 行号 | 摘录 格式

    def test_path_traversal_rejected(self):
        r = self._rpc("tools/call", {"name": "library_read",
                                     "arguments": {"path": "../../../etc/hosts"}})
        self.assertIn("[异常]", r["result"]["content"][0]["text"])

    def test_notification_gets_no_response(self):
        self.assertIsNone(self.lib.handle({"jsonrpc": "2.0",
                                           "method": "notifications/initialized"}))


class TestMechanismMap(unittest.TestCase):
    def test_every_event_type_has_mechanism(self):
        from engine.events import EVENT_TYPES
        missing = set(EVENT_TYPES) - set(mechanisms.MECHANISM_MAP)
        self.assertEqual(missing, set(), f"缺机制解读: {missing}")

    def test_mechanism_map_has_no_phantom_events(self):
        """审计 C2：反向断言。旧测试只查 EVENT_TYPES−MECHANISM_MAP，
        拦不住"发出了但没注册进 EVENT_TYPES"的事故（mcp_connect 即前案）。"""
        from engine.events import EVENT_TYPES
        extra = set(mechanisms.MECHANISM_MAP) - set(EVENT_TYPES)
        self.assertEqual(extra, set(), f"机制地图里有未注册事件: {extra}")

    def test_every_emitted_event_literal_is_registered(self):
        """审计 C2：扫描 engine/ 源码里所有事件字面量，必须 ⊆ EVENT_TYPES。
        这是 README「防新增事件忘写文档」的真正兑现——mcp_connect 即被它拦下。"""
        import re
        from engine.events import EVENT_TYPES
        pats = [re.compile(r'(?:publish|_emit|emit)\(\s*"([a-z_]+)"'),
                re.compile(r'etype="([a-z_]+)"')]
        found = set()
        for py in (LAB_ROOT / "engine").glob("*.py"):
            src = py.read_text(encoding="utf-8")
            for pat in pats:
                found |= set(pat.findall(src))
        unregistered = found - set(EVENT_TYPES)
        self.assertEqual(unregistered, set(),
                         f"源码发出但未注册进 EVENT_TYPES: {unregistered}")

    def test_event_count_matches_docs(self):
        """审计 C1：文档三处（README:31/139/258、EXPERIENCE）都宣称 17 种——
        用测试钉死这个数，漂移即红。"""
        from engine.events import EVENT_TYPES
        self.assertEqual(len(EVENT_TYPES), 17)

    def test_engine_has_no_project_level_imports(self):
        """审计第三轮（依赖注入兑现）：engine/ 不得反向 import 项目级模块
        （scenarios.py 等）——否则「engine 可独立复用」的主张不成立。
        seed_files / library_root 已改为构造参数注入。"""
        import re
        banned = re.compile(r"^\s*(import scenarios|from scenarios)",
                            re.MULTILINE)
        offenders = []
        for py in (LAB_ROOT / "engine").glob("*.py"):
            if banned.search(py.read_text(encoding="utf-8")):
                offenders.append(py.name)
        self.assertEqual(offenders, [], f"engine 反向依赖了: {offenders}")


class TestPermissionHardening(unittest.TestCase):
    """审计 B1：白名单词级匹配。旧版 startswith 放行 python -c 任意代码。"""

    def setUp(self):
        self.gate = PermissionGate(_noop)

    def test_python_dash_c_never_auto_allows(self):
        v, reason = self.gate._decide(
            "run_bash", {"command": 'python -c "import shutil;shutil.rmtree(1)"'},
            "default")
        self.assertEqual(v, "confirm")
        self.assertIn("任意代码", reason)

    def test_word_level_matching_no_prefix_leak(self):
        # 旧版 startswith("python") 会放行 "pythonish ..."；词级后必须不认
        v, _ = self.gate._decide("run_bash", {"command": "pythonish evil"}, "default")
        self.assertEqual(v, "confirm")

    def test_plain_python_script_still_allows(self):
        v, _ = self.gate._decide("run_bash", {"command": "python calc.py"}, "auto")
        self.assertEqual(v, "allow")


class TestPostToolUseWiring(unittest.TestCase):
    """审计 C3：PostToolUse 必须对所有工具触发，不能硬编码 write_file。"""

    def test_agent_source_no_write_file_hardcode(self):
        src = (LAB_ROOT / "engine" / "agent.py").read_text(encoding="utf-8")
        self.assertNotIn('if name == "write_file" and not is_err:',
                         src, "PostToolUse 触发点又写回 write_file 硬编码了")

    def test_hookrunner_delivers_arbitrary_tool(self):
        seen = []
        HOOK_REGISTRY["_test_capture"] = lambda ctx: (seen.append(ctx["tool"]), "")[-1::-1]
        try:
            hr = HookRunner(_noop, config={"hooks": {
                "PostToolUse": {"enabled": True, "use": ["_test_capture"]}}})
            hr.run_post_tool_use("run_bash", {"command": "x"}, "", "ok", "main")
        finally:
            HOOK_REGISTRY.pop("_test_capture", None)
        self.assertEqual(seen, ["run_bash"],
                        "PostToolUse 钩子没收到 run_bash——触发点断了")

    def test_excerpt_returns_lines(self):
        entry = mechanisms.MECHANISM_MAP["permission_check"]
        data = mechanisms.excerpt(str(FIXTURE_ROOT), entry)
        self.assertTrue(len(data["lines"]) > 0)


class ScenarioEndToEnd(unittest.TestCase):
    """端到端：直跑 Orchestrator（Mock 剧本、auto 模式、零延迟）。"""

    def _run(self, scenario_id, timeout=60):
        orch = Orchestrator(scenarios.SCENARIOS[scenario_id], mode="auto",
                            llm_kind="mock", pacing=0,
                            library_root=str(FIXTURE_ROOT),
                            seed_files=scenarios.SEED_FILES)
        orch.start()
        orch.thread.join(timeout)
        return orch

    def test_scenario_a_finishes_with_guard_and_deny(self):
        orch = self._run("A")
        self.assertEqual(orch.status, "finished")
        evs = orch.bus.history
        denied = any(e["type"] == "tool_result" and not e["detail"].get("ok", True)
                     and e["detail"].get("tool") == "run_bash" for e in evs)
        self.assertTrue(denied, "场景A 必须演示一次权限门拦截")
        guarded = any(e["type"] == "tool_result"
                      and "拒绝写入" in str(e["detail"].get("result", ""))
                      for e in evs)
        self.assertTrue(guarded, "场景A 必须演示读前写后护栏")
        report = Path(orch.workspace) / "report.md"
        self.assertTrue(report.exists())
        self.assertNotIn("旧版", report.read_text(encoding="utf-8"))
        end = evs[-1]
        self.assertIn("health", end["detail"])       # 运行体检已挂到 run_end
        insights = end["detail"].get("insights") or []
        self.assertTrue(insights, "要点提炼不能为空")
        self.assertTrue(any("拦截" in i["text"] for i in insights),
                        "场景A 的要点必须提到权限拦截")

    def test_scenario_b_parallel_subagents_with_parent(self):
        orch = self._run("B")
        self.assertEqual(orch.status, "finished")
        evs = orch.bus.history
        subs = {e["agent"] for e in evs if e["agent"].startswith("sub")}
        self.assertEqual(len(subs), 2, "必须恰好两个并行子代理")
        child_events = [e for e in evs if e["agent"].startswith("sub")]
        self.assertTrue(all(e["parent"] == "main" for e in child_events))
        self.assertEqual(sum(1 for e in evs if e["type"] == "subagent_done"), 2)
        self.assertTrue(any(e["type"] == "hook_eval"
                            and not e["detail"].get("allow", True)
                            for e in evs), "SubagentStop 钩子必须拦过一次")

    def test_scenario_c_repair_loop_and_tests_gate(self):
        orch = self._run("C")
        self.assertEqual(orch.status, "finished")
        evs = orch.bus.history
        # 第一跑失败、修复后重跑成功——"错误是信息"的完整闭环
        bash_results = [e["detail"].get("result", "") for e in evs
                        if e["type"] == "tool_result" and e["detail"].get("tool") == "run_bash"]
        self.assertTrue(any("exit=1" in r for r in bash_results))
        self.assertTrue(any("exit=0" in r for r in bash_results))
        gates = [e for e in evs if e["type"] == "hook_eval"
                 and e["detail"].get("hook") == "stop_gate_tests_pass"]
        self.assertTrue(gates and gates[-1]["detail"]["allow"],
                        "测试门禁最终必须放行（calc.py 已修好）")
        insights = evs[-1]["detail"].get("insights") or []
        self.assertTrue(any("修复闭环" in i["text"] for i in insights),
                        "场景C 的要点必须提炼出自主修复闭环")
        # 修复后的 calc.py 必须真的能跑
        import subprocess
        r = subprocess.run([sys.executable, "calc.py"], cwd=orch.workspace,
                           capture_output=True, text=True, timeout=15)
        self.assertEqual(r.returncode, 0)

    def test_run_recorded_as_jsonl(self):
        orch = self._run("A")
        rec = _TMP_RUNS / f"{orch.run_id}.jsonl"
        self.assertTrue(rec.exists())
        lines = rec.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), orch.bus.seq)   # 录像与事件数一致
        self.assertEqual(json.loads(lines[-1])["type"], "run_end")


class TestOpenAIWireProtocol(unittest.TestCase):
    """审计 F1 契约测试：本地假 OpenAI Server 验证工具调用 id 全链路配对。
    旧版在 llm.chat() 丢弃服务端 id + agent 用 c{n} 回填——Mock 全绿但
    真实 API 第二轮工具调用必炸。本测试直接复现"提议→执行→回填→再调用"。"""

    def test_tool_call_ids_roundtrip_with_parallel_calls(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from engine.llm import OpenAICompatLLM
        from engine.agent import Agent
        from engine.permissions import ApprovalQueue

        seen = {"rounds": 0, "tool_ids": None}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n))
                seen["rounds"] += 1
                if seen["rounds"] == 1:
                    msg = {"role": "assistant", "content": None, "tool_calls": [
                        {"id": "srv_777-a", "type": "function",
                         "function": {"name": "list_dir",
                                      "arguments": '{"path": "."}'}},
                        {"id": "srv_777-b", "type": "function",
                         "function": {"name": "read_file",
                                      "arguments": '{"path": "notes.md"}'}}]}
                else:
                    tool_msgs = [m for m in body["messages"]
                                 if m["role"] == "tool"]
                    seen["tool_ids"] = [m["tool_call_id"] for m in tool_msgs]
                    msg = {"role": "assistant", "content": "done"}
                data = json.dumps({"choices": [{"message": msg}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            ws = tempfile.mkdtemp(prefix="harness_ws_")
            (Path(ws) / "notes.md").write_text("# 笔记\n", encoding="utf-8")
            bus = EventBus("wire_test")
            toolbox = ToolBox(ws)
            llm = OpenAICompatLLM(f"http://127.0.0.1:{srv.server_port}/v1",
                                  "key", "model", toolbox)
            agent = Agent("main", "测试员", "测试", llm, toolbox,
                          PermissionGate(_noop), ApprovalQueue(_noop),
                          HookRunner(_noop, config={"hooks": {}}),
                          bus, ws, mode="auto", max_turns=5)
            final = agent.run("列目录并读 notes.md")
            self.assertEqual(final, "done")
            # 核心断言：第二轮请求里 tool result 引用的必须是服务端 id
            self.assertEqual(seen["tool_ids"], ["srv_777-a", "srv_777-b"])
        finally:
            srv.shutdown()
            t.join(timeout=5)
            srv.server_close()


class TestSpawnPipeline(unittest.TestCase):
    """审计 F2 回归：spawn_agent 必须走统一管道——
    拒绝后不得执行；子代理嵌套派发被干净拦下（不炸场）。"""

    def _agent(self, llm, gate=None, spawn_fn=None, allowed_tools=None):
        ws = tempfile.mkdtemp(prefix="harness_ws_")
        (Path(ws) / "notes.md").write_text("# 笔记\n", encoding="utf-8")
        return Agent("main", "测试员", "测试", llm, ToolBox(ws),
                     gate or PermissionGate(_noop), ApprovalQueue(_noop),
                     HookRunner(_noop, config={"hooks": {}}),
                     EventBus("spawn_test"), ws, mode="auto", max_turns=5,
                     spawn_fn=spawn_fn, allowed_tools=allowed_tools), ws

    def test_deny_gate_blocks_spawn_execution(self):
        class DenyGate:
            def check(self, tool, args, mode, agent):
                return ("deny", "测试拒绝")

        spawn_calls = []
        llm = ScriptedLLM([
            ("派发", [{"name": "spawn_agent",
                       "arguments": {"name": "s", "prompt": "p"}}]),
            ("收工", []),
        ])
        agent, _ = self._agent(llm, gate=DenyGate(),
                               spawn_fn=lambda *a: spawn_calls.append(a) or "x")
        agent.run("任务")
        self.assertEqual(spawn_calls, [], "deny 之后 spawn_fn 仍被执行——管道失效")
        denied = [e for e in agent.bus.history
                  if e["type"] == "tool_result" and not e["detail"].get("ok", True)]
        self.assertTrue(any("测试拒绝" in str(e["detail"].get("result", ""))
                            for e in denied))

    def test_nested_spawn_cleanly_denied(self):
        llm = ScriptedLLM([
            ("再派一层", [{"name": "spawn_agent",
                           "arguments": {"name": "nested", "prompt": "p"}}]),
            ("收工", []),
        ])
        agent, _ = self._agent(llm, spawn_fn=None,
                               allowed_tools={"list_dir", "read_file"})
        final = agent.run("任务")   # 旧版这里抛 TypeError 炸掉整场运行
        self.assertIn("收工", final)
        denied = [e for e in agent.bus.history
                  if e["type"] == "tool_result" and not e["detail"].get("ok", True)]
        self.assertTrue(any("不允许再派发子代理" in str(e["detail"].get("result", ""))
                            for e in denied))


class TestMCPClientLifecycle(unittest.TestCase):
    """审计 F4 回归：快速响应竞态、重复 stop、进程死亡快速失败。"""

    def _client(self):
        from engine.mcp_client import MCPClient
        c = MCPClient(_noop, [sys.executable, "-u",
                              str(LAB_ROOT / "mcp" / "library_server.py"),
                              str(FIXTURE_ROOT)])
        c.start()
        return c

    def test_parallel_fast_calls_no_race(self):
        from concurrent.futures import ThreadPoolExecutor
        c = self._client()
        try:
            def one(i):
                return c.call("library_search",
                              {"query": "子代理", "max_results": "3"})
            with ThreadPoolExecutor(4) as ex:
                outs = list(ex.map(one, range(16)))
            self.assertTrue(all("子代理" in o for o in outs))
        finally:
            c.stop()

    def test_double_stop_idempotent_and_closes_pipes(self):
        c = self._client()
        proc = c.proc
        c.stop()
        c.stop()   # 重复 stop 不抛
        self.assertIsNone(c.proc)
        self.assertTrue(proc.stdout.closed, "stdout 管道未关闭")
        self.assertTrue(proc.poll() is not None, "子进程未被回收")

    def test_server_death_fails_fast(self):
        c = self._client()
        c.proc.kill()
        c.proc.wait(timeout=5)
        with self.assertRaises((RuntimeError, TimeoutError, OSError)):
            c.call("library_outline", {})
        c.stop()


class TestRunListDedup(unittest.TestCase):
    """审计 F6：/api/runs 里同一 run_id 在内存与磁盘索引都出现时必须去重。"""

    def test_merge_runs_prefers_live(self):
        from server.app import merge_runs
        live = [{"run_id": "a", "status": "running"}]
        disk = [{"run_id": "a", "status": "finished"},
                {"run_id": "b", "status": "finished"}]
        merged = merge_runs(live, disk)
        self.assertEqual(merged["a"]["status"], "running")
        self.assertEqual(set(merged), {"a", "b"})


@unittest.skipUnless(os.path.isdir(scenarios.LIBRARY_ROOT),
                     "本机无私人资料库——集成测试跳过（审计 F5）")
class TestRealLibrarySmoke(unittest.TestCase):
    def test_real_library_outline(self):
        from engine.mcp_client import MCPClient
        c = MCPClient(_noop, [sys.executable, "-u",
                              str(LAB_ROOT / "mcp" / "library_server.py"),
                              scenarios.LIBRARY_ROOT])
        try:
            c.start()
            self.assertIn("资料库根目录", c.call("library_outline", {}))
        finally:
            c.stop()


class TestEventContract(unittest.TestCase):
    """审计第二阶段：冻结事件契约——端到端运行的全部事件逐条过 schema 校验。
    前端与内核之间的隐性耦合在这里显式化。"""

    def _assert_contract(self, orch):
        from engine.events import validate_event, EVENT_TYPES, LEVELS
        problems = []
        for ev in orch.bus.history:
            problems += validate_event(ev)
        self.assertEqual(problems, [], f"事件契约违规:\n" + "\n".join(problems[:10]))
        # 发出的事件类型必须是注册表的子集
        unknown = {e["type"] for e in orch.bus.history} - set(EVENT_TYPES)
        self.assertEqual(unknown, set())
        self.assertTrue(all(e["level"] in LEVELS for e in orch.bus.history))

    def test_scenario_a_events_match_schema(self):
        orch = run_scenario("A")
        self.assertEqual(orch.status, "finished")
        self._assert_contract(orch)
        # schema 版本随 run_start 广播
        start = orch.bus.history[0]
        self.assertEqual(start["detail"]["schema_version"], 3)

    def test_scenario_b_events_match_schema(self):
        self._assert_contract(run_scenario("B"))

    def test_scenario_c_events_match_schema(self):
        self._assert_contract(run_scenario("C"))


class TestStopAndTimeout(unittest.TestCase):
    """审计第二阶段：停止与超时路径的契约钉死。"""

    def test_orchestrator_stop_before_start_reason_stopped(self):
        orch = Orchestrator(scenarios.SCENARIOS["A"], mode="auto",
                            llm_kind="mock", pacing=0,
                            library_root=str(FIXTURE_ROOT),
                            seed_files=scenarios.SEED_FILES)
        orch.stop()                      # 启动前就按停止
        orch.start()
        orch.thread.join(30)
        ends = [e for e in orch.bus.history if e["type"] == "run_end"]
        self.assertEqual(ends[-1]["detail"]["reason"], "stopped")
        self.assertIn("被用户停止", orch.final_text)

    def test_approval_timeout_denies_quickly(self):
        import time as _t
        from engine.permissions import ApprovalQueue
        q = ApprovalQueue(_noop, timeout=0.2)
        t0 = _t.monotonic()
        ok, note, ap_id = q.request("main", "run_bash", {}, "测试")
        elapsed = _t.monotonic() - t0
        self.assertFalse(ok)
        self.assertIn("超时", note)
        self.assertLess(elapsed, 5)

    def test_mcp_timeout_raises(self):
        from engine.mcp_client import MCPClient
        c = MCPClient(_noop, [sys.executable, "-u",
                              str(LAB_ROOT / "mcp" / "library_server.py"),
                              str(FIXTURE_ROOT)])
        c.start()
        try:
            with self.assertRaises(TimeoutError):
                c.call("library_search", {"query": "子代理"}, timeout=0)
        finally:
            c.stop()


class TestOpenAIErrorSurface(unittest.TestCase):
    """审计第二阶段：异常参数的行为钉死（pin 当前契约 = fail-fast）。"""

    def _openai_server(self, payload, code=200):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from engine.llm import OpenAICompatLLM
        holder = [{"data": payload if isinstance(payload, bytes)
                   else payload.encode("utf-8"), "code": code}]

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                data, code = holder[0]["data"], holder[0]["code"]
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        # addCleanup 为 LIFO：必须先登记 server_close，再登记 join 与 shutdown，
        # 避免先关闭监听 socket 触发 serve_forever WinError 10038
        self.addCleanup(srv.server_close)
        self.addCleanup(t.join, 5)
        self.addCleanup(srv.shutdown)
        return OpenAICompatLLM(f"http://127.0.0.1:{srv.server_port}/v1",
                               "k", "m", None)

    def test_http_500_raises_http_error(self):
        from urllib.error import HTTPError
        llm = self._openai_server(b'{"error": {"message": "boom"}}', 500)
        with self.assertRaises(HTTPError):
            llm.chat([{"role": "user", "content": "x"}])

    def test_malformed_tool_arguments_fail_fast(self):
        """模型返回的 arguments 不是合法 JSON → fail-fast（当前契约）。
        由编排器转成 error 事件，而不是静默用空参数执行工具。"""
        bad = json.dumps({"choices": [{"message": {
            "role": "assistant", "content": None, "tool_calls": [
                {"id": "x", "type": "function",
                 "function": {"name": "list_dir",
                              "arguments": "{bad json"}}]}}]})
        llm = self._openai_server(bad)
        with self.assertRaises(json.JSONDecodeError):
            llm.chat([{"role": "user", "content": "x"}])


class TestToolErrorSurfacing(unittest.TestCase):
    """【01篇·细节2】错误是信息：垃圾参数经 harness 转成可行动的工具结果
    回填给模型，而不是抛异常炸场——把这条行为钉死。"""

    def _run_with(self, calls):
        ws = tempfile.mkdtemp(prefix="harness_ws_")
        (Path(ws) / "notes.md").write_text("# 笔记\n内容行\n", encoding="utf-8")
        llm = ScriptedLLM(calls + [("收工", [])])
        agent = Agent("main", "测试员", "测试", llm, ToolBox(ws),
                      PermissionGate(_noop), ApprovalQueue(_noop),
                      HookRunner(_noop, config={"hooks": {}}),
                      EventBus("err_test"), ws, mode="auto", max_turns=5)
        agent.run("任务")
        return [e for e in agent.bus.history if e["type"] == "tool_result"]

    def test_garbage_offset_surfaces_valueerror(self):
        outs = self._run_with([("读", [{"name": "read_file", "arguments": {
            "path": "notes.md", "offset": "abc"}}])])
        self.assertTrue(any("ValueError" in str(e["detail"].get("result", ""))
                            and e["detail"]["ok"] is False for e in outs),
                        "垃圾参数必须以工具结果身份回填给模型")

    def test_missing_content_surfaces_keyerror(self):
        outs = self._run_with([("写", [{"name": "write_file",
                                        "arguments": {"path": "x.md"}}])])
        self.assertTrue(any("KeyError" in str(e["detail"].get("result", ""))
                            for e in outs))


class TestRealModeE2E(unittest.TestCase):
    """第三阶段前置：用"有状态的假供应商"驱动场景 B 在真实 API 模式下
    跑完全链路——多轮主循环、并行 spawn（wire id 全链路）、MCP 工具、
    停止钩子、读前写后护栏。与 TestOpenAIWireProtocol 的差别：
    那个钉"单条协议"，这个钉"整场会话"。假供应商像真模型一样读上下文
    决定下一步，而非回放固定脚本。"""

    def _provider_decide(self, messages):
        """无状态决策：检查对话里已经发生过什么，提议下一步（OpenAI wire 格式）。
        注意：wire 格式的 tool 消息没有 name 字段——必须靠 tool_call_id 反查
        （这正是审计 F1 修复的价值：id 断裂时假供应商也无法工作）。"""
        import json as _json
        id2name = {}
        for m in messages:
            for tc in (m.get("tool_calls") or []):
                id2name[tc["id"]] = tc["function"]["name"]
        names = [id2name.get(m.get("tool_call_id"))
                 for m in messages if m["role"] == "tool"]
        task = next((m.get("content", "") for m in messages
                     if m["role"] == "user"), "")

        def call(wire_id, name, args):
            return {"id": wire_id, "type": "function",
                    "function": {"name": name,
                                 "arguments": _json.dumps(args, ensure_ascii=False)}}

        # 子代理会话：按任务书里的文章路径分流
        if "05-子代理" in task:
            if "mcp_library_read" not in names:
                return ("读文章", [call("srv_read_05", "mcp_library_read",
                        {"path": "01_ClaudeCode_Harness精读/"
                         "05-子代理与Task工具-上下文隔离的艺术.md", "limit": "60"})])
            return ("结论：Task 工具调用会启动一个完整子代理，"
                    "返回值 = 它的最后一条消息，过程不回流。", [])
        if "06-扩展机制" in task:
            if "mcp_library_read" not in names:
                return ("读文章", [call("srv_read_06", "mcp_library_read",
                        {"path": "01_ClaudeCode_Harness精读/"
                         "06-扩展机制-Hooks-Skills与自定义命令.md", "limit": "60"})])
            return ("结论：PreToolUse/Stop/SubagentStop/PreCompact 是确定性"
                    "代码拦截点，deny 理由会注入对话。", [])
        # 主会话：MCP 摸底 → 检索 → 并行派发 → 写报告
        if "mcp_library_outline" not in names:
            return ("摸底资料库", [call("srv_outline", "mcp_library_outline", {})])
        if "mcp_library_search" not in names:
            return ("检索子代理", [call("srv_search", "mcp_library_search",
                    {"query": "子代理", "max_results": "8"})])
        if "spawn_agent" not in names:
            article = "01_ClaudeCode_Harness精读/"
            return ("并行派发", [
                call("srv_spawn_1", "spawn_agent",
                     {"name": "研究员·子代理机制",
                      "prompt": f"阅读资料库文章 {article}"
                                "05-子代理与Task工具-上下文隔离的艺术.md"}),
                call("srv_spawn_2", "spawn_agent",
                     {"name": "研究员·扩展机制",
                      "prompt": f"阅读资料库文章 {article}"
                                "06-扩展机制-Hooks-Skills与自定义命令.md"})])
        ok_write = any(
            id2name.get(m.get("tool_call_id")) == "write_file"
            and str(m.get("content", "")).startswith("[成功]")
            for m in messages if m["role"] == "tool")
        if not ok_write:
            if "write_file" not in names:
                return ("汇总写报告", [call("srv_write", "write_file",
                        {"path": "report.md",
                         "content": "# 调研报告\n\n双子代理结论已收录。\n"})])
            if "read_file" not in names:   # 被读前写后护栏弹回 → 先读再写
                return ("按护栏先读", [call("srv_read_report", "read_file",
                        {"path": "report.md"})])
            return ("读过了，覆盖写入", [call("srv_write", "write_file",
                    {"path": "report.md",
                     "content": "# 调研报告\n\n双子代理结论已收录。\n"})])
        return ("调研完成", [])

    def test_scenario_b_full_loop_in_api_mode(self):
        import threading
        import json as _json
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from engine.llm import OpenAICompatLLM
        from engine.agent import Agent
        from engine.permissions import ApprovalQueue

        decide = self._provider_decide
        all_tool_ids = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = _json.loads(self.rfile.read(n))
                text, calls = decide(body["messages"])
                msg = {"role": "assistant", "content": text}
                if calls:
                    msg["tool_calls"] = calls
                for c in calls:
                    all_tool_ids.append(c["id"])
                data = _json.dumps({"choices": [{"message": msg}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            orch = Orchestrator(scenarios.SCENARIOS["B"], mode="auto",
                                llm_kind="api", pacing=0,
                                library_root=str(FIXTURE_ROOT),
                                seed_files=scenarios.SEED_FILES)
            # 注入指向假供应商的 LLM 工厂（等价于真实 api 模式的装配路径）
            def build_llm_with_fake_provider(toolbox):
                return OpenAICompatLLM(f"http://127.0.0.1:{srv.server_port}/v1",
                                       "key", "fake-provider", toolbox)
            orch._build_llm = build_llm_with_fake_provider
            orch.start()
            orch.thread.join(90)

            self.assertEqual(orch.status, "finished", orch.final_text)
            # ① 产物：报告落盘且是新写的（非种子旧文件蒙混）
            report = Path(orch.workspace) / "report.md"
            self.assertTrue(report.exists())
            self.assertIn("双子代理结论已收录",
                          report.read_text(encoding="utf-8"))
            # ② 并行双子代理：parent 协议 + 结论回流
            evs = orch.bus.history
            subs = {e["agent"] for e in evs if e["agent"].startswith("sub")}
            self.assertEqual(len(subs), 2)
            child = [e for e in evs if e["agent"].startswith("sub")]
            self.assertTrue(all(e["parent"] == "main" for e in child))
            self.assertEqual(sum(1 for e in evs if e["type"] == "subagent_done"), 2)
            # ③ wire id 全链路：所有回填的 tool id 都是服务端 id（无 c{n} 兜底）
            wire_ids = [e["detail"].get("result") and e for e in evs]
            tool_msgs_seen = [e["detail"]["tool"] for e in evs
                              if e["type"] == "tool_result"]
            self.assertIn("spawn_agent", tool_msgs_seen)
            self.assertIn("mcp_library_outline", tool_msgs_seen)
            # ④ 假供应商确实发出了并行 spawn 的两个 wire id
            self.assertIn("srv_spawn_1", all_tool_ids)
            self.assertIn("srv_spawn_2", all_tool_ids)
            # ⑤ 事件契约全量合规
            from engine.events import validate_event
            problems = []
            for ev in evs:
                problems += validate_event(ev)
            self.assertEqual(problems, [])
        finally:
            srv.shutdown()
            t.join(timeout=5)
            srv.server_close()


class TestFrontendContract(unittest.TestCase):
    """前端静态契约：每注册一种事件类型，前端常量模块必须有对应图标与分型文案，
    入口壳页面必须具备四视图切换 chip。"""

    def _js_object_keys(self, name):
        import re
        src = (LAB_ROOT / "web" / "js" / "constants.js").read_text(encoding="utf-8")
        m = re.search(r"(?:export\s+)?const\s+" + name + r"\s*=\s*\{(.*?)\};", src, re.S)
        self.assertIsNotNone(m, f"web/js/constants.js 里找不到 const {name}")
        return set(re.findall(r"(\w+):", m.group(1)))

    def test_icons_and_subtitles_cover_event_types(self):
        from engine.events import EVENT_TYPES
        for table in ("ICONS", "SUBTITLES"):
            keys = self._js_object_keys(table)
            missing = set(EVENT_TYPES) - keys
            self.assertEqual(missing, set(),
                             f"前端 {table} 缺事件类型: {missing}")

    def test_all_view_chips_present(self):
        html = (LAB_ROOT / "web" / "index.html").read_text(encoding="utf-8")
        for v in ("graph", "spiral", "lanes", "waterfall"):
            self.assertIn(f'data-view="{v}"', html, f"缺视图切换 chip: {v}")


class TestRunRetention(unittest.TestCase):
    """runs 目录保留策略：超出 keep 的最旧运行连同产物一起删除。"""

    def test_prune_keeps_newest_and_rebuilds_index(self):
        prev = os.environ.get("AGENT_LAB_KEEP_RUNS")
        os.environ["AGENT_LAB_KEEP_RUNS"] = "3"
        try:
            # 伪造 5 场历史运行（jsonl + workspace + 评分）
            import time as _t
            for i in range(5):
                rid = f"run_00000{i}_test"
                jsonl = _TMP_RUNS / f"{rid}.jsonl"
                jsonl.write_text('{"type": "run_end"}\n', encoding="utf-8")
                (_TMP_RUNS / rid / "workspace").mkdir(parents=True, exist_ok=True)
                (_TMP_RUNS / rid / "workspace" / "f.txt").write_text("x", encoding="utf-8")
                _t.sleep(0.01)
            orch = Orchestrator(scenarios.SCENARIOS["A"], mode="auto",
                                llm_kind="mock", pacing=0,
                                library_root=str(FIXTURE_ROOT),
                                seed_files=scenarios.SEED_FILES)
            orch.start()
            orch.thread.join(30)
            remaining = sorted(f.stem for f in _TMP_RUNS.glob("run_*.jsonl"))
            # keep=3：最旧的 000000/000001 被删（连同 workspace），000002-4
            # 保留，再加当前运行自身 = 4 个文件
            self.assertNotIn("run_000000_test", remaining)
            self.assertNotIn("run_000001_test", remaining)
            self.assertIn("run_000004_test", remaining)
            self.assertFalse((_TMP_RUNS / "run_000000_test" / "workspace").exists())
            # 新建的本场运行自身不受影响
            self.assertIn(orch.run_id, remaining)
            idx = json.loads((_TMP_RUNS / "index.json").read_text(encoding="utf-8"))
            idx_ids = {e["run_id"] for e in idx}
            self.assertTrue(idx_ids <= set(remaining), "索引指向了已删除的运行")
        finally:
            if prev is None:
                os.environ.pop("AGENT_LAB_KEEP_RUNS", None)
            else:
                os.environ["AGENT_LAB_KEEP_RUNS"] = prev


class TestDefaultModeAPIApproval(unittest.TestCase):
    """default 模式 + API 装配的审批闭环（审计 F3 的端到端回归）：
    假供应商提议未命中白名单的 bash → 审批队列挂起 → 测试注入批准 →
    工具执行 → 正常收工。"""

    def test_default_mode_approval_loop_with_api(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from engine.llm import OpenAICompatLLM
        from engine.agent import Agent
        from engine.permissions import ApprovalQueue

        state = {"round": 0, "approved": None}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n))
                state["round"] += 1
                if state["round"] == 1:
                    msg = {"role": "assistant", "content": None, "tool_calls": [
                        {"id": "srv_bash", "type": "function",
                         "function": {"name": "run_bash",
                                      "arguments": '{"command": "type notes.md"}'}}]}
                else:
                    msg = {"role": "assistant", "content": "done"}
                data = json.dumps({"choices": [{"message": msg}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            ws = tempfile.mkdtemp(prefix="harness_ws_")
            (Path(ws) / "notes.md").write_text("# 笔记\n", encoding="utf-8")
            bus = EventBus("approval_test")
            toolbox = ToolBox(ws)
            llm = OpenAICompatLLM(f"http://127.0.0.1:{srv.server_port}/v1",
                                  "k", "m", toolbox)
            agent = Agent("main", "测试员", "测试", llm, toolbox,
                          PermissionGate(_noop), ApprovalQueue(_noop),
                          HookRunner(_noop, config={"hooks": {}}),
                          bus, ws, mode="default", max_turns=5)
            threading.Thread(target=lambda: _auto_approve(bus, agent), daemon=True).start()
            final = agent.run("读 notes.md")
            self.assertEqual(final, "done")
            approved = [e for e in bus.history if e["type"] == "approval_decision"]
            self.assertTrue(approved and approved[0]["detail"]["allow"])
            ok_result = [e for e in bus.history if e["type"] == "tool_result"
                         and e["detail"].get("tool") == "run_bash"
                         and e["detail"].get("ok")]
            self.assertTrue(ok_result, "批准后工具必须真的执行")
        finally:
            srv.shutdown()
            t.join(timeout=5)
            srv.server_close()


def _auto_approve(bus, agent):
    """审批消费者替身：看到审批请求后自动批准（模拟 Web 审批台/CLI 消费者）。"""
    import time as _t
    for _ in range(100):
        pend = agent.approvals.pending_list()
        if pend:
            agent.approvals.resolve(pend[0]["approval_id"], "allow", "自动批准")
            return
        _t.sleep(0.05)


class TestStopMidRun(unittest.TestCase):
    """运行中途停止：provider 在看到检索结果时按下停止——
    agent 应在下一轮循环顶部退出，reason=stopped。"""

    def test_stop_mid_run(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from engine.llm import OpenAICompatLLM

        orch_holder = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n))
                tools = [m.get("tool_call_id") for m in body["messages"]
                         if m["role"] == "tool"]
                if "srv_search" in tools:
                    orch_holder["orch"].stop()
                    msg = {"role": "assistant", "content": None, "tool_calls": [
                        {"id": "srv_more", "type": "function",
                         "function": {"name": "mcp_library_search",
                                      "arguments": '{"query": "x"}'}}]}
                elif "srv_outline" not in tools:
                    msg = {"role": "assistant", "content": None, "tool_calls": [
                        {"id": "srv_outline", "type": "function",
                         "function": {"name": "mcp_library_outline",
                                      "arguments": "{}"}}]}
                else:
                    msg = {"role": "assistant", "content": None, "tool_calls": [
                        {"id": "srv_search", "type": "function",
                         "function": {"name": "mcp_library_search",
                                      "arguments": '{"query": "子代理"}'}}]}
                data = json.dumps({"choices": [{"message": msg}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            orch = Orchestrator(scenarios.SCENARIOS["B"], mode="auto",
                                llm_kind="api", pacing=0,
                                library_root=str(FIXTURE_ROOT),
                                seed_files=scenarios.SEED_FILES)
            orch_holder["orch"] = orch

            def build(toolbox):
                from engine.llm import OpenAICompatLLM
                return OpenAICompatLLM(
                    f"http://127.0.0.1:{srv.server_port}/v1", "k", "m", toolbox)
            orch._build_llm = build
            orch.start()
            orch.thread.join(30)
            ends = [e for e in orch.bus.history if e["type"] == "run_end"]
            self.assertEqual(ends[-1]["detail"]["reason"], "stopped")
            self.assertIn("被用户停止", orch.final_text)
        finally:
            srv.shutdown()
            t.join(timeout=5)
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
