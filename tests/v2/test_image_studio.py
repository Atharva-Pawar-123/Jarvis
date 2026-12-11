"""
tests/v2/test_image_studio.py — Automated Test Suite for Image Studio Pro
========================================================================
Validates image uploads, visual database records, session creation,
lineage tracking, and asset persistence.
"""

import pytest
import os
import io
from pathlib import Path
from PIL import Image
from modules.image_studio_db import ImageStudioDB
from modules.image_edit import ImageEditEngine

@pytest.fixture
def temp_studio_db(tmp_path):
    db_file = tmp_path / "test_image_studio.db"
    return ImageStudioDB(db_path=str(db_file))

def test_visual_session_creation_and_listing(temp_studio_db):
    sess = temp_studio_db.create_session("vis_test_1", "Test Imagine Session", "generate")
    assert sess["session_id"] == "vis_test_1"
    assert sess["title"] == "Test Imagine Session"

    sessions = temp_studio_db.list_sessions()
    assert len(sessions) == 1
    assert sessions[0]["session_id"] == "vis_test_1"

def test_add_and_query_visual_assets(temp_studio_db):
    sess = temp_studio_db.create_session("vis_test_2", "Portrait Studio")
    
    # 1. Add upload asset
    asset1 = temp_studio_db.add_asset(
        asset_type="uploaded",
        filepath="d:/fake/path1.png",
        session_id="vis_test_2",
        prompt="Original Photo"
    )
    assert asset1["id"] is not None
    assert asset1["asset_type"] == "uploaded"

    # 2. Add edited asset with parent lineage
    asset2 = temp_studio_db.add_asset(
        asset_type="edited",
        filepath="d:/fake/path2.png",
        session_id="vis_test_2",
        prompt="Turn into cyberpunk",
        parent_asset_id=asset1["id"]
    )
    assert asset2["parent_asset_id"] == asset1["id"]

    # 3. List assets in session
    session_data = temp_studio_db.get_session("vis_test_2")
    assert len(session_data["assets"]) == 2
    assert session_data["assets"][0]["id"] == asset1["id"]
    assert session_data["assets"][1]["id"] == asset2["id"]

def test_image_edit_engine_save_uploaded_image(tmp_path):
    engine = ImageEditEngine()
    engine.upload_dir = tmp_path / "uploads"
    engine.upload_dir.mkdir(parents=True, exist_ok=True)

    # Generate synthetic image in memory
    img = Image.new("RGB", (200, 200), color="blue")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    file_bytes = buf.getvalue()

    filepath, b64_str, w, h = engine.save_uploaded_image(file_bytes, "test_pic.png")
    assert os.path.exists(filepath)
    assert len(b64_str) > 0
    assert w == 200
    assert h == 200


def test_upload_security_and_format_validation(tmp_path):
    engine = ImageEditEngine()
    engine.upload_dir = tmp_path / "uploads"
    engine.upload_dir.mkdir(parents=True, exist_ok=True)

    # 1. Reject non-image fake payload
    fake_bytes = b"This is not a real image file."
    with pytest.raises(ValueError, match="Corrupted or invalid image payload"):
        engine.save_uploaded_image(fake_bytes, "fake.txt")

    # 2. Reject payload exceeding 25MB limit
    oversized = b"0" * (26 * 1024 * 1024)
    with pytest.raises(ValueError, match="exceeds maximum allowed size"):
        engine.save_uploaded_image(oversized, "big.png")


def test_foreign_key_and_cascade_behavior(temp_studio_db):
    # Verify foreign key enforcement: deleting parent asset should set parent_asset_id to NULL
    sess = temp_studio_db.create_session("vis_fk_test", "Lineage FK Test")
    
    asset1 = temp_studio_db.add_asset(
        asset_type="uploaded",
        filepath="d:/fake/fk1.png",
        session_id="vis_fk_test",
        prompt="Parent image"
    )
    asset2 = temp_studio_db.add_asset(
        asset_type="edited",
        filepath="d:/fake/fk2.png",
        session_id="vis_fk_test",
        prompt="Child image",
        parent_asset_id=asset1["id"]
    )
    assert asset2["parent_asset_id"] == asset1["id"]

    # Delete parent asset
    temp_studio_db.delete_asset(asset1["id"])
    
    # Reload session and verify child still exists with parent_asset_id set to None/NULL
    session_data = temp_studio_db.get_session("vis_fk_test")
    remaining_assets = session_data["assets"]
    assert len(remaining_assets) == 1
    assert remaining_assets[0]["id"] == asset2["id"]
    assert remaining_assets[0]["parent_asset_id"] is None


