"""
TG-5.1.1: Production Audio Recording Pipeline — chunked upload + transcoding.

Design:
- Chunked upload: client splits audio into configurable chunks (256KB default),
  POSTs each with `upload_id`, `chunk_index`, `total_chunks`, and the binary blob.
- Assembly: final POST triggers server-side concatenation.
- Transcoding: Celery task converts assembled WebM → MP3 (playback compatibility)
  + extracts duration via ffprobe if available.
- Browser compatibility matrix logged (user_agent, browser, OS, device).
"""
import hashlib
import json
import os
import tempfile
import uuid
from pathlib import Path

from django.conf import settings
from django.core.files.storage import default_storage
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.response import Response

from language.models import SpeakingAudioRecording


# ── Chunked Upload ─────────────────────────────────────────────────────────

CHUNK_SIZE_BYTES = 256 * 1024  # 256 KB — tuned for browser MediaRecorder timeslice
ALLOWED_MIME_TYPES = {
    "audio/webm",
    "audio/webm;codecs=opus",
    "audio/ogg;codecs=opus",
    "audio/mp4",
    "audio/wav",
}
MAX_TOTAL_BYTES = 50 * 1024 * 1024  # 50 MB — ~10 min of high-quality speaking


def _chunk_dir(upload_id: str) -> Path:
    """Temporary directory for accumulating chunks before assembly."""
    path = Path(tempfile.gettempdir()) / "aviato-audio-chunks" / upload_id
    path.mkdir(parents=True, exist_ok=True)
    return path


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
def audio_chunk_upload(request):
    """
    Upload a single chunk of an audio recording.

    POST /api/audio/chunk/
    Fields:
        upload_id      — UUID v4 string (client generates, reused across chunks)
        chunk_index    — zero-based chunk number
        total_chunks   — total expected chunks (sent with final chunk)
        chunk          — binary audio blob (multipart file)
        attempt_id     — LanguageTestAttempt PK
        section_id     — LanguageTestSection PK
        mime_type      — MIME type of the audio (e.g. audio/webm)
        original_filename — optional hint (defaults to recording.webm)

    Response: {upload_id, chunks_received, total_chunks, status}
    """
    upload_id = request.data.get("upload_id")
    chunk_index = request.data.get("chunk_index")
    total_chunks = request.data.get("total_chunks")
    attempt_id = request.data.get("attempt_id")
    section_id = request.data.get("section_id")
    mime_type = request.data.get("mime_type", "audio/webm")
    chunk_file = request.FILES.get("chunk")

    # ── Validation ──────────────────────────────────────────────────
    if not all([upload_id, chunk_index is not None, attempt_id, section_id]):
        return Response(
            {"error": "upload_id, chunk_index, attempt_id, and section_id are required"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        chunk_index = int(chunk_index)
    except (ValueError, TypeError):
        return Response(
            {"error": "chunk_index must be an integer"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if chunk_file is None:
        return Response(
            {"error": "chunk file is required"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if mime_type not in ALLOWED_MIME_TYPES:
        return Response(
            {"error": f"Unsupported mime_type: {mime_type}. Allowed: {sorted(ALLOWED_MIME_TYPES)}"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    # ── Size guard ───────────────────────────────────────────────────
    chunk_dir = _chunk_dir(upload_id)
    existing_total = sum(
        f.stat().st_size for f in chunk_dir.iterdir() if f.is_file()
    )
    if existing_total + (chunk_file.size or 0) > MAX_TOTAL_BYTES:
        return Response(
            {"error": f"Total upload exceeds {MAX_TOTAL_BYTES // (1024*1024)} MB limit"},
            status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
        )

    # ── Write chunk ──────────────────────────────────────────────────
    chunk_path = chunk_dir / f"chunk_{chunk_index:06d}"
    with open(chunk_path, "wb") as f:
        for block in chunk_file.chunks():
            f.write(block)

    # ── Update or create the recording record ────────────────────────
    original_filename = request.data.get("original_filename", "recording.webm")
    recording, _created = SpeakingAudioRecording.objects.get_or_create(
        upload_id=upload_id,
        defaults={
            "attempt_id": attempt_id,
            "section_id": section_id,
            "original_filename": original_filename,
            "mime_type": mime_type,
            "file_key": upload_id,  # temporary — replaced on assembly
            "user_agent": request.META.get("HTTP_USER_AGENT", "")[:1000],
            "browser": request.data.get("browser", ""),
            "browser_version": request.data.get("browser_version", ""),
            "os_name": request.data.get("os_name", ""),
            "device_type": request.data.get("device_type", ""),
            "status": "uploading",
        },
    )

    recording.upload_progress_bytes = existing_total + (chunk_file.size or 0)
    recording.save(update_fields=["upload_progress_bytes", "updated_at"])

    chunks_received = len([f for f in chunk_dir.iterdir() if f.is_file()])

    return Response({
        "upload_id": upload_id,
        "chunks_received": chunks_received,
        "total_chunks": int(total_chunks) if total_chunks else None,
        "chunk_index": chunk_index,
        "bytes_received": recording.upload_progress_bytes,
        "status": "uploading",
    })


@api_view(["POST"])
def audio_chunk_finalize(request):
    """
    Finalize upload — assemble chunks into a single file and enqueue transcoding.

    POST /api/audio/finalize/
    Body: {upload_id: "...", total_chunks: N}

    Response: {upload_id, file_key, status, size_bytes}
    """
    upload_id = request.data.get("upload_id")
    total_chunks = request.data.get("total_chunks")

    if not upload_id:
        return Response(
            {"error": "upload_id is required"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        recording = SpeakingAudioRecording.objects.get(upload_id=upload_id)
    except SpeakingAudioRecording.DoesNotExist:
        return Response(
            {"error": "No recording found for that upload_id"},
            status=status.HTTP_404_NOT_FOUND,
        )

    # ── Ownership check ──────────────────────────────────────────────
    # Ensure the requesting user owns this attempt (prevent cross-tenant upload abuse)
    if not recording.attempt.student == request.user:
        return Response(
            {"error": "You do not own this recording"},
            status=status.HTTP_403_FORBIDDEN,
        )

    chunk_dir = _chunk_dir(upload_id)
    try:
        chunks = sorted(
            [p for p in chunk_dir.iterdir() if p.is_file()],
            key=lambda p: int(p.name.split("_")[1]),
        )
    except ValueError:
        return Response(
            {"error": "Malformed chunk filenames — cannot assemble"},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if total_chunks and len(chunks) != int(total_chunks):
        return Response(
            {
                "error": f"Expected {total_chunks} chunks, found {len(chunks)}",
                "chunks_received": len(chunks),
                "expected": int(total_chunks),
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    # ── Assemble ─────────────────────────────────────────────────────
    # Re-validate total size before assembly (mitigate race conditions)
    total_bytes = sum(chunk.stat().st_size for chunk in chunks)
    if total_bytes > MAX_TOTAL_BYTES:
        return Response(
            {"error": f"Total upload size {total_bytes} exceeds {MAX_TOTAL_BYTES // (1024*1024)} MB limit"},
            status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
        )

    ext = recording.mime_type.split("/")[-1].split(";")[0]  # webm, ogg, mp4, wav
    assembled_name = f"{upload_id}.{ext}"
    assembled_path = chunk_dir / assembled_name

    with open(assembled_path, "wb") as out:
        for chunk_path in chunks:
            with open(chunk_path, "rb") as cin:
                out.write(cin.read())

    # ── Store assembled file ─────────────────────────────────────────
    storage_key = f"audio/{upload_id}/{assembled_name}"
    with open(assembled_path, "rb") as f:
        saved_path = default_storage.save(storage_key, f)

    recording.file_key = saved_path
    recording.file_size_bytes = total_bytes
    recording.status = "processing"
    recording.save(update_fields=["file_key", "file_size_bytes", "status", "updated_at"])

    # ── Cleanup chunks ───────────────────────────────────────────────
    for chunk_path in chunks:
        try:
            chunk_path.unlink()
        except OSError:
            pass

    # ── Enqueue transcoding with tenant context ──────────────────────
    from language.tasks.audio import transcode_audio
    from core_platform.tenant_context import tenant_task_payload
    payload = tenant_task_payload(
        schema_name=request.tenant.schema_name if hasattr(request, 'tenant') else "public",
        recording_pk=recording.pk,
    )
    transcode_audio.delay(payload)

    return Response({
        "upload_id": upload_id,
        "file_key": saved_path,
        "status": "processing",
        "size_bytes": total_bytes,
    })


@api_view(["GET"])
def audio_chunk_status(request, upload_id):
    """
    GET /api/audio/status/<upload_id>/

    Returns current upload progress (for resume after network drop).
    """
    try:
        recording = SpeakingAudioRecording.objects.get(upload_id=upload_id)
    except SpeakingAudioRecording.DoesNotExist:
        return Response(
            {"error": "No recording found"},
            status=status.HTTP_404_NOT_FOUND,
        )

    return Response({
        "upload_id": upload_id,
        "file_key": recording.file_key,
        "status": recording.status,
        "upload_progress_bytes": recording.upload_progress_bytes,
        "file_size_bytes": recording.file_size_bytes,
        "duration_seconds": recording.duration_seconds,
        "error_message": recording.error_message,
    })
