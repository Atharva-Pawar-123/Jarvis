"""Standalone RTX 3050 hardware validation runner with continuous nvidia-smi polling (VAL-010)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

REQUIRED_OLLAMA_MODELS = ("qwen2.5:7b", "qwen2.5:1.5b", "llava:7b", "nomic-embed-text")
REPORT_PATH = Path(__file__).resolve().parent / "hardware_validation_report.json"


def _poll_nvidia_smi(stop_evt: threading.Event, samples: list[dict]) -> None:
    while not stop_evt.is_set():
        try:
            res = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.used,memory.total",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if res.returncode == 0 and res.stdout.strip():
                parts = [p.strip() for p in res.stdout.strip().splitlines()[0].split(",")]
                samples.append({
                    "gpu_name": parts[0],
                    "vram_used_mb": int(float(parts[1])),
                    "vram_total_mb": int(float(parts[2])),
                    "timestamp": time.time(),
                })
        except Exception:
            pass
        stop_evt.wait(0.5)


def main() -> int:
    start_t = time.time()
    os.environ["JARVIS_TESTING"] = "0"

    report: dict = {
        "status": "UNVERIFIED",
        "gpu_identity": None,
        "cuda_available": False,
        "pytorch_total_vram_mb": None,
        "pytorch_peak_allocated_mb": None,
        "system_vram_total_mb": None,
        "system_vram_peak_used_mb": None,
        "system_vram_samples_count": 0,
        "ollama_available": False,
        "ollama_installed_models": [],
        "ollama_missing_models": list(REQUIRED_OLLAMA_MODELS),
        "forge_available": False,
        "model_load_unload_outcomes": [],
        "unavailable_prerequisites": [],
        "errors": [],
        "pytest_rc": None,
        "skipped_tests": 0,
        "duration_seconds": 0.0,
    }

    samples: list[dict] = []
    stop_evt = threading.Event()
    poller = threading.Thread(target=_poll_nvidia_smi, args=(stop_evt, samples), daemon=True)
    poller.start()

    try:
        # 1. PyTorch CUDA & RTX 3050 identity check
        try:
            import torch
            report["cuda_available"] = bool(torch.cuda.is_available())
            if report["cuda_available"]:
                name = torch.cuda.get_device_name(0)
                report["gpu_identity"] = name
                props = torch.cuda.get_device_properties(0)
                report["pytorch_total_vram_mb"] = round(props.total_memory / (1024 * 1024), 2)
                torch.cuda.reset_peak_memory_stats(0)
                if "RTX 3050" not in name:
                    report["errors"].append(f"Detected GPU '{name}' does not contain 'RTX 3050'.")
            else:
                report["unavailable_prerequisites"].append("PyTorch CUDA runtime unavailable (torch.cuda.is_available() is False)")
        except Exception as exc:
            report["errors"].append(f"PyTorch CUDA check failed: {exc}")

        # 2. Ollama /api/tags check
        try:
            with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                report["ollama_available"] = True
                installed = [m.get("name", "") for m in data.get("models", [])]
                report["ollama_installed_models"] = installed
                missing = [
                    req for req in REQUIRED_OLLAMA_MODELS
                    if not any(req in m for m in installed)
                ]
                report["ollama_missing_models"] = missing
                if missing:
                    report["unavailable_prerequisites"].append(f"Missing Ollama models: {missing}")
        except Exception as exc:
            report["unavailable_prerequisites"].append(f"Ollama service unreachable at 127.0.0.1:11434 ({exc})")

        # 3. Forge /sdapi/v1/options check
        try:
            with urllib.request.urlopen("http://127.0.0.1:7860/sdapi/v1/options", timeout=3) as resp:
                if resp.status == 200:
                    report["forge_available"] = True
                else:
                    report["unavailable_prerequisites"].append(f"SD WebUI Forge returned status {resp.status}")
        except Exception as exc:
            report["unavailable_prerequisites"].append(f"SD WebUI Forge unreachable at 127.0.0.1:7860 ({exc})")

        # 4. Run hardware pytest suite with NoSkip plugin
        class _SkipCounter:
            def __init__(self):
                self.skipped = 0

            def pytest_runtest_logreport(self, report):
                if report.skipped:
                    self.skipped += 1

        skip_plugin = _SkipCounter()
        rc = pytest.main(["-q", "-rs", "-m", "hardware", str(Path(__file__).resolve().parent)], plugins=[skip_plugin])
        report["pytest_rc"] = rc
        report["skipped_tests"] = skip_plugin.skipped

        if report["cuda_available"]:
            import torch
            report["pytorch_peak_allocated_mb"] = round(torch.cuda.max_memory_allocated(0) / (1024 * 1024), 4)
    finally:
        stop_evt.set()
        poller.join(timeout=2.0)

    if samples:
        report["system_vram_samples_count"] = len(samples)
        report["system_vram_total_mb"] = samples[0]["vram_total_mb"]
        report["system_vram_peak_used_mb"] = max(s["vram_used_mb"] for s in samples)
        if not report["gpu_identity"]:
            report["gpu_identity"] = f"{samples[0]['gpu_name']} (via nvidia-smi; PyTorch CUDA unavailable)"

    report["duration_seconds"] = round(time.time() - start_t, 3)

    all_ok = (
        report["cuda_available"]
        and "RTX 3050" in str(report["gpu_identity"] or "")
        and report["ollama_available"]
        and not report["ollama_missing_models"]
        and report["forge_available"]
        and report["pytest_rc"] == 0
        and report["skipped_tests"] == 0
        and not report["errors"]
        and not report["unavailable_prerequisites"]
    )
    report["status"] = "PASS" if all_ok else "UNVERIFIED"
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