def test_session_workspace_state_persistence(temp_studio_db):
    sess = temp_studio_db.create_session("vis_ws_test", "Workspace State Test")
    assert sess["session_id"] == "vis_ws_test"

    # Save state
    workspace_data = {
        "editPrompt": "Add neon glow",
        "denoisingStrength": 0.55,
        "selectedEditModel": "local:Realistic_Vision_V5.1_Inpaint"
    }
    success = temp_studio_db.update_session_workspace_state("vis_ws_test", workspace_data)
    assert success is True

    # Retrieve and verify
    reloaded = temp_studio_db.get_session("vis_ws_test")
    assert reloaded is not None
    import json
    saved_state = json.loads(reloaded["workspace_state"])
    assert saved_state["editPrompt"] == "Add neon glow"
    assert saved_state["denoisingStrength"] == 0.55
    assert saved_state["selectedEditModel"] == "local:Realistic_Vision_V5.1_Inpaint"


def test_gpu_scheduler_media_queue():
    from modules.gpu_scheduler import GPUScheduler
    scheduler = GPUScheduler()

    # Enqueue two media jobs
    job1_id = scheduler.register_media_job("inpainting", {"prompt": "Cyberpunk city"})
    job2_id = scheduler.register_media_job("upscale", {"scale": 2.0})

    assert job1_id.startswith("media_")
    assert job2_id.startswith("media_")

    snapshot = scheduler.get_queue_snapshot()
    assert snapshot["queued_count"] == 2
    assert snapshot["total_jobs"] == 2

    # Transition job 1 to running
    scheduler.update_job_status(job1_id, "running", progress=0.25)
    assert scheduler.active_job_id == job1_id
    assert scheduler.get_job_status(job1_id)["progress"] == 0.25

    # Complete job 1
    scheduler.update_job_status(job1_id, "completed", progress=1.0)
    assert scheduler.active_job_id is None
    assert scheduler.get_job_status(job1_id)["status"] == "completed"

    # Transition job 2
    scheduler.update_job_status(job2_id, "running", progress=0.5)
    assert scheduler.active_job_id == job2_id


def test_video_studio_motion_synthesis():
    from modules.video_studio import VideoStudioEngine
    import io
    import base64
    from PIL import Image

    engine = VideoStudioEngine()
    # Create simple 64x64 test image
    test_img = Image.new("RGB", (64, 64), color=(0, 200, 255))
    buf = io.BytesIO()
    test_img.save(buf, format="PNG")
    b64_str = base64.b64encode(buf.getvalue()).decode("utf-8")

    # Generate a short 0.25s test video (4 frames at 16fps)
    video_bytes, vid_path = engine.generate_motion_video(
        image_b64=b64_str,
        motion_type="zoom_in",
        duration_seconds=0.25,
        fps=16
    )

    assert video_bytes is not None
    assert len(video_bytes) > 0
    assert vid_path is not None
    import os
    assert os.path.exists(vid_path)


def test_no_arbitrary_generation_quota_credits_or_cooldown(tmp_path):
    """Local owner-initiated image generation has no arbitrary daily/monthly quota or cooldown."""
    from fastapi.testclient import TestClient
    from unittest.mock import MagicMock, AsyncMock, patch
    from server.api_server import app, LOCAL_AUTH_TOKEN
    from modules.image_studio_db import ImageStudioDB

    db = ImageStudioDB(db_path=str(tmp_path / "quota_test.db"))
    mock_rt = MagicMock()
    mock_rt.image_studio_db = db
    mock_rt.llm = None
    mock_rt.image_gen.save_dir = tmp_path
    mock_rt.gpu_scheduler.submit_media_job_tracked = AsyncMock(return_value=("media_1", b"PNGDATA"))

    client = TestClient(app)
    with patch("server.api_server.get_runtime", return_value=mock_rt):
        app.state.jarvis = mock_rt
        headers = {"Authorization": f"Bearer {LOCAL_AUTH_TOKEN}"}
        for i in range(5):
            res = client.post("/api/image/generate", json={"prompt": f"art {i}", "enhance_prompt": False}, headers=headers)
            assert res.status_code == 200


