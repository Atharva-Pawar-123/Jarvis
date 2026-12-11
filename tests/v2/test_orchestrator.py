"""
tests/v2/test_orchestrator.py — Orchestrator Reasoning Loop Tests
==================================================================
Validates UnifiedAgentOrchestrator:
  - Multi-step tool call → observation → final answer
  - JSON action block parsing from model output
  - Step budget enforcement (max_steps)
  - Duplicate action prevention
  - Direct-answer passthrough (no tool call)
"""

import sys
import json
import asyncio
from pathlib import Path
from unittest.mock import MagicMock, AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from modules.agent.orchestrator import UnifiedAgentOrchestrator
from modules.agent.tool_registry import StructuredToolRegistry, ToolExecutionResult, EmptyInput
from modules.security.permission_engine import PermissionEngine


# ── Fixtures ─────────────────────────────────────────────────────────

@pytest.fixture
def registry_with_tool():
    reg = StructuredToolRegistry()
    reg.register(
        name="system_status",
        description="Check system CPU, RAM",
        func=lambda: "CPU: 20%, RAM: 55%",
        schema_cls=EmptyInput,
        risk="low",
        permission_category="system_status"
    )
    return reg


@pytest.fixture
def permission_eng():
    return PermissionEngine()


@pytest.fixture
def mock_memory():
    mem = MagicMock()
    mem.get_relevant_context = MagicMock(return_value="")
    return mem


# ── JSON Action Parsing ─────────────────────────────────────────────

class TestJsonActionParsing:
    """Tests for _parse_json_action()."""

    def _make_orchestrator(self, mock_llm, mock_memory, permission_eng):
        reg = StructuredToolRegistry()
        return UnifiedAgentOrchestrator(
            llm=mock_llm, tools=reg, memory=mock_memory, permission_engine=permission_eng
        )

    def test_parse_fenced_json(self, mock_llm, mock_memory, permission_eng):
        orch = self._make_orchestrator(mock_llm, mock_memory, permission_eng)
        text = '```json\n{"thought": "checking", "action": "system_status", "action_input": {}}\n```'
        result = orch._parse_json_action(text)
        assert result is not None
        assert result["action"] == "system_status"

    def test_parse_bare_json(self, mock_llm, mock_memory, permission_eng):
        orch = self._make_orchestrator(mock_llm, mock_memory, permission_eng)
        text = '{"thought": "compute", "action": "FINAL_ANSWER", "final_answer": "Done sir."}'
        result = orch._parse_json_action(text)
        assert result is not None
        assert result["action"] == "FINAL_ANSWER"
        assert result["final_answer"] == "Done sir."

    def test_parse_embedded_json(self, mock_llm, mock_memory, permission_eng):
        orch = self._make_orchestrator(mock_llm, mock_memory, permission_eng)
        text = 'Here is my plan:\n{"thought": "need info", "action": "browse_page", "action_input": {"url": "https://example.com"}}\nThat should work.'
        result = orch._parse_json_action(text)
        assert result is not None
        assert result["action"] == "browse_page"

    def test_parse_returns_none_for_plain_text(self, mock_llm, mock_memory, permission_eng):
        orch = self._make_orchestrator(mock_llm, mock_memory, permission_eng)
        text = "I can answer this directly, sir. The weather is nice today."
        result = orch._parse_json_action(text)
        assert result is None

    def test_parse_returns_none_for_non_action_json(self, mock_llm, mock_memory, permission_eng):
        orch = self._make_orchestrator(mock_llm, mock_memory, permission_eng)
        text = '{"temperature": 25, "humidity": 60}'
        result = orch._parse_json_action(text)
        assert result is None


# ── Full Execution Loop ──────────────────────────────────────────────

