"""Live non-mocked integration tests for JARVIS V3.2.1 (VAL-009)."""

import base64
import io
import os
import pytest
import requests
from PIL import Image

pytestmark = pytest.mark.integration

FASTAPI_URL = os.environ.get("JARVIS_API_URL", "http://127.0.0.1:8080")
OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
FORGE_URL = os.environ.get("SD_LOCAL_URL", "http://127.0.0.1:7860")


def _auth_headers():
    from server.api_server import LOCAL_AUTH_TOKEN
    return {"Authorization": f"Bearer {LOCAL_AUTH_TOKEN}"}


def test_mock_network_calls_bypassed_in_integration():
    """Verify mock_network_calls does not intercept requests in integration tests."""
    resp = requests.get(f"{FASTAPI_URL}/health", timeout=5)
    assert resp.status_code == 200
    data = resp.json()
    assert data.get("status") == "ok"
    assert "auth_required" in data or "uptime" in data


def test_live_ollama_and_fastapi_chat():
    tags = requests.get(f"{OLLAMA_URL}/api/tags", timeout=5)
    assert tags.status_code == 200
    res = requests.post(
        f"{FASTAPI_URL}/api/message",
        json={"session_id": "int_chat_1", "content": "Say hello in one short sentence."},
        headers=_auth_headers(),
        timeout=60,
    )
    assert res.status_code == 200
    assert res.json().get("response")


def test_live_image_studio_generate_and_edit():
    opts = requests.get(f"{FORGE_URL}/sdapi/v1/options", timeout=5)
    assert opts.status_code == 200
    gen_res = requests.post(
        f"{FASTAPI_URL}/api/image/generate",
        json={"prompt": "minimalist geometric cube", "steps": 6, "width": 512, "height": 512, "enhance_prompt": False},
        headers=_auth_headers(),
        timeout=120,
    )
    assert gen_res.status_code == 200
    img_b64 = gen_res.json()["image_base64"]
    edit_res = requests.post(
        f"{FASTAPI_URL}/api/image/edit",
        json={"init_image": img_b64, "prompt": "add blue lighting", "steps": 6},
        headers=_auth_headers(),
        timeout=120,
    )
    assert edit_res.status_code == 200
    assert edit_res.json().get("id") is not None


def test_live_autonomous_execution_and_cancellation():
    start_res = requests.post(
        f"{FASTAPI_URL}/api/workflows/goal",
        json={"goal": "Summarize local system status"},
        headers=_auth_headers(),
        timeout=15,
    )
    assert start_res.status_code == 200
    tid = start_res.json()["task_id"]
    cancel_res = requests.post(f"{FASTAPI_URL}/api/tasks/{tid}/cancel", headers=_auth_headers(), timeout=15)
    assert cancel_res.status_code == 200


def test_live_motion_effects_studio_video():
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=(10, 120, 220)).save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
    res = requests.post(
        f"{FASTAPI_URL}/api/video/generate",
        json={"image": b64, "motion_type": "zoom_in", "duration": 0.5, "fps": 10, "output_format": "mp4"},
        headers=_auth_headers(),
        timeout=60,
    )
    assert res.status_code == 200
    data = res.json()
    assert data["studio_mode"] == "Motion Effects Studio"
    assert data["id"] is not None
    assert data["media_url"] == f"/api/media/asset/{data['id']}"