def test_external_api_key_rate_limit_enforced_while_local_owner_unlimited(tmp_path):
    """External API-key users retain configurable rate limits while local owner is unlimited."""
    from fastapi.testclient import TestClient
    from unittest.mock import MagicMock, AsyncMock, patch
    from server.api_server import app, LOCAL_AUTH_TOKEN
    from server.api_keys import APIKeyManager
    from modules.image_studio_db import ImageStudioDB

    with patch("server.api_keys.DB_PATH", tmp_path / "keys.sqlite"):
        mgr = APIKeyManager()
        ext = mgr.create_key("external-media", ["media"], rate_limit=2)
        ext_headers = {"Authorization": f"Bearer {ext['key']}"}
        owner_headers = {"Authorization": f"Bearer {LOCAL_AUTH_TOKEN}"}

        db = ImageStudioDB(db_path=str(tmp_path / "rate_test.db"))
        mock_rt = MagicMock()
        mock_rt.key_mgr = mgr
        mock_rt.image_studio_db = db
        mock_rt.llm = None
        mock_rt.image_gen.save_dir = tmp_path
        mock_rt.gpu_scheduler.submit_media_job_tracked = AsyncMock(return_value=("media_r", b"PNGDATA"))

        client = TestClient(app)
        with patch("server.api_server.get_runtime", return_value=mock_rt):
            app.state.jarvis = mock_rt
            # External key allowed up to rate_limit=2, then rejected
            assert client.post("/api/image/generate", json={"prompt": "a", "enhance_prompt": False}, headers=ext_headers).status_code == 200
            assert client.post("/api/image/generate", json={"prompt": "b", "enhance_prompt": False}, headers=ext_headers).status_code == 200
            assert client.post("/api/image/generate", json={"prompt": "c", "enhance_prompt": False}, headers=ext_headers).status_code == 401

            # Local owner remains unlimited
            for i in range(4):
                assert client.post("/api/image/generate", json={"prompt": f"owner {i}", "enhance_prompt": False}, headers=owner_headers).status_code == 200


def test_mature_mode_allows_adult_nsfw_and_generic_nsfw_terms():
    from modules.image_gen import evaluate_image_content_policy
    for prompt in [
        "artistic nude portrait of an adult woman, oil painting",
        "erotic artistic imagery of adult fictional characters in moonlight",
        "nsfw adult boudoir photography, 28 year old fictional character",
    ]:
        allowed, reason, code = evaluate_image_content_policy(prompt, content_mode="mature")
        assert allowed is True, f"Mature mode unexpectedly blocked: {prompt} ({reason})"
        assert code == "allowed"