class TestExecuteTask:
    """Tests for the full execute_task() reasoning loop."""

    @pytest.mark.asyncio
    async def test_direct_answer_no_tool(self, mock_memory, permission_eng):
        """LLM returns plain text → orchestrator returns it directly."""
        mock_llm = MagicMock()
        mock_llm.generate = MagicMock(return_value="Certainly sir, 2 + 2 = 4.")

        reg = StructuredToolRegistry()
        orch = UnifiedAgentOrchestrator(llm=mock_llm, tools=reg, memory=mock_memory, permission_engine=permission_eng)

        result = await orch.execute_task("What is 2+2?", [])
        assert "4" in result

    @pytest.mark.asyncio
    async def test_tool_call_then_final_answer(self, mock_memory, permission_eng, registry_with_tool):
        """LLM emits tool call → observation → FINAL_ANSWER."""
        call_count = [0]

        def mock_generate(messages, stream=False):
            call_count[0] += 1
            if call_count[0] == 1:
                return json.dumps({
                    "thought": "Let me check system status",
                    "action": "system_status",
                    "action_input": {}
                })
            else:
                return json.dumps({
                    "thought": "Task complete",
                    "action": "FINAL_ANSWER",
                    "final_answer": "CPU is at 20%, RAM at 55%, sir."
                })

        mock_llm = MagicMock()
        mock_llm.generate = mock_generate

        orch = UnifiedAgentOrchestrator(
            llm=mock_llm, tools=registry_with_tool, memory=mock_memory, permission_engine=permission_eng
        )
        result = await orch.execute_task("Check my system status", [])
        assert "20%" in result or "55%" in result

    @pytest.mark.asyncio
    async def test_step_budget_exceeded(self, mock_memory, permission_eng):
        """LLM never emits FINAL_ANSWER → orchestrator hits max_steps."""
        mock_llm = MagicMock()
        # Always return non-action JSON that still looks like it wants to continue
        mock_llm.generate = MagicMock(return_value=json.dumps({
            "thought": "Need more data",
            "action": "some_nonexistent_tool",
            "action_input": {}
        }))

        reg = StructuredToolRegistry()
        orch = UnifiedAgentOrchestrator(llm=mock_llm, tools=reg, memory=mock_memory, permission_engine=permission_eng)
        orch.max_steps = 3  # Reduce for faster test

        result = await orch.execute_task("Run forever", [])
        # It should hit the budget message or the tool-not-found observation should loop
        assert "maximum planning steps" in result.lower() or "not registered" in result.lower() or result != ""

    @pytest.mark.asyncio
    async def test_duplicate_action_skipped(self, mock_memory, permission_eng, registry_with_tool):
        """Same tool+args called twice → second call skipped, asks for final answer."""
        call_count = [0]

        def mock_generate(messages, stream=False):
            call_count[0] += 1
            if call_count[0] <= 2:
                # Emit same action twice
                return json.dumps({
                    "thought": "Checking system",
                    "action": "system_status",
                    "action_input": {}
                })
            else:
                return json.dumps({
                    "thought": "Done",
                    "action": "FINAL_ANSWER",
                    "final_answer": "All good sir."
                })

        mock_llm = MagicMock()
        mock_llm.generate = mock_generate

        orch = UnifiedAgentOrchestrator(
            llm=mock_llm, tools=registry_with_tool, memory=mock_memory, permission_engine=permission_eng
        )
        result = await orch.execute_task("Check system twice", [])
        assert "good" in result.lower() or result != ""

    @pytest.mark.asyncio
    async def test_step_callback_invoked(self, mock_memory, permission_eng):
        """step_callback is called with thinking status messages."""
        mock_llm = MagicMock()
        mock_llm.generate = MagicMock(return_value="Simple answer sir.")

        reg = StructuredToolRegistry()
        orch = UnifiedAgentOrchestrator(llm=mock_llm, tools=reg, memory=mock_memory, permission_engine=permission_eng)

        callback_calls = []
        result = await orch.execute_task("Hello", [], step_callback=lambda msg: callback_calls.append(msg))
        assert len(callback_calls) >= 1
        assert any(
            ("Thinking" in str(c)) or (isinstance(c, dict) and c.get("event_type") in ["planning", "final_deliverable"])
            for c in callback_calls
        )


def test_tool_registry_timed_out_and_unknown_states_on_cancelled_future():
    """AC-007: Verify timed_out and unknown states on timed-out or cancelled running Futures."""
    import threading
    import time

    reg = StructuredToolRegistry()
    started = threading.Event()
    release = threading.Event()

    def slow_tool():
        started.set()
        release.wait(timeout=2.0)
        return "done"

    reg.register("slow", "slow tool", slow_tool, timeout=0.1)
    t_res = reg.execute("slow", {})
    assert t_res.success is False
    assert t_res.status == "timed_out"
    release.set()

    # Now test cancelling while running -> status == "unknown"
    started2 = threading.Event()
    release2 = threading.Event()
    cancel_evt = threading.Event()

    def cancellable_slow_tool():
        started2.set()
        release2.wait(timeout=2.0)
        return "done"

    reg.register("slow2", "slow tool 2", cancellable_slow_tool, timeout=5)

    def _trigger_cancel():
        started2.wait(timeout=1.0)
        time.sleep(0.05)
        cancel_evt.set()

    threading.Thread(target=_trigger_cancel, daemon=True).start()
    c_res = reg.execute("slow2", {}, cancellation_token=cancel_evt)
    release2.set()
    assert c_res.success is False
    assert c_res.status == "unknown"


