"""
tests/v2/test_gpu_scheduler.py — GPU Scheduler & VRAM Telemetry Tests
=====================================================================
Validates GPUScheduler:
  - Active VRAM consumer state transitions (llm <-> forge)
  - Ollama model eviction call logic (keep_alive: 0)
  - Telemetry gathering via nvidia-smi fallback handling
"""

import sys
import asyncio
from pathlib import Path
from unittest.mock import patch, MagicMock
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from modules.gpu_scheduler import GPUScheduler


@pytest.fixture
def gpu_scheduler():
    return GPUScheduler()


class TestGPUSchedulerTransitions:
    @pytest.mark.asyncio
    async def test_initial_state(self, gpu_scheduler):
        assert gpu_scheduler.active_vram_consumer == "llm"

    @pytest.mark.asyncio
    async def test_prepare_for_image_gen(self, gpu_scheduler):
        with patch.object(gpu_scheduler, "_unload_ollama_model") as mock_unload:
            await gpu_scheduler.prepare_for_image_gen()
            assert gpu_scheduler.active_vram_consumer == "forge"
            # Should have attempted to unload models
            assert mock_unload.call_count >= 1

    @pytest.mark.asyncio
    async def test_prepare_for_image_gen_idempotent(self, gpu_scheduler):
        gpu_scheduler.active_vram_consumer = "forge"
        with patch.object(gpu_scheduler, "_unload_ollama_model") as mock_unload:
            await gpu_scheduler.prepare_for_image_gen()
            # Already in forge state, should not re-trigger unloads
            assert mock_unload.call_count == 0

    @pytest.mark.asyncio
    async def test_prepare_for_llm(self, gpu_scheduler):
        gpu_scheduler.active_vram_consumer = "forge"
        await gpu_scheduler.prepare_for_llm()
        assert gpu_scheduler.active_vram_consumer == "llm"


class TestGPUTelemetry:
    def test_telemetry_nvidia_smi_success(self, gpu_scheduler):
        mock_output = "2048, 6144, 55\n"
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout=mock_output)
            telemetry = gpu_scheduler.get_gpu_telemetry()
            assert telemetry["vram_used_mb"] == 2048
            assert telemetry["vram_total_mb"] == 6144
            assert telemetry["vram_percent"] == 33.3
            assert telemetry["gpu_temp_c"] == 55
            assert telemetry["active_consumer"] == gpu_scheduler.active_vram_consumer

    def test_telemetry_fallback_on_error(self, gpu_scheduler):
        with patch("subprocess.run", side_effect=FileNotFoundError):
            telemetry = gpu_scheduler.get_gpu_telemetry()
            assert telemetry["vram_used_mb"] == 0
            assert telemetry["vram_total_mb"] == 6144
            assert telemetry["vram_percent"] == 0.0
            assert telemetry["gpu_temp_c"] == 0