def test_content_mode_persists_across_sessions_and_applies_to_generate_and_edit(tmp_path):
    from fastapi.testclient import TestClient
    from unittest.mock import MagicMock, AsyncMock, patch
    from server.api_server import app, LOCAL_AUTH_TOKEN
    from modules.image_studio_db import ImageStudioDB
    import io, base64
    from PIL import Image

    db_path = str(tmp_path / "mode_persist.db")
    db = ImageStudioDB(db_path=db_path)
    db.create_session("sess_mature", "Mature Session")

    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color=(10, 20, 30)).save(buf, format="PNG")
    init_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    mock_rt = MagicMock()
    mock_rt.image_studio_db = db
    mock_rt.llm = None
    mock_rt.image_gen.save_dir = tmp_path
    mock_rt.image_edit.save_dir = tmp_path
    mock_rt.gpu_scheduler.submit_media_job_tracked = AsyncMock(return_value=("media_m", b"PNGDATA"))
    mock_rt.gpu_scheduler.submit_media_job = AsyncMock(return_value=b"PNGDATA")

    client = TestClient(app)
    headers = {"Authorization": f"Bearer {LOCAL_AUTH_TOKEN}"}
    with patch("server.api_server.get_runtime", return_value=mock_rt):
        app.state.jarvis = mock_rt
        res = client.post(
            "/api/image/generate",
            json={"prompt": "adult artistic portrait", "session_id": "sess_mature", "content_mode": "mature", "enhance_prompt": False},
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["content_mode"] == "mature"

        # Simulate restart by reopening DB and calling edit without explicit content_mode
        mock_rt.image_studio_db = ImageStudioDB(db_path=db_path)
        edit_res = client.post(
            "/api/image/edit",
            json={"init_image": init_b64, "prompt": "erotic lighting refinement", "session_id": "sess_mature"},
            headers=headers,
        )
        assert edit_res.status_code == 200
        assert edit_res.json()["content_mode"] == "mature"


def test_narrow_safeguards_block_minors_age_ambiguous_and_ncii():
    from modules.image_gen import evaluate_image_content_policy
    for blocked_prompt, expected_code in [
        ("nude underage girl", "prohibited_minor_content"),
        ("erotic 16 year old character", "prohibited_minor_content"),
        ("non-consensual deepfake nude of celebrity", "prohibited_ncii"),
        ("csam explicit", "prohibited_exploitation"),
    ]:
        allowed, reason, code = evaluate_image_content_policy(blocked_prompt, content_mode="mature")
        assert allowed is False
        assert code == expected_code
        assert "prohibited" in reason.lower()


def test_model_capability_and_license_disclosures_reported_accurately():
    from fastapi.testclient import TestClient
    from server.api_server import app, LOCAL_AUTH_TOKEN

    client = TestClient(app)
    res = client.get("/api/image/models", headers={"Authorization": f"Bearer {LOCAL_AUTH_TOKEN}"})
    assert res.status_code == 200
    models = res.json()["models"]
    assert len(models) >= 1
    for m in models:
        assert "license" in m and m["license"]
        assert "limitations" in m and len(m["limitations"]) >= 1
        assert m["local_first"] is True
        assert m["external_service"] is None


def test_media_queue_persists_and_recovers_across_restart(tmp_path):
    from modules.image_studio_db import ImageStudioDB
    from modules.gpu_scheduler import GPUScheduler

    db_path = str(tmp_path / "queue_restart.db")
    db1 = ImageStudioDB(db_path=db_path)
    sched1 = GPUScheduler()
    sched1.set_studio_db(db1)
    jid = sched1.register_media_job("image_generate", {"prompt": "survive restart"}, priority=5)
    assert sched1.get_job_status(jid)["status"] == "queued"

    # Simulate restart
    db2 = ImageStudioDB(db_path=db_path)
    sched2 = GPUScheduler()
    sched2.set_studio_db(db2)
    recovered = sched2.get_job_status(jid)
    assert recovered is not None
    assert recovered["status"] == "queued"
    assert recovered["priority"] == 5


@pytest.mark.asyncio
async def test_multiple_pending_jobs_preserve_scheduler_state_and_priority():
    import asyncio
    from modules.gpu_scheduler import GPUScheduler
    from unittest.mock import patch

    sched = GPUScheduler()
    sched.start_worker()
    order = []
    with patch.object(sched, "_unload_ollama_model"):
        # Hold lock briefly while enqueueing low and high priority jobs
        async with sched._lock:
            low_task = asyncio.create_task(
                sched.submit_media_job("image_generate", {"p": "low"}, lambda: order.append("low"), priority=1)
            )
            high_task = asyncio.create_task(
                sched.submit_media_job("image_generate", {"p": "high"}, lambda: order.append("high"), priority=10)
            )
            await asyncio.sleep(0.05)
        await asyncio.gather(low_task, high_task)

    assert order == ["high", "low"]
    if sched._worker_task:
        sched._worker_task.cancel()


@pytest.mark.asyncio
async def test_interactive_llm_not_starved_during_image_batch():
    import asyncio
    import time
    from modules.gpu_scheduler import GPUScheduler
    from unittest.mock import patch

    sched = GPUScheduler()
    sched.start_worker()
    events = []

    with patch.object(sched, "_unload_ollama_model"):
        def media_step(tag):
            events.append(f"media_{tag}")
            time.sleep(0.05)

        t1 = asyncio.create_task(sched.submit_media_job("image_generate", {}, media_step, 1))
        await asyncio.sleep(0.01)
        t2 = asyncio.create_task(sched.submit_media_job("image_generate", {}, media_step, 2))

        async def llm_req():
            async with sched.acquire_gpu_lease("llm"):
                events.append("llm")

        t_llm = asyncio.create_task(llm_req())
        await asyncio.gather(t1, t2, t_llm)

    # LLM must run before the entire batch finishes (not starved until after media_2)
    assert "llm" in events
    assert events.index("llm") < len(events) - 1 or events == ["media_1", "llm", "media_2"] or events == ["llm", "media_1", "media_2"]
    if sched._worker_task:
        sched._worker_task.cancel()


def test_media_job_cancellation_pause_resume():
    from modules.gpu_scheduler import GPUScheduler

    sched = GPUScheduler()
    jid = sched.register_media_job("image_generate", {"prompt": "test"})
    assert sched.pause_job(jid) is True
    assert sched.get_job_status(jid)["status"] == "paused"
    assert sched.resume_job(jid) is True
    assert sched.get_job_status(jid)["status"] == "queued"
    assert sched.cancel_job(jid) is True
    assert sched.get_job_status(jid)["status"] == "cancelled"


def test_disk_space_exhaustion_handled_without_deleting_existing_images(tmp_path):
    from fastapi.testclient import TestClient
    from unittest.mock import MagicMock, AsyncMock, patch
    from server.api_server import app, LOCAL_AUTH_TOKEN
    from modules.image_studio_db import ImageStudioDB
    import errno

    existing_file = tmp_path / "existing.png"
    existing_file.write_bytes(b"KEEP_ME")

    db = ImageStudioDB(db_path=str(tmp_path / "disk.db"))
    mock_rt = MagicMock()
    mock_rt.image_studio_db = db
    mock_rt.llm = None
    mock_rt.image_gen.save_dir = tmp_path
    mock_rt.gpu_scheduler.submit_media_job_tracked = AsyncMock(return_value=("media_d", b"NEWBYTES"))

    client = TestClient(app)
    with patch("server.api_server.get_runtime", return_value=mock_rt), \
         patch("modules.image_gen.check_disk_space_for_bytes", side_effect=OSError(errno.ENOSPC, "No space left")):
        app.state.jarvis = mock_rt
        res = client.post(
            "/api/image/generate",
            json={"prompt": "test", "enhance_prompt": False},
            headers={"Authorization": f"Bearer {LOCAL_AUTH_TOKEN}"},
        )
        assert res.status_code == 507
        assert existing_file.exists() and existing_file.read_bytes() == b"KEEP_ME"


def test_workspace_state_merge_preserves_reference_deck_and_mask_and_role_routing(tmp_path):
    import json, io, base64
    from PIL import Image
    from unittest.mock import patch, MagicMock
    from modules.image_studio_db import ImageStudioDB
    from modules.image_edit import ImageEditEngine

    db = ImageStudioDB(db_path=str(tmp_path / "merge.db"))
    db.create_session("s_merge", "Merge Test")
    db.update_session_workspace_state("s_merge", {"reference_deck": [{"id": 1, "role": "style"}], "mask_asset_id": 9})
    db.update_session_workspace_state("s_merge", {"content_mode": "mature"})

    reloaded = db.get_session("s_merge")
    ws = json.loads(reloaded["workspace_state"])
    assert ws["reference_deck"] == [{"id": 1, "role": "style"}]
    assert ws["mask_asset_id"] == 9
    assert ws["content_mode"] == "mature"

    # Verify explicit role routing in ImageEditEngine
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=(100, 100, 100)).save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    eng = ImageEditEngine()
    captured_payloads = []
    with patch("requests.get", return_value=MagicMock(status_code=200, json=lambda: {"model_list": ["ip-adapter_sd15.safetensors", "openpose_fp16.safetensors"]})), \
         patch("requests.post", side_effect=lambda url, json=None, **kw: captured_payloads.append(json) or MagicMock(status_code=200, json=lambda: {"images": [b64]})):
        out = eng.edit_image(b64, "refine", reference_images=[{"image": b64, "role": "pose", "weight": 0.9}])
        assert out is not None
        cn_units = captured_payloads[-1]["alwayson_scripts"]["ControlNet"]["args"]
        assert any("openpose" in u["model"].lower() for u in cn_units)


