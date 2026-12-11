"""Hardware validation tests for NVIDIA RTX 3050 Laptop GPU (VAL-010)."""

import os
import pytest
import torch

pytestmark = pytest.mark.hardware


def test_rtx3050_cuda_device_and_peak_allocation():
    """Verify CUDA GPU identity contains 'RTX 3050' and exercise peak memory stats."""
    assert torch.cuda.is_available(), "CUDA is not available in this Python environment."
    name = torch.cuda.get_device_name(0)
    assert "RTX 3050" in name, f"Expected RTX 3050 GPU, detected: {name}"
    props = torch.cuda.get_device_properties(0)
    assert props.total_memory > 0
    torch.cuda.reset_peak_memory_stats(0)
    t = torch.zeros((1024, 1024), device="cuda", dtype=torch.float16)
    del t
    torch.cuda.synchronize()
    peak = torch.cuda.max_memory_allocated(0)
    assert peak > 0