class TestGPULeaseAndLifecycle:
    def test_free_vram_unloads_all_ollama_and_cuda_consumers(self, gpu_scheduler):
        unloaded_speech = []
        gpu_scheduler.register_vram_consumer("stt_cuda", lambda: unloaded_speech.append("stt"))
        with patch.object(gpu_scheduler, "_unload_ollama_model") as mock_unload:
            asyncio.run(gpu_scheduler.prepare_for_image_gen())
            called_models = {c.args[0] for c in mock_unload.call_args_list}
            import config
            for attr in ("PRIMARY_MODEL", "FAST_MODEL", "CODER_MODEL", "VISION_MODEL", "EMBED_MODEL"):
                expected = getattr(config, attr, None)
                if expected:
                    assert expected in called_models
            assert unloaded_speech == ["stt"]

    @pytest.mark.asyncio
    async def test_llm_generate_holds_single_lease_across_cot_without_reentry(self, gpu_scheduler):
        import threading
        from modules.llm import IntelligentLLMEngine

        lease_events = []
        orig_acquire = gpu_scheduler.acquire_gpu_lease

        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def tracked_acquire(consumer="forge"):
            lease_events.append(("enter", consumer))
            async with orig_acquire(consumer):
                yield
            lease_events.append(("exit", consumer))

        gpu_scheduler.acquire_gpu_lease = tracked_acquire
        gpu_scheduler._loop = asyncio.get_running_loop()

        with patch("modules.llm.ollama.Client") as mock_client_cls, \
             patch.object(IntelligentLLMEngine, "pre_warm"):
            mock_client = mock_client_cls.return_value
            # CoT makes 3 internal _generate_blocking / _generate_streaming calls
            mock_client.chat.return_value = {"message": {"content": "<thinking>t</thinking>ACCEPT"}, "eval_count": 5}
            engine = IntelligentLLMEngine("sys", gpu_scheduler=gpu_scheduler)

            # Run generate(use_cot=True, stream=False) in a worker thread while event loop is running
            res = await asyncio.to_thread(
                engine.generate, [{"role": "user", "content": "hi"}], False, True
            )
            assert "ACCEPT" in res

        # Exactly one enter/exit pair for 'llm' despite multiple internal _generate_blocking calls
        assert lease_events == [("enter", "llm"), ("exit", "llm")]

    @pytest.mark.asyncio
    async def test_concurrent_llm_and_forge_serialize_under_single_lease(self, gpu_scheduler):
        import time
        from modules.llm import IntelligentLLMEngine

        gpu_scheduler._loop = asyncio.get_running_loop()
        gpu_scheduler.start_worker()
        timeline = []

        with patch("modules.llm.ollama.Client") as mock_client_cls, \
             patch.object(IntelligentLLMEngine, "pre_warm"), \
             patch.object(gpu_scheduler, "_unload_ollama_model"):
            def slow_chat(*args, **kwargs):
                timeline.append("llm_start")
                time.sleep(0.15)
                timeline.append("llm_end")
                return {"message": {"content": "ok"}, "eval_count": 2}

            mock_client_cls.return_value.chat.side_effect = slow_chat
            engine = IntelligentLLMEngine("sys", gpu_scheduler=gpu_scheduler)

            def forge_job():
                timeline.append("forge_start")
                time.sleep(0.05)
                timeline.append("forge_end")
                return b"img"

            llm_task = asyncio.create_task(
                asyncio.to_thread(engine.generate, [{"role": "user", "content": "hi"}], False)
            )
            await asyncio.sleep(0.02)
            forge_task = asyncio.create_task(
                gpu_scheduler.submit_media_job("image_generate", {}, forge_job)
            )
            await asyncio.gather(llm_task, forge_task)

        # Must not interleave: llm_end must precede forge_start
        assert timeline == ["llm_start", "llm_end", "forge_start", "forge_end"]
        if gpu_scheduler._worker_task:
            gpu_scheduler._worker_task.cancel()

    @pytest.mark.asyncio
    async def test_submit_media_job_tracked_registers_single_job_id(self, gpu_scheduler):
        gpu_scheduler.start_worker()
        job_id, result = await gpu_scheduler.submit_media_job_tracked(
            "video_synthesis", {"fps": 16}, lambda: (b"mp4", "out.mp4")
        )
        assert result == (b"mp4", "out.mp4")
        assert len(gpu_scheduler.jobs) == 1
        assert gpu_scheduler.get_job_status(job_id)["status"] == "completed"
        if gpu_scheduler._worker_task:
            gpu_scheduler._worker_task.cancel()

    @pytest.mark.asyncio
    async def test_event_loop_invocation_raises_explicit_error_instead_of_bypassing_lease(self, gpu_scheduler):
        from modules.llm import IntelligentLLMEngine

        gpu_scheduler._loop = asyncio.get_running_loop()
        with patch("modules.llm.ollama.Client"), patch.object(IntelligentLLMEngine, "pre_warm"):
            engine = IntelligentLLMEngine("sys", gpu_scheduler=gpu_scheduler)
            with pytest.raises(RuntimeError, match="event-loop thread"):
                engine.generate([{"role": "user", "content": "hi"}], stream=False)

    def test_pre_warm_coordinates_with_gpu_lease(self, gpu_scheduler):
        from modules.llm import IntelligentLLMEngine

        lease_events = []
        orig_acquire = gpu_scheduler.acquire_gpu_lease
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def tracked_acquire(consumer="forge"):
            lease_events.append(("enter", consumer))
            async with orig_acquire(consumer):
                yield
            lease_events.append(("exit", consumer))

        gpu_scheduler.acquire_gpu_lease = tracked_acquire

        with patch("modules.llm.ollama.Client") as mock_client_cls:
            with patch.object(IntelligentLLMEngine, "pre_warm"):
                engine = IntelligentLLMEngine("sys", gpu_scheduler=gpu_scheduler)
            engine.pre_warm()
            assert mock_client_cls.return_value.generate.call_count == 3
        assert lease_events == [("enter", "llm"), ("exit", "llm")]

    @pytest.mark.asyncio
    async def test_gpu_lease_released_on_exception_and_cancellation(self, gpu_scheduler):
        from modules.llm import IntelligentLLMEngine

        gpu_scheduler._loop = asyncio.get_running_loop()
        with patch("modules.llm.ollama.Client") as mock_client_cls, \
             patch.object(IntelligentLLMEngine, "pre_warm"), \
             patch("modules.llm.time.sleep"):
            mock_client_cls.return_value.chat.side_effect = ValueError("boom")
            engine = IntelligentLLMEngine("sys", gpu_scheduler=gpu_scheduler)

            with pytest.raises(RuntimeError, match="Ollama is unreachable"):
                await asyncio.to_thread(
                    engine.generate, [{"role": "user", "content": "hi"}], False
                )
            assert not gpu_scheduler._lock.locked()

        # Cancellation of a queued media task also leaves lock released
        gpu_scheduler.start_worker()
        with patch.object(gpu_scheduler, "_unload_ollama_model"):
            async def slow_fn():
                await asyncio.sleep(5)
                return b"x"

            task = asyncio.create_task(
                gpu_scheduler.submit_media_job("image_generate", {}, slow_fn)
            )
            await asyncio.sleep(0.05)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            if gpu_scheduler._worker_task:
                gpu_scheduler._worker_task.cancel()
                try:
                    await gpu_scheduler._worker_task
                except asyncio.CancelledError:
                    pass
            assert not gpu_scheduler._lock.locked()
