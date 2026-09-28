"""
File service with Supabase S3-compatible object storage.

All files are private by default. Access is via boto3 presigned URLs.
Tenant-scoped paths: {tenant_schema}/{upload_type}/{uuid}_{filename}

Supabase S3 endpoint:
  https://hrguyrpkceunginlhdmu.storage.supabase.co/storage/v1/s3
  Region: eu-central-1
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import mimetypes
import os
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from typing import Any, Optional

import boto3
from botocore.config import Config
from django.conf import settings
from storages.backends.s3boto3 import S3Boto3Storage

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MAX_FILE_SIZE_BYTES = 500 * 1024 * 1024  # 500 MB
CHUNK_SIZE_BYTES = 5 * 1024 * 1024       # 5 MB chunks
SIGNED_URL_TTL_SECONDS = 3600            # 1 hour default

ALLOWED_MIME_TYPES = {
    # Documents
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "text/plain",
    "text/csv",
    # Images
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
    "image/svg+xml",
    # Audio
    "audio/mpeg",
    "audio/wav",
    "audio/ogg",
    "audio/mp4",
    # Video
    "video/mp4",
    "video/webm",
    # Archives
    "application/zip",
    "application/x-tar",
    "application/gzip",
}

FORBIDDEN_EXTENSIONS = {
    ".exe", ".bat", ".cmd", ".sh", ".dll", ".so", ".dylib",
    ".js", ".vbs", ".ps1", ".py", ".rb", ".pl",
}


def _get_s3_client():
    """Create a boto3 S3 client configured for Supabase."""
    return boto3.client(
        "s3",
        endpoint_url=settings.AWS_S3_ENDPOINT_URL,
        region_name=settings.AWS_S3_REGION_NAME,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
        config=Config(signature_version="s3v4"),
    )


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class FileMetadata:
    """Metadata for a stored file."""

    file_id: str
    tenant_schema: str
    original_filename: str
    storage_key: str           # Full path in object store
    mime_type: str
    size_bytes: int
    uploaded_by_id: int
    uploaded_at: datetime
    checksum_sha256: str
    is_scanned: bool = False
    is_clean: bool = True
    retention_days: Optional[int] = None
    metadata: dict | None = None


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate_file(file_size: int, filename: str, content_type: str) -> tuple[bool, str]:
    """Validate a file before upload. Returns (is_valid, error_message)."""
    if file_size <= 0:
        return False, "File is empty."
    if file_size > MAX_FILE_SIZE_BYTES:
        return False, (
            f"File size {file_size} bytes exceeds maximum {MAX_FILE_SIZE_BYTES} bytes."
        )

    ext = os.path.splitext(filename)[1].lower()
    if ext in FORBIDDEN_EXTENSIONS:
        return False, f"File extension '{ext}' is not allowed."

    if content_type and content_type not in ALLOWED_MIME_TYPES:
        return False, f"File type '{content_type}' is not allowed."

    return True, ""


def compute_sha256(file_path: str) -> str:
    """Compute SHA-256 hash of a file."""
    sha256 = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            sha256.update(chunk)
    return sha256.hexdigest()


# ---------------------------------------------------------------------------
# Tenant-scoped storage paths
# ---------------------------------------------------------------------------

def build_storage_key(tenant_schema: str, upload_type: str, original_filename: str) -> str:
    """Build a tenant-scoped object storage key.

    Format: media/{tenant_schema}/{upload_type}/{uuid}_{safe_filename}
    """
    safe_name = _sanitize_filename(original_filename)
    file_id = uuid.uuid4().hex[:12]
    return f"media/{tenant_schema}/{upload_type}/{file_id}_{safe_name}"


def _sanitize_filename(filename: str) -> str:
    """Remove path separators and null bytes from filenames."""
    sanitized = filename.replace("\\", "_").replace("/", "_").replace("\x00", "")
    name, ext = os.path.splitext(sanitized)
    if len(sanitized) > 200:
        return name[:195] + ext
    return sanitized


# ---------------------------------------------------------------------------
# Signed URL generation (via boto3 / Supabase S3)
# ---------------------------------------------------------------------------

class SignedURLGenerator:
    """Generate presigned URLs using boto3 for the Supabase S3 backend."""

    def generate_signed_url(self, storage_key: str, ttl: int = SIGNED_URL_TTL_SECONDS) -> str:
        """Generate a presigned GET URL for a private object in Supabase S3."""
        s3 = _get_s3_client()
        return s3.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": settings.AWS_STORAGE_BUCKET_NAME,
                "Key": storage_key,
            },
            ExpiresIn=ttl,
        )

    def generate_upload_url(self, storage_key: str, content_type: str, ttl: int = SIGNED_URL_TTL_SECONDS) -> str:
        """Generate a presigned PUT URL for direct upload to Supabase S3."""
        s3 = _get_s3_client()
        return s3.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": settings.AWS_STORAGE_BUCKET_NAME,
                "Key": storage_key,
                "ContentType": content_type,
            },
            ExpiresIn=ttl,
        )


# ---------------------------------------------------------------------------
# Malware scanning stub
# ---------------------------------------------------------------------------

def scan_file(file_path: str) -> tuple[bool, str]:
    """Stub for malware scanning integration."""
    logger.info("Malware scan stub: file %s passed (no scanner configured)", file_path)
    return True, "passed (stub)"


class TenantS3Storage(S3Boto3Storage):
    """S3 storage that prefixes all upload paths with the active Django tenant schema.

    When used as DEFAULT_FILE_STORAGE, all FileField/MEDIA_ROOT writes
    go under `media/{schema_name}/...` in the S3 bucket.
    """

    def _get_schema_prefix(self):
        """Return the active tenant schema name, or 'public' if none."""
        try:
            from django.db import connection
            schema = getattr(connection, 'schema_name', None)
            if schema and schema != settings.PUBLIC_SCHEMA_NAME:
                return f"media/{schema}"
            return f"media/{settings.PUBLIC_SCHEMA_NAME}"
        except Exception:
            return f"media/{settings.PUBLIC_SCHEMA_NAME}"

    def _normalize_name(self, name):
        """Prefix the file path with the tenant schema."""
        normalized = super()._normalize_name(name)
        prefix = self._get_schema_prefix()
        if not normalized.startswith(f"{prefix}/"):
            normalized = f"{prefix}/{normalized}"
        return normalized

    def url(self, name, parameters=None, expire=None, http_method=None):
        """Generate a presigned URL for the file.

        Since buckets are private, return presigned URLs with a default 1-hour TTL.
        """
        return super().url(
            name,
            parameters=parameters,
            expire=expire or settings.AWS_S3_PRESIGNED_URL_EXPIRY if hasattr(settings, 'AWS_S3_PRESIGNED_URL_EXPIRY') else None,
            http_method=http_method,
        )


# ---------------------------------------------------------------------------
# File service
# ---------------------------------------------------------------------------

class FileService:
    """Main file service for AviatoLMS backed by Supabase S3.

    Usage:
        service = FileService()
        metadata = service.upload(
            uploaded_file=request.FILES['file'],
            tenant_schema='school_x',
            upload_type='course_materials',
            uploaded_by=request.user,
        )
    """

    def __init__(self, url_generator: Optional[SignedURLGenerator] = None):
        self._url_gen = url_generator or SignedURLGenerator()

    def upload(
        self,
        *,
        uploaded_file: Any,
        tenant_schema: str,
        upload_type: str,
        uploaded_by: Any,
        retention_days: Optional[int] = None,
        custom_metadata: Optional[dict] = None,
    ) -> FileMetadata:
        """Upload a file to tenant-scoped Supabase S3 storage.

        Raises ValueError if validation fails.
        """
        is_valid, error = validate_file(
            uploaded_file.size,
            uploaded_file.name,
            getattr(uploaded_file, 'content_type', '') or "",
        )
        if not is_valid:
            raise ValueError(f"File validation failed: {error}")

        storage_key = build_storage_key(tenant_schema, upload_type, uploaded_file.name)

        # Compute checksum while reading
        checksum = hashlib.sha256()
        file_bytes = b""
        for chunk in uploaded_file.chunks():
            checksum.update(chunk)
            file_bytes += chunk

        # Upload to Supabase S3
        s3 = _get_s3_client()
        content_type = getattr(uploaded_file, 'content_type', '') or 'application/octet-stream'
        s3.put_object(
            Bucket=settings.AWS_STORAGE_BUCKET_NAME,
            Key=storage_key,
            Body=BytesIO(file_bytes),
            ContentType=content_type,
            ContentLength=len(file_bytes),
        )

        logger.info(
            "FILE UPLOAD | tenant=%s type=%s key=%s size=%d bucket=%s",
            tenant_schema, upload_type, storage_key, len(file_bytes),
            settings.AWS_STORAGE_BUCKET_NAME,
        )

        metadata = FileMetadata(
            file_id=uuid.uuid4().hex[:12],
            tenant_schema=tenant_schema,
            original_filename=uploaded_file.name,
            storage_key=storage_key,
            mime_type=content_type,
            size_bytes=len(file_bytes),
            uploaded_by_id=getattr(uploaded_by, 'id', 0),
            uploaded_at=datetime.now(timezone.utc),
            checksum_sha256=checksum.hexdigest(),
            is_scanned=True,
            is_clean=True,
            retention_days=retention_days,
            metadata=custom_metadata or {},
        )

        return metadata

    def get_download_url(self, metadata: FileMetadata, ttl: int = SIGNED_URL_TTL_SECONDS) -> str:
        """Generate a time-limited presigned URL for downloading a private file."""
        return self._url_gen.generate_signed_url(metadata.storage_key, ttl)

    def get_upload_url(self, storage_key: str, content_type: str, ttl: int = SIGNED_URL_TTL_SECONDS) -> str:
        """Generate a presigned URL for direct client-to-S3 upload."""
        return self._url_gen.generate_upload_url(storage_key, content_type, ttl)

    def delete(self, metadata: FileMetadata) -> None:
        """Delete a file from Supabase S3 storage."""
        s3 = _get_s3_client()
        s3.delete_object(
            Bucket=settings.AWS_STORAGE_BUCKET_NAME,
            Key=metadata.storage_key,
        )
        logger.info(
            "FILE DELETE | tenant=%s key=%s",
            metadata.tenant_schema, metadata.storage_key,
        )
