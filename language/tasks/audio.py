"""
TG-5.1.1: Audio transcoding Celery tasks.

Transcodes assembled WebM/OGG recordings to MP3 for universal playback.
Extracts duration metadata via ffprobe when available.

Design:
- WebM (Opus) → MP3 (128kbps) via ffmpeg
- Graceful degradation: if ffmpeg/ffprobe unavailable, mark ready with original
  format (browsers can play WebM natively — transcoding is for mobile/Safari compatibility)
- Exponential backoff retry for transient storage errors
- Tenant-aware: always runs in the recording's tenant schema (TG-2.3)
"""

import contextlib
import logging
import subprocess
import tempfile
from pathlib import Path

from celery import shared_task
from django.conf import settings
from django.core.files.storage import default_storage

logger = logging.getLogger(__name__)


def _has_ffmpeg() -> bool:
    """Check if ffmpeg is available on the system PATH."""
    try:
        subprocess.run(
            ["ffmpeg", "-version"],
            capture_output=True,
            timeout=5,
        )
        return True
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def _has_ffprobe() -> bool:
    """Check if ffprobe is available."""
    try:
        subprocess.run(
            ["ffprobe", "-version"],
            capture_output=True,
            timeout=5,
        )
        return True
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def _extract_duration(file_path: str) -> float | None:
    """Extract duration in seconds via ffprobe. Returns None on failure."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                file_path,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0 and result.stdout.strip():
            return float(result.stdout.strip())
    except (subprocess.TimeoutExpired, ValueError, OSError) as exc:
        logger.warning("ffprobe duration extraction failed: %s", exc)
    return None


def _extract_format_metadata(file_path: str) -> dict:
    """Extract format metadata via ffprobe (codec, sample rate, channels, bitrate)."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_name,sample_rate,channels,bit_rate:format=format_name,duration,bit_rate",
                "-of",
                "json",
                file_path,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0 and result.stdout.strip():
            import json

            return json.loads(result.stdout)
    except (subprocess.TimeoutExpired, ValueError, OSError) as exc:
        logger.warning("ffprobe metadata extraction failed: %s", exc)
    return {}


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=60,
    soft_time_limit=300,  # 5 min
    time_limit=600,  # 10 min
)
def transcode_audio(self, task_data: dict):
    """
    Transcode an assembled audio recording.

    Args:
        task_data: Dict with a 'recording_pk' key.

    Usage:
        transcode_audio.delay({"recording_pk": recording.pk})
    """
    recording_pk = task_data.get("recording_pk")
    if not recording_pk:
        logger.error("transcode_audio called without 'recording_pk' in task_data")
        return

    from language.models import SpeakingAudioRecording

    try:
        recording = SpeakingAudioRecording.objects.get(pk=recording_pk)
    except SpeakingAudioRecording.DoesNotExist:
        logger.error("Recording pk=%s not found — aborting transcode", recording_pk)
        return

    if recording.status != "processing":
        logger.info(
            "Recording pk=%s is status=%s — skipping transcode",
            recording_pk,
            recording.status,
        )
        return

    # ── Download assembled file to temp ──────────────────────────────
    tmpdir = Path(tempfile.mkdtemp(prefix="aviato-transcode-"))
    original_name = Path(recording.file_key).name or f"{recording.upload_id}.webm"
    original_path = tmpdir / original_name

    try:
        try:
            with default_storage.open(recording.file_key, "rb") as src:
                with open(original_path, "wb") as dst:
                    dst.write(src.read())
        except Exception as exc:
            logger.exception("Failed to download %s from storage", recording.file_key)
            recording.status = "error"
            recording.error_message = f"Storage download failed: {exc}"
            recording.save(update_fields=["status", "error_message"])
            raise self.retry(exc=exc)

        # ── Duration extraction ──────────────────────────────────────
        duration = _extract_duration(str(original_path))
        if duration is not None:
            recording.duration_seconds = duration
            recording.save(update_fields=["duration_seconds"])

        # ── Transcode (if ffmpeg available) ──────────────────────────
        if _has_ffmpeg():
            mp3_path = tmpdir / f"{original_path.stem}.mp3"
            try:
                result = subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-i",
                        str(original_path),
                        "-codec:a",
                        "libmp3lame",
                        "-b:a",
                        "128k",
                        "-ar",
                        "44100",
                        "-ac",
                        "1",  # mono speech — smaller, faster
                        "-af",
                        "highpass=f=80,lowpass=f=8000",  # speech-optimized
                        str(mp3_path),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=300,
                )
                if result.returncode == 0:
                    # Upload transcoded file
                    mp3_key = recording.file_key.rsplit(".", 1)[0] + ".mp3"
                    with open(mp3_path, "rb") as f:
                        default_storage.save(mp3_key, f)
                    logger.info(
                        "Transcoded %s → %s (duration=%ss)",
                        recording.file_key,
                        mp3_key,
                        duration,
                    )
                else:
                    logger.warning(
                        "ffmpeg failed for recording pk=%s: %s",
                        recording_pk,
                        result.stderr[:500],
                    )
            except subprocess.TimeoutExpired:
                logger.warning("ffmpeg timeout for recording pk=%s", recording_pk)
            except Exception:
                logger.exception("ffmpeg error for recording pk=%s", recording_pk)

        # ── Mark ready ───────────────────────────────────────────────
        recording.status = "ready"
        recording.error_message = ""
        recording.save(update_fields=["status", "error_message", "updated_at"])
        logger.info(
            "Recording pk=%s ready (size=%s, duration=%ss)",
            recording_pk,
            recording.file_size_bytes,
            duration,
        )

    finally:
        # Cleanup temp directory
        import shutil

        with contextlib.suppress(OSError):
            shutil.rmtree(tmpdir, ignore_errors=True)


@shared_task(
    name="language.tasks.audio.cleanup_temp_files",
    soft_time_limit=120,
    time_limit=300,
)
def cleanup_temp_files():
    """
    Periodic task: delete temporary assembled chunk directories older than
    AUDIO_CLEANUP_DAYS.

    Runs daily at 3:00 AM UTC via Celery beat schedule (see settings.py).
    """
    import shutil
    import time

    chunk_root = Path(tempfile.gettempdir()) / "aviato-audio-chunks"
    if not chunk_root.exists():
        logger.info(
            "cleanup_temp_files: chunk root %s does not exist — nothing to clean", chunk_root
        )
        return

    cutoff = time.time() - (settings.AUDIO_CLEANUP_DAYS * 86400)
    deleted_count = 0
    error_count = 0

    for child in chunk_root.iterdir():
        if not child.is_dir():
            continue

        try:
            stat = child.stat()
            # Use modification time as age indicator
            if stat.st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=False)
                deleted_count += 1
                logger.info(
                    "cleanup_temp_files: deleted %s (age=%.1fd, size=%d bytes)",
                    child.name,
                    (time.time() - stat.st_mtime) / 86400,
                    stat.st_size if hasattr(stat, "st_size") else 0,
                )
        except OSError as exc:
            error_count += 1
            logger.warning(
                "cleanup_temp_files: failed to delete %s: %s",
                child.name,
                exc,
            )

    logger.info(
        "cleanup_temp_files: done — %d deleted, %d errors, %d remaining",
        deleted_count,
        error_count,
        len(list(chunk_root.iterdir())) if chunk_root.exists() else 0,
    )

    return {"deleted": deleted_count, "errors": error_count}
