"""
Asynchronous PDF generation pipeline (suggested-feature 3.1).

Large PDF renders (institution-wide transcript batches, grade reports) no
longer run inside the HTTP request: the API enqueues a Celery task, returns a
job id immediately, and the client polls the job until the artifact is ready.
This prevents request timeouts on big batches and isolates native PDF
dependencies in the worker process.

Jobs are tracked in Django's cache (Redis) — no schema migration needed.
Job TTL is one hour; artifacts are written to MEDIA_ROOT/pdf_jobs/ when
local storage is in use, or handled by the storage backend transparently.
"""
from __future__ import annotations

import logging
import os
import time
import uuid

from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

logger = logging.getLogger(__name__)

JOB_KEY = "pdf-job:{job_id}"
JOB_TTL_SECONDS = 3600


def _cache_key(job_id: str) -> str:
    return JOB_KEY.format(job_id=job_id)


def create_job(*, kind: str, requested_by_id: int, params: dict) -> dict:
    """Register a pending job and return its status payload."""
    job_id = uuid.uuid4().hex
    job = {
        "job_id": job_id,
        "kind": kind,
        "status": "pending",
        "requested_by": requested_by_id,
        "params": params,
        "created_at": time.time(),
        "download_url": None,
        "error": None,
    }
    cache.set(_cache_key(job_id), job, timeout=JOB_TTL_SECONDS)
    return job


def update_job(job_id: str, **changes) -> dict:
    job = cache.get(_cache_key(job_id))
    if job is None:
        raise KeyError(f"PDF job {job_id} expired or unknown")
    job.update(changes)
    cache.set(_cache_key(job_id), job, timeout=JOB_TTL_SECONDS)
    return job


def get_job(job_id: str) -> dict | None:
    return cache.get(_cache_key(job_id))


def store_artifact(job_id: str, pdf_bytes: bytes, filename: str) -> str:
    """Persist the rendered PDF and return its download URL path."""
    path = f"pdf_jobs/{job_id}/{filename}"
    default_storage.save(path, ContentFile(pdf_bytes))
    return f"/media/{path}"


def run_batch(job_id: str, render_fn, items: list[dict], filename: str) -> dict:
    """Generic runner: render items into one PDF artifact and mark the job done.

    render_fn(item) -> bytes. Exceptions mark the job failed with the error;
    the polling endpoint surfaces it.
    """
    try:
        update_job(job_id, status="running")
        chunks = [render_fn(item) for item in items]
        pdf_bytes = b"".join(chunks) if len(chunks) > 1 else chunks[0]
        url = store_artifact(job_id, pdf_bytes, filename)
        return update_job(job_id, status="complete", download_url=url)
    except Exception as exc:  # noqa: BLE001 — job must report, never raise
        logger.exception("PDF job %s failed", job_id)
        return update_job(job_id, status="failed", error=str(exc)[:500])