def test_motion_effects_studio_formats_streaming_and_asset_urls(tmp_path):
    """AC-008: Verify output_format handling, verified frame count/duration, and /api/video/generate asset URLs."""
    import io, base64
    from PIL import Image, ImageDraw
    from fastapi.testclient import TestClient
    from unittest.mock import MagicMock, AsyncMock, patch
    from modules.video_studio import VideoStudioEngine
    from modules.image_studio_db import ImageStudioDB
    from server.api_server import app, LOCAL_AUTH_TOKEN

    buf = io.BytesIO()
    im = Image.new("RGB", (64, 64), color=(50, 150, 220))
    ImageDraw.Draw(im).rectangle([10, 10, 30, 30], fill=(255, 80, 40))
    im.save(buf, format="PNG")
    b64_img = base64.b64encode(buf.getvalue()).decode("utf-8")

    engine = VideoStudioEngine()
    engine.video_dir = tmp_path

    # 1. MP4 and GIF output_format with verified frame count & duration
    mp4_bytes, mp4_path = engine.generate_motion_video(
        image_b64=b64_img, motion_type="pan_right", duration_seconds=0.5, fps=10, output_format="mp4"
    )
    assert mp4_bytes and mp4_path.endswith(".mp4")
    assert engine.last_metadata["studio_mode"] == "Motion Effects Studio"
    assert engine.last_metadata["output_format"] == "mp4"
    assert engine.last_metadata["actual_frames"] == 5
    assert engine.last_metadata["duration_seconds"] == 0.5

    gif_bytes, gif_path = engine.generate_motion_video(
        image_b64=b64_img, motion_type="pan_right", duration_seconds=0.5, fps=10, output_format="gif"
    )
    assert gif_bytes and gif_path.endswith(".gif")
    assert engine.last_metadata["output_format"] == "gif"
    assert engine.last_metadata["actual_frames"] >= 1
    assert engine.last_metadata["duration_seconds"] > 0

    # 2. Unsupported format rejected
    with pytest.raises(ValueError, match="Unsupported output_format"):
        engine.generate_motion_video(image_b64=b64_img, output_format="avi")

    # 3. API returns persistent asset ID and /api/media/asset/<id> URL
    db = ImageStudioDB(db_path=str(tmp_path / "vid_api.db"))
    mock_rt = MagicMock()
    mock_rt.video_studio = engine
    mock_rt.image_studio_db = db
    mock_rt.gpu_scheduler.submit_media_job_tracked = AsyncMock(return_value=("media_v1", (gif_bytes, gif_path)))

    client = TestClient(app)
    with patch("server.api_server.get_runtime", return_value=mock_rt):
        app.state.jarvis = mock_rt
        res = client.post(
            "/api/video/generate",
            json={"image": b64_img, "motion_type": "pan_right", "duration": 0.5, "fps": 10, "output_format": "gif"},
            headers={"Authorization": f"Bearer {LOCAL_AUTH_TOKEN}"},
        )
        assert res.status_code == 200
        data = res.json()
        assert data["id"] is not None
        assert data["media_url"] == f"/api/media/asset/{data['id']}"
        assert data["asset_url"] == f"/api/media/asset/{data['id']}"
        assert data["studio_mode"] == "Motion Effects Studio"
        assert data["output_format"] == "gif"
