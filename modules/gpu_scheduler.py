"""
modules/gpu_scheduler.py — Hardware-Aware VRAM & Model Resource Manager (V3.0.6)
================================================================================
Designed specifically for consumer GPUs (NVIDIA RTX 3050 6GB Laptop VRAM, 16GB RAM).
Enforces mutually exclusive execution rules and exclusive resource leases to prevent
CUDA Out-of-Memory crashes:
- Ollama LLM reasoning (qwen2.5:7b)
- Local Image Generation & Inpainting (SD Forge on port 7860)
- Local Vision models (llava:7b / moondream)
- Video motion synthesis & hardware upscaling

Features:
- True async FIFO task queue with worker serialization
- Exclusive lease context manager: `acquire_gpu_lease()`
- Dynamic model unloading via Ollama `keep_alive: 0`
- Safe cancellation & persistent job lifecycle tracking
"""

import logging
import asyncio
import gc
import threading
import requests
import uuid
from typing import Optional, Dict, Any, Callable, Tuple
from contextlib import asynccontextmanager, contextmanager

import config

logger = logging.getLogger(__name__)


class GPUScheduler:
    """Central GPU Resource Manager with real execution queue and exclusive leases."""

    def __init__(self):
        self.ollama_base = getattr(config, "OLLAMA_BASE_URL", "http://127.0.0.1:11434")
        self._lock = asyncio.Lock()
        self.active_vram_consumer: str = "llm"  # 'llm' | 'forge' | 'vision'
        self.active_job_id: Optional[str] = None
        self.jobs: Dict[str, Dict[str, Any]] = {}  # job_id -> metadata & state

        # Priority + FIFO Execution Queue
        self.media_queue: asyncio.PriorityQueue = asyncio.PriorityQueue()
        self._job_seq: int = 0
        self._llm_waiters: int = 0
        self._studio_db = None
        self._worker_task: Optional[asyncio.Task] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._sync_loop_thread: Optional[threading.Thread] = None
        self._sync_loop_ready = threading.Event()
        self._vram_consumers: Dict[str, Callable[[], None]] = {}

    def set_studio_db(self, studio_db: Any) -> None:
        """Attach ImageStudioDB for durable media job queue persistence & recovery."""
        self._studio_db = studio_db
        if studio_db and hasattr(studio_db, "recover_pending_media_jobs"):
            try:
                recovered = studio_db.recover_pending_media_jobs()
                for job in recovered:
                    jid = job["job_id"]
                    if jid not in self.jobs:
                        self.jobs[jid] = {
                            "id": jid,
                            "type": job["job_type"],
                            "status": job["status"],
                            "priority": job.get("priority", 0),
                            "progress": job.get("progress", 0.0),
                            "metadata": job.get("metadata", {}),
                            "error": job.get("error"),
                        }
            except Exception as e:
                logger.warning(f"Failed to recover media jobs from ImageStudioDB: {e}")

    def register_vram_consumer(self, name: str, unload_fn: Callable[[], None]) -> None:
        """Register an external VRAM consumer (e.g. CUDA speech model) for eviction."""
        self._vram_consumers[name] = unload_fn

    def unregister_vram_consumer(self, name: str) -> None:
        """Unregister a previously registered VRAM consumer."""
        self._vram_consumers.pop(name, None)

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        """Return a running event loop for sync-to-async GPU lease bridging."""
        if self._loop is not None and not self._loop.is_closed() and self._loop.is_running():
            return self._loop

        if self._sync_loop_thread is None or not self._sync_loop_thread.is_alive():
            self._sync_loop_ready.clear()

            def _runner():
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._loop = loop
                self._sync_loop_ready.set()
                loop.run_forever()

            self._sync_loop_thread = threading.Thread(
                target=_runner, name="gpu-scheduler-sync-loop", daemon=True
            )
            self._sync_loop_thread.start()
            self._sync_loop_ready.wait(timeout=5.0)

        assert self._loop is not None
        return self._loop

    def start_worker(self):
        """Starts the background sequential GPU worker."""
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            self._loop = None
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._process_media_queue())
            logger.info("GPUScheduler sequential media worker started.")

    async def _process_media_queue(self):
        """Sequential priority queue worker consuming GPU-intensive tasks with LLM yielding."""
        while True:
            try:
                _neg_pri, _seq, job_id, fn, args, kwargs, future = await self.media_queue.get()
                job_info = self.jobs.get(job_id, {})
                status = job_info.get("status", "queued")

                if status == "cancelled" or future.cancelled():
                    self.update_job_status(job_id, "cancelled", progress=job_info.get("progress", 0.0))
                    if not future.done():
                        future.cancel()
                    self.media_queue.task_done()
                    continue

                if status == "paused":
                    # Re-queue paused job after a brief yield so it isn't lost
                    self.media_queue.task_done()
                    await asyncio.sleep(0.1)
                    if self.jobs.get(job_id, {}).get("status") in ("paused", "queued"):
                        self._job_seq += 1
                        pri = int(self.jobs.get(job_id, {}).get("priority", 0))
                        await self.media_queue.put((-pri, self._job_seq, job_id, fn, args, kwargs, future))
                    continue

                # Yield to waiting interactive LLM requests before acquiring Forge lease
                if self._llm_waiters > 0:
                    await asyncio.sleep(0.05)

                self.active_job_id = job_id
                self.update_job_status(job_id, "running", progress=0.1)

                try:
                    async with self.acquire_gpu_lease("forge"):
                        if asyncio.iscoroutinefunction(fn):
                            result = await fn(*args, **kwargs)
                        else:
                            result = await asyncio.to_thread(fn, *args, **kwargs)

                    self.update_job_status(job_id, "completed", progress=1.0)
                    if not future.done():
                        future.set_result(result)
                except asyncio.CancelledError:
                    self.update_job_status(job_id, "cancelled", progress=0.0)
                    if not future.done():
                        future.cancel()
                    raise
                except Exception as exc:
                    logger.error(f"Media job {job_id} failed: {exc}", exc_info=True)
                    self.update_job_status(job_id, "failed", error=str(exc))
                    if not future.done():
                        future.set_exception(exc)
                finally:
                    self.active_job_id = None
                    self.media_queue.task_done()
                    if self._llm_waiters > 0:
                        await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Unexpected error in GPU media queue worker: {e}", exc_info=True)

    @asynccontextmanager
    async def acquire_gpu_lease(self, consumer: str = "forge"):
        """
        Exclusive lease context manager. Guarantees that only one GPU-heavy
        consumer runs at any moment, cleanly unparking/parking models.
        """
        try:
            running_loop = asyncio.get_running_loop()
            if self._loop is None or self._loop.is_closed():
                self._loop = running_loop
        except RuntimeError:
            pass

        is_llm = consumer == "llm"
        if is_llm:
            self._llm_waiters += 1
        try:
            async with self._lock:
                if is_llm:
                    self._llm_waiters = max(0, self._llm_waiters - 1)
                if consumer == "forge":
                    await self._free_vram_for_forge()
                elif consumer == "llm":
                    await self._restore_vram_for_llm()
                self.active_vram_consumer = consumer
                try:
                    yield
                finally:
                    # Release hook
                    pass
        except BaseException:
            if is_llm and not self._lock.locked():
                self._llm_waiters = max(0, self._llm_waiters - 1)
            raise

    @contextmanager
    def acquire_gpu_lease_sync(self, consumer: str = "llm"):
        """Synchronous bridge holding acquire_gpu_lease() for the full duration."""
        loop = self._ensure_loop()
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        if current_loop is loop:
            raise RuntimeError(
                "acquire_gpu_lease_sync() cannot be called on the GPU scheduler event-loop thread; "
                "dispatch synchronous LLM inference via asyncio.to_thread() or use acquire_gpu_lease() asynchronously."
            )

        cm = self.acquire_gpu_lease(consumer)
        asyncio.run_coroutine_threadsafe(cm.__aenter__(), loop).result()
        try:
            yield
        except BaseException as exc:
            asyncio.run_coroutine_threadsafe(
                cm.__aexit__(type(exc), exc, exc.__traceback__), loop
            ).result()
            raise
        else:
            asyncio.run_coroutine_threadsafe(cm.__aexit__(None, None, None), loop).result()

    async def _free_vram_for_forge(self):
        """Unload Ollama models and registered CUDA consumers before firing SD Forge."""
        if self.active_vram_consumer == "forge":
            return
        logger.info("GPU Scheduler: Freeing VRAM for Forge inference...")
        try:
            ollama_models = []
            for attr in ("PRIMARY_MODEL", "FAST_MODEL", "CODER_MODEL", "VISION_MODEL", "EMBED_MODEL"):
                model_name = getattr(config, attr, None)
                if model_name and model_name not in ollama_models:
                    ollama_models.append(model_name)
            for model in ollama_models:
                await asyncio.to_thread(self._unload_ollama_model, model)
        except Exception as e:
            logger.warning(f"Could not cleanly unload Ollama model: {e}")

        for name, unload_fn in list(self._vram_consumers.items()):
            try:
                await asyncio.to_thread(unload_fn)
            except Exception as e:
                logger.warning(f"Could not cleanly unload VRAM consumer '{name}': {e}")

        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass
        gc.collect()

    async def _restore_vram_for_llm(self):
        """Restores VRAM for Ollama LLM execution."""
        if self.active_vram_consumer == "llm":
            return
        logger.info("GPU Scheduler: Restoring VRAM for Primary LLM...")

    def _unload_ollama_model(self, model_name: str):
        """Calls Ollama generate with keep_alive=0 to immediately eject weights from VRAM."""
        try:
            url = f"{self.ollama_base}/api/generate"
            payload = {"model": model_name, "keep_alive": 0}
            requests.post(url, json=payload, timeout=3)
        except Exception:
            pass

    async def prepare_for_image_gen(self):
        """Backward-compatible helper."""
        async with self._lock:
            await self._free_vram_for_forge()
            self.active_vram_consumer = "forge"

    async def prepare_for_llm(self):
        """Backward-compatible helper."""
        async with self._lock:
            await self._restore_vram_for_llm()
            self.active_vram_consumer = "llm"

    def register_media_job(self, job_type: str, metadata: dict, priority: int = 0) -> str:
        """Enqueues a new media task into tracking and persists to SQLite if available."""
        job_id = f"media_{uuid.uuid4().hex[:8]}"
        self.jobs[job_id] = {
            "id": job_id,
            "type": job_type,
            "status": "queued",
            "priority": int(priority),
            "progress": 0.0,
            "metadata": metadata,
            "error": None
        }
        if self._studio_db and hasattr(self._studio_db, "enqueue_media_job"):
            try:
                self._studio_db.enqueue_media_job(job_id, job_type, metadata, status="queued", priority=int(priority))
            except Exception as e:
                logger.warning(f"Failed to persist media job {job_id}: {e}")
        return job_id

    async def submit_media_job_tracked(
        self,
        job_type: str,
        metadata: dict,
        fn: Callable,
        *args,
        job_id: Optional[str] = None,
        priority: int = 0,
        **kwargs,
    ) -> Tuple[str, Any]:
        """
        Submits a GPU task to the sequential priority media queue and returns (job_id, result).
        Guarantees a single job registration and Queue -> acquire -> execute -> release -> report.
        """
        self.start_worker()
        if job_id is None or job_id not in self.jobs:
            job_id = self.register_media_job(job_type, metadata, priority=priority)
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self._job_seq += 1
        await self.media_queue.put((-int(priority), self._job_seq, job_id, fn, args, kwargs, fut))
        result = await fut
        return job_id, result

    async def submit_media_job(
        self,
        job_type: str,
        metadata: dict,
        fn: Callable,
        *args,
        job_id: Optional[str] = None,
        priority: int = 0,
        **kwargs,
    ) -> Any:
        """
        Submits a GPU task to the sequential media queue and returns the computed result.
        Guarantees that inference runs strictly sequentially under the GPU lease.
        """
        _, result = await self.submit_media_job_tracked(
            job_type, metadata, fn, *args, job_id=job_id, priority=priority, **kwargs
        )
        return result

    def cancel_job(self, job_id: str) -> bool:
        """Mark a queued or paused media job as cancelled."""
        if job_id not in self.jobs:
            return False
        if self.jobs[job_id]["status"] in ("completed", "failed", "cancelled"):
            return False
        self.update_job_status(job_id, "cancelled", progress=self.jobs[job_id].get("progress", 0.0))
        return True

    def pause_job(self, job_id: str) -> bool:
        """Pause a queued media job."""
        if job_id not in self.jobs:
            return False
        if self.jobs[job_id]["status"] != "queued":
            return False
        self.update_job_status(job_id, "paused", progress=self.jobs[job_id].get("progress", 0.0))
        return True

    def resume_job(self, job_id: str) -> bool:
        """Resume a paused media job back to queued state."""
        if job_id not in self.jobs:
            return False
        if self.jobs[job_id]["status"] != "paused":
            return False
        self.update_job_status(job_id, "queued", progress=self.jobs[job_id].get("progress", 0.0))
        return True

    def update_job_status(self, job_id: str, status: str, progress: float = 0.0, error: Optional[str] = None):
        """Updates status and progress of a tracked media job and persists to SQLite."""
        if job_id in self.jobs:
            self.jobs[job_id]["status"] = status
            self.jobs[job_id]["progress"] = progress
            if error:
                self.jobs[job_id]["error"] = error
            if status == "running":
                self.active_job_id = job_id
            elif status in ("completed", "failed", "cancelled"):
                if self.active_job_id == job_id:
                    self.active_job_id = None
        if self._studio_db and hasattr(self._studio_db, "update_media_job"):
            try:
                self._studio_db.update_media_job(job_id, status=status, progress=progress, error=error)
            except Exception as e:
                logger.warning(f"Failed to update persisted media job {job_id}: {e}")

    def get_job_status(self, job_id: str) -> Optional[dict]:
        """Returns the current execution state of a media job."""
        return self.jobs.get(job_id)

    def get_queue_snapshot(self) -> dict:
        """Returns full queue health, pending count, and active job details."""
        active = self.jobs.get(self.active_job_id) if self.active_job_id else None
        queued = [j for j in self.jobs.values() if j.get("status") == "queued"]
        completed = [j for j in self.jobs.values() if j.get("status") in ("completed", "failed")]
        recent = list(self.jobs.values())[-10:]
        return {
            "active_job": active,
            "active_job_id": self.active_job_id,
            "queued_count": len(queued),
            "completed_count": len(completed),
            "total_jobs": len(self.jobs),
            "recent_jobs": recent,
            "jobs": recent,
            "active_vram_consumer": self.active_vram_consumer,
        }

    def get_gpu_telemetry(self) -> dict:
        """Reads GPU memory usage via nvidia-smi."""
        import subprocess
        try:
            res = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.used,memory.total,temperature.gpu", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=3
            )
            if res.returncode == 0:
                parts = [p.strip() for p in res.stdout.strip().split(",")]
                used = float(parts[0])
                total = float(parts[1])
                temp = float(parts[2]) if len(parts) > 2 else 0.0
                return {
                    "vram_used_mb": int(used),
                    "vram_total_mb": int(total),
                    "vram_percent": round((used / total) * 100, 1),
                    "gpu_temp_c": int(temp),
                    "active_consumer": self.active_vram_consumer
                }
        except Exception:
            pass

        return {
            "vram_used_mb": 0,
            "vram_total_mb": 6144,
            "vram_percent": 0.0,
            "gpu_temp_c": 0,
            "active_consumer": self.active_vram_consumer
        }