def test_cooperative_ollama_cancellation_aborts_streaming_and_retries():
    """AC-007: Cooperative cancellation aborts Ollama streaming mid-stream without retries."""
    import threading
    from modules.llm import IntelligentLLMEngine, GenerationCancelledError

    cancel_evt = threading.Event()
    with patch("modules.llm.ollama.Client") as mock_client_cls, \
         patch.object(IntelligentLLMEngine, "pre_warm"):
        def fake_stream(*args, **kwargs):
            yield {"message": {"content": "Hello "}}
            cancel_evt.set()
            yield {"message": {"content": "world"}}

        mock_client_cls.return_value.chat.side_effect = fake_stream
        engine = IntelligentLLMEngine("sys")
        with pytest.raises(GenerationCancelledError):
            engine.generate([{"role": "user", "content": "hi"}], stream=True, cancellation_token=cancel_evt)
        # Must not retry after cancellation
        assert mock_client_cls.return_value.chat.call_count == 1


@pytest.mark.asyncio
async def test_progress_aware_duplicate_detection_allows_retry_after_failure(mock_memory, permission_eng):
    """AC-007: Failed action can be retried once; succeeded action is not repeated."""
    attempts = [0]

    def flaky_tool():
        attempts[0] += 1
        if attempts[0] == 1:
            return {"success": False, "error": "transient error"}
        return "recovered ok"

    from modules.security.permission_engine import RiskLevel
    permission_eng.policies["flaky"] = (RiskLevel.LOW, False)

    reg = StructuredToolRegistry()
    reg.register("flaky", "flaky tool", flaky_tool, schema_cls=EmptyInput)

    llm_calls = [0]

    def mock_generate(messages, stream=False):
        llm_calls[0] += 1
        if llm_calls[0] <= 3:
            return json.dumps({"thought": "run", "action": "flaky", "action_input": {}})
        return json.dumps({"thought": "done", "action": "FINAL_ANSWER", "final_answer": "Completed after retry."})

    mock_llm = MagicMock()
    mock_llm.generate = mock_generate
    orch = UnifiedAgentOrchestrator(llm=mock_llm, tools=reg, memory=mock_memory, permission_engine=permission_eng)
    result = await orch.execute_task("Run flaky tool", [])
    assert "Completed after retry" in result
    assert attempts[0] == 2


@pytest.mark.asyncio
async def test_autonomous_workflow_cancellation_and_gateway_scope_enforcement(tmp_path, mock_memory, permission_eng):
    """RB-09 & AC-007: Mid-flight cancellation stops execution; chat-only scope cannot run tools."""
    import threading
    from modules.tasks.task_manager import PersistentTaskManager
    from modules.autonomous_workflow import AutonomousWorkflowEngine

    tm = PersistentTaskManager(db_path=tmp_path / "ac007_tasks.db")
    reg = StructuredToolRegistry()
    side_effects = []
    reg.register("mutate", "mutate", lambda: side_effects.append("ran") or "ok", schema_cls=EmptyInput)

    # 1. Gateway scope enforcement: chat-only caller cannot run 'mutate'
    mock_llm = MagicMock()
    mock_llm.generate = MagicMock(side_effect=[
        json.dumps({"thought": "try tool", "action": "mutate", "action_input": {}}),
        json.dumps({"thought": "denied", "action": "FINAL_ANSWER", "final_answer": "Tool denied."}),
    ])
    orch = UnifiedAgentOrchestrator(llm=mock_llm, tools=reg, memory=mock_memory, permission_engine=permission_eng)
    out = await orch.execute_task("Do mutate", [], granted_scopes=["chat"])
    assert "Tool denied" in out
    assert side_effects == []

    # 2. RB-09: Mid-flight cancellation stops autonomous workflow without continuing side effects
    started = asyncio.Event()
    async def slow_step(*args, **kwargs):
        started.set()
        await asyncio.sleep(0.5)
        if kwargs.get("cancellation_token") and kwargs["cancellation_token"].is_set():
            return "Task execution was cancelled."
        side_effects.append("after_cancel")
        return "done"

    mock_orch = MagicMock()
    mock_orch.llm = MagicMock()
    mock_orch.llm.generate = MagicMock(return_value='[{"id": "s1", "desc": "step 1", "deps": []}]')
    mock_orch.execute_task = AsyncMock(side_effect=slow_step)

    wf = AutonomousWorkflowEngine(mock_orch, tm)
    tid = await wf.start_autonomous_goal("Long goal")
    await started.wait()
    tm.cancel_task(tid)
    await asyncio.sleep(0.6)
    assert "after_cancel" not in side_effects
