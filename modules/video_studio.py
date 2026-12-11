"""
modules/video_studio.py — Motion Effects Studio (Keyframe Camera Motion Engine)
===============================================================================
Implements local, deterministic keyframe camera motion synthesis (Pan, Zoom,
Drift) using OpenCV and PIL — positioned as Motion Effects Studio and kept
distinct from future neural Generative Video Studio backends.
"""

import io
import os
import cv2
import base64
import logging
import numpy as np
from pathlib import Path
from typing import Optional, Dict, Any, Tuple
from PIL import Image

import config

logger = logging.getLogger(__name__)


class VideoStudioEngine:
    """Motion Effects Studio engine for deterministic keyframe camera motion."""

    SUPPORTED_FORMATS = ("mp4", "webm", "gif")
    STUDIO_MODE = "Motion Effects Studio"

    def __init__(self):
        storage_base = getattr(config, "STORAGE_DIR", Path(config.BASE_DIR) / "storage")
        self.video_dir = storage_base / "videos"
        self.video_dir.mkdir(parents=True, exist_ok=True)
        self.last_metadata: Dict[str, Any] = {}

    def _compute_frame(
        self,
        base_frame: np.ndarray,
        w: int,
        h: int,
        motion_type: str,
        i: int,
        total_frames: int,
    ) -> np.ndarray:
        t = i / float(total_frames)
        ease_t = 0.5 * (1 - np.cos(np.pi * t))

        if motion_type == "zoom_in":
            zoom_factor = 1.0 + (0.25 * ease_t)
            crop_w = int(w / zoom_factor)
            crop_h = int(h / zoom_factor)
            x1 = (w - crop_w) // 2
            y1 = (h - crop_h) // 2
            cropped = base_frame[y1:y1 + crop_h, x1:x1 + crop_w]
            return cv2.resize(cropped, (w, h), interpolation=cv2.INTER_CUBIC)

        if motion_type == "zoom_out":
            zoom_factor = 1.25 - (0.25 * ease_t)
            crop_w = int(w / zoom_factor)
            crop_h = int(h / zoom_factor)
            x1 = (w - crop_w) // 2
            y1 = (h - crop_h) // 2
            cropped = base_frame[y1:y1 + crop_h, x1:x1 + crop_w]
            return cv2.resize(cropped, (w, h), interpolation=cv2.INTER_CUBIC)

        if motion_type == "pan_right":
            shift = int(w * 0.15 * ease_t)
            M = np.float32([[1, 0, -shift], [0, 1, 0]])
            return cv2.warpAffine(base_frame, M, (w, h), borderMode=cv2.BORDER_REFLECT)

        if motion_type == "pan_left":
            shift = int(w * 0.15 * ease_t)
            M = np.float32([[1, 0, shift], [0, 1, 0]])
            return cv2.warpAffine(base_frame, M, (w, h), borderMode=cv2.BORDER_REFLECT)

        # cinematic_drift
        zoom_factor = 1.0 + (0.15 * ease_t)
        crop_w = int(w / zoom_factor)
        crop_h = int(h / zoom_factor)
        shift_x = int(w * 0.05 * np.sin(np.pi * t))
        x1 = max(0, min(w - crop_w, (w - crop_w) // 2 + shift_x))
        y1 = (h - crop_h) // 2
        cropped = base_frame[y1:y1 + crop_h, x1:x1 + crop_w]
        return cv2.resize(cropped, (w, h), interpolation=cv2.INTER_CUBIC)

    def generate_motion_video(
        self,
        image_b64: str,
        motion_type: str = "zoom_in",
        duration_seconds: float = 2.0,
        fps: int = 16,
        output_format: str = "mp4"
    ) -> Tuple[Optional[bytes], Optional[str]]:
        """
        Streams frame-by-frame camera motion encoding in Motion Effects Studio.
        Supports 'mp4', 'webm', and 'gif'. Verifies actual frame count and duration.
        Returns tuple of (video_bytes, absolute_filepath_str).
        """
        fmt = (output_format or "mp4").strip().lower().lstrip(".")
        if fmt not in self.SUPPORTED_FORMATS:
            raise ValueError(f"Unsupported output_format '{output_format}'. Expected one of {self.SUPPORTED_FORMATS}.")

        duration_seconds = max(0.25, min(10.0, float(duration_seconds)))
        fps = max(8, min(30, int(fps)))
        if "base64," in image_b64:
            image_b64 = image_b64.split("base64,")[1]

        try:
            raw_bytes = base64.b64decode(image_b64)
            img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
            orig_w, orig_h = img.size

            scale = min(1.0, 512 / max(orig_w, orig_h))
            w = max(16, int((orig_w * scale) // 16) * 16)
            h = max(16, int((orig_h * scale) // 16) * 16)
            img = img.resize((w, h), Image.Resampling.LANCZOS)
            base_frame = np.array(img)

            total_frames = max(1, int(round(duration_seconds * fps)))

            import datetime
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            out_path = self.video_dir / f"vid_{timestamp}.{fmt}"

            if fmt == "gif":
                first_pil = Image.fromarray(self._compute_frame(base_frame, w, h, motion_type, 0, total_frames))

                def _gif_stream():
                    for i in range(1, total_frames):
                        yield Image.fromarray(self._compute_frame(base_frame, w, h, motion_type, i, total_frames))

                first_pil.save(
                    str(out_path),
                    format="GIF",
                    save_all=True,
                    append_images=_gif_stream(),
                    duration=max(20, int(round(1000.0 / fps))),
                    loop=0,
                    optimize=False,
                )
                with Image.open(str(out_path)) as verify_img:
                    actual_frames = getattr(verify_img, "n_frames", 1)
                if actual_frames <= 0:
                    return None, None
            else:
                fourcc_code = "VP80" if fmt == "webm" else "mp4v"
                fourcc = cv2.VideoWriter_fourcc(*fourcc_code)
                writer = cv2.VideoWriter(str(out_path), fourcc, fps, (w, h))
                if not writer.isOpened() and fmt == "webm":
                    # Fallback to mp4v container if VP80 codec is unavailable in local OpenCV build
                    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
                    writer = cv2.VideoWriter(str(out_path), fourcc, fps, (w, h))
                if not writer.isOpened():
                    logger.error(f"Failed to open VideoWriter for {out_path}")
                    return None, None

                try:
                    for i in range(total_frames):
                        frame = self._compute_frame(base_frame, w, h, motion_type, i, total_frames)
                        bgr = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
                        writer.write(bgr)
                finally:
                    writer.release()

                if not out_path.exists() or out_path.stat().st_size == 0:
                    return None, None

                cap = cv2.VideoCapture(str(out_path))
                actual_frames = 0
                if cap.isOpened():
                    while True:
                        ret, _ = cap.read()
                        if not ret:
                            break
                        actual_frames += 1
                    cap.release()
                if actual_frames <= 0:
                    logger.warning(f"Generated video {out_path} failed decode validation.")
                    return None, None

            verified_duration = round(actual_frames / float(fps), 4)
            self.last_metadata = {
                "studio_mode": self.STUDIO_MODE,
                "output_format": fmt,
                "expected_frames": total_frames,
                "actual_frames": actual_frames,
                "fps": fps,
                "duration_seconds": verified_duration,
                "width": w,
                "height": h,
                "filepath": str(out_path),
            }
            return out_path.read_bytes(), str(out_path)

        except Exception as e:
            logger.error(f"Motion video synthesis failed: {e}", exc_info=True)
            return None, None
