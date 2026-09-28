# AviatoLMS Audio Pipeline Runbook

**Version:** v1.0
**Date:** 2026-07-18
**Last Updated:** 2026-07-18

---

## Architecture Overview

```
Browser (MediaRecorder API)
  │
  │  POST /api/audio/chunk/        (chunked upload, 256 KB each)
  │  POST /api/audio/finalize/     (assembly + transcode trigger)
  │  GET  /api/audio/status/<id>/  (progress + resume checkpoint)
  │
  ▼
Django REST API (audio_views.py)
  │
  │  Chunks → local temp dir → concatenate → single file
  │  Assembled file → S3/MinIO (key: audio/{upload_id}/{name}.webm)
  │  Enqueue Celery task → audio queue
  │
  ▼
Celery Worker (audio queue) — cpu-bound, dedicated worker
  │
  │  transcode_audio task:
  │    1. Download assembled file from S3
  │    2. ffprobe → extract duration metadata
  │    3. ffmpeg → WebM/OGG → MP3 (128 kbps, mono, speech-optimized filters)
  │    4. Upload MP3 alongside original
  │    5. Mark recording status = "ready"
  │
  ▼
S3 / MinIO Storage
  │
  │  audio/{upload_id}/{upload_id}.webm   ← original
  │  audio/{upload_id}/{upload_id}.mp3    ← transcoded
  │
  ▼
Browser Playback
  │
  │  MP3 → universal playback (mobile Safari, all browsers)
  │  WebM fallback → Chrome, Firefox, Edge
```

### Component Summary

| Component | Location | Role |
|-----------|----------|------|
| Chunked upload views | `language/api/audio_views.py` | Accept 256 KB chunks, track progress, assemble on finalize |
| Transcode task | `language/tasks/audio.py::transcode_audio` | Download, ffprobe, ffmpeg, upload, mark ready |
| Cleanup task | `language/tasks/audio.py::cleanup_temp_files` | Delete assembled chunks older than AUDIO_CLEANUP_DAYS |
| Retrigger command | `language/management/commands/retrigger_transcode.py` | Manual re-queue of failed transcode jobs |
| Model | `language/models/models.py::SpeakingAudioRecording` | Tracks upload progress, file metadata, status |

---

## ffmpeg Requirements and Troubleshooting

### Required Version

- **ffmpeg >= 4.0** (available in Debian 11+ / Ubuntu 20.04+ default repos)
- **ffprobe >= 4.0** (bundled with ffmpeg package)

### Verify on a Running Container

```bash
# Check version
docker exec <container> ffmpeg -version | head -1
docker exec <container> ffprobe -version | head -1

# Check available codecs
docker exec <container> ffmpeg -codecs 2>/dev/null | grep -E "mp3|opus|vorbis"
```

### Common ffmpeg Issues

| Symptom | Likely Cause | Fix |
|---------|-------------|-----|
| `FileNotFoundError: ffmpeg` | Package not installed | `apt-get install ffmpeg` in Dockerfile |
| `libmp3lame encoder not found` | Missing codec | Ensure `ffmpeg` package includes libmp3lame (Debian default does) |
| `ffmpeg: command not found` | PATH issue | ffmpeg should be in `/usr/bin/ffmpeg` on Debian |
| Transcode timeout (> 5 min) | Large file, slow CPU | Increase `soft_time_limit` in task decorator; scale up CPU |
| `Operation not permitted` | Non-root user cannot execute ffmpeg | Ensure ffmpeg is world-executable (`chmod 755`) |

### Transcode Parameters Used

```
ffmpeg -y \
  -i <input> \
  -codec:a libmp3lame \
  -b:a 128k \         # good quality for speech
  -ar 44100 \         # standard sample rate
  -ac 1 \             # mono (speech — smaller, faster)
  -af "highpass=f=80,lowpass=f=8000" \  # speech-optimized filters
  <output.mp3>
```

- Bitrate: 128 kbps (5 MB ≈ 5 min of speech)
- No video stream — audio only
- Mono output (speech assessment, not music)

---

## Storage Configuration

### S3/MinIO Settings

All storage uses django-storages with a tenant-scoped `TenantS3Storage` backend:

```
audio/{upload_id}/{upload_id}.webm     ← original assembled file
audio/{upload_id}/{upload_id}.mp3      ← transcoded MP3 (if ffmpeg succeeded)
```

Environment variables (set in `docker-compose.prod.yml`):

| Variable | Default (MinIO local) | Description |
|----------|----------------------|-------------|
| `AWS_S3_ENDPOINT_URL` | `http://minio:9000` | S3-compatible API endpoint |
| `AWS_ACCESS_KEY_ID` | `minioadmin` | Access key |
| `AWS_SECRET_ACCESS_KEY` | `minioadmin` | Secret key |
| `AWS_STORAGE_BUCKET_NAME` | `aviatolms-media` | Bucket name |

### Production Bucket Setup

For AWS S3 or Supabase S3 in production:

```bash
# Create bucket (if using MinIO CLI)
mc alias set aviato http://minio:9000 minioadmin minioadmin
mc mb aviato/aviatolms-media

# Apply lifecycle policy for temp files (MinIO)
mc ilm rule add aviato/aviatolms-media \
  --prefix "temp/" \
  --expire-days 7
```

### Lifecycle Policy for Temp Files

Configure object lifecycle to auto-expire temporary/assembled files:

**AWS S3:**
```json
{
  "Rules": [
    {
      "Id": "expire-temp-audio-chunks",
      "Status": "Enabled",
      "Prefix": "temp/",
      "Expiration": { "Days": 7 }
    }
  ]
}
```

**MinIO (mc CLI):**
```bash
mc ilm rule add aviato/aviatolms-media \
  --prefix "audio/" \
  --expire-days 30
```

The Django-side cleanup is handled by the `cleanup_temp_files` periodic Celery task (runs daily, deletes local temp chunk directories older than `AUDIO_CLEANUP_DAYS`).

---

## Common Failure Modes and Recovery

### 1. Chunk Upload Interrupted (Network Drop)

**Symptom:** Client loses connection mid-upload. Some chunks arrived, some did not.

**Detection:** Client calls `GET /api/audio/status/<upload_id>/`. Response includes `chunks_received` count.

**Recovery:**
1. Client calls `GET /api/audio/status/<upload_id>/` to see how many chunks the server has.
2. Client resumes from the last successfully received chunk (skip chunks 0..N-1, resend N..total).
3. Server accepts duplicate chunks — `chunk_{index:06d}` files are idempotently overwritten.
4. Once all chunks are present, call `POST /api/audio/finalize/`.

**No operator action required.** This is fully client-driven.

### 2. Transcode Failed

**Symptom:** Recording stuck in `"processing"` status for > 1 hour, or status is `"error"`.

**Detection:**
```bash
# List stuck recordings
python manage.py shell -c "
from language.models import SpeakingAudioRecording
from django.utils import timezone
from datetime import timedelta

cutoff = timezone.now() - timedelta(hours=1)
stuck = SpeakingAudioRecording.objects.filter(
    status__in=['processing', 'error']
).filter(updated_at__lt=cutoff)
for r in stuck:
    print(f'{r.pk} | {r.status} | {r.error_message[:80]} | {r.file_key}')
"
```

**Recovery:**
```bash
# Retrigger a single recording
python manage.py retrigger_transcode <recording_pk>

# Retrigger all failed/stuck recordings
python manage.py retrigger_transcode --all-failed

# Check Celery task status
celery -A flexicash inspect active --destination audio@%
```

**If ffmpeg is the problem:**
```bash
# Verify ffmpeg works
ffmpeg -version
ffprobe -version

# Test transcode on a sample file
ffmpeg -y -i /app/media/sample.webm -codec:a libmp3lame -b:a 128k /tmp/test.mp3
```

**Root causes to check:**
- Storage download failure (S3 endpoint unreachable, credentials expired)
- ffmpeg binary not found (Docker image missing package)
- Disk full on temp directory
- File too large (> 50 MB, exceeds resource limits)
- Corrupted WebM file (see section 4 below)

### 3. Storage Full

**Symptom:** Transcode tasks fail with "No space left on device". Write operations fail.

**Detection:**
```bash
# Check disk usage on the worker container
docker exec celery_worker_audio df -h /tmp
docker exec celery_worker_audio df -h /app/media

# Check MinIO usage
mc admin info aviato
```

**Recovery:**
```bash
# 1. Run cleanup of old temp files
python manage.py shell -c "
from language.tasks.audio import cleanup_temp_files
cleanup_temp_files()
"

# 2. Increase volume size or prune old recordings
docker exec celery_worker_audio du -sh /tmp/aviato-transcode-* | sort -rh | head -20

# 3. If MinIO is full, increase disk or prune:
mc rm --recursive aviato/aviatolms-media/temp/
```

**Prevention:**
- Monitor disk usage alerts (set at 80% and 90% of volume size)
- Run `cleanup_temp_files` daily via Celery beat
- Configure S3 lifecycle policies

### 4. Corrupted Audio

**Symptom:** ffmpeg exits non-zero, ffprobe returns no duration, or transcoded MP3 is silent.

**Detection via ffprobe:**
```bash
# Check file validity
ffprobe -v error -show_entries format=duration,format_name,size \
  -of json path/to/file.webm

# Look for these red flags:
#   - Empty or no output → completely corrupted
#   - duration = 0.0 or very short (< 0.5s) → truncated
#   - format_name missing → unrecognized container
#   - codec_name = none → no audio stream
```

**Built-in validation in the transcode task:**
- If ffprobe fails to extract duration, recording is still marked `"ready"` with `duration_seconds = None` — not a hard failure.
- If ffmpeg fails (non-zero exit), the recording is still marked `"ready"` with the original WebM file — browsers can play WebM natively.

**Recovery:**
```bash
# Reject severely corrupted audio by resetting to error
python manage.py shell -c "
from language.models import SpeakingAudioRecording
r = SpeakingAudioRecording.objects.get(pk=<pk>)
r.status = 'error'
r.error_message = 'Corrupted audio — ffprobe found zero streams'
r.save()
"
```

**Prevention ideas (not yet implemented):**
- Client-side: check blob size before uploading (silence detection)
- Server-side: validate the assembled file with ffprobe before enqueuing transcode
- Add minimum duration threshold (reject < 0.5s recordings)

---

## Monitoring

### Dashboards to Watch

| Metric | Source | Threshold | Alert |
|--------|--------|-----------|-------|
| Transcode failure rate | Sentry / Celery task results | > 5% over 5 min | P2 |
| Transcode latency p95 | Sentry / Flower task duration | > 3 min | P2 |
| Audio queue depth | Flower / `celery inspect active_queues` | > 50 tasks | P2 |
| Upload failure rate | REST API error logs | > 2% over 5 min | P3 |
| Storage usage | S3/MinIO bucket metrics | > 80% | P3 |
| Disk usage on worker | Container metrics | > 80% | P2 |

### Key Celery Metrics

```bash
# Queue depth
celery -A flexicash inspect active_queues

# Active tasks (audio worker)
celery -A flexicash inspect active --destination audio@%

# Reserved tasks (waiting)
celery -A flexicash inspect reserved --destination audio@%

# Task statistics (requires celery-results DB table)
celery -A flexicash inspect stats
```

### Log Patterns to Alert On

```
# ffmpeg failure
"ffmpeg failed for recording pk=..."        → transcode non-zero exit

# Storage errors
"Failed to download.*from storage"           → S3 unreachable
"Storage download failed"                    → credential or network issue

# Timeout
"ffmpeg timeout for recording pk=..."        → file too large or CPU starved

# Task retry exhaustion
"transcode_audio.*retry"                     → transient storage error recovering
```

### Sentry Alert Rules (Recommended)

1. **Transcode failure rate** — Event: `transcode_audio` task failed or returned error. Alert if > 5 occurrences in 5 minutes.
2. **Storage errors** — Event: `Failed to download from storage`. Alert immediately on first occurrence (storage is critical path).
3. **Task timeout** — Event: `SoftTimeLimitExceeded` for `language.tasks.audio.transcode_audio`. Alert if > 2 in 10 minutes.

---

## Capacity Planning

### Disk Per Recording

| Component | Typical Size | Notes |
|-----------|-------------|-------|
| Original WebM (chunks in temp) | 2-10 MB | ~5 min of speech, 256 kbps WebM |
| Assembled WebM (S3) | 2-10 MB | Same as above after concat |
| Transcoded MP3 (S3) | 3-5 MB | 128 kbps mono MP3 (~1 MB/min) |
| Temp scratch (ffmpeg) | 10-20 MB | Input + output during transcode |
| **Total per recording** | **~15-35 MB** | Temp + permanent storage |

### Concurrent Transcode Sizing

ffmpeg transcoding is CPU-bound. Each concurrent transcode uses ~1 CPU thread.

**Worker configuration in `docker-compose.prod.yml`:**
```yaml
celery_worker_audio:
  command: celery -A flexicash worker -c 2 -Q audio
  deploy:
    resources:
      limits:
        cpus: "2"
        memory: "1g"
```

This allows **2 concurrent transcodes** on the audio worker.

**Scaling formula:**
```
workers_needed = ceil(peak_concurrent_uploads / transcodes_per_worker)
               = ceil(50 recordings/minute * 1 min transcode / 2 per worker)
               = 25 workers  (at peak)
```

For a typical LMS with < 100 concurrent students taking speaking assessments:
- 1 audio worker (2 cores, 1 GB RAM) is sufficient
- At peak load (100 simultaneous finalize calls), scale audio workers to 3-4

**Scaling the audio worker horizontally:**
```bash
docker compose -f docker-compose.prod.yml up -d --scale celery_worker_audio=3
```

---

## Recovery Commands Quick Reference

```bash
# Retrigger a single failed transcode
python manage.py retrigger_transcode <recording_pk>

# Retrigger all stuck/failed recordings
python manage.py retrigger_transcode --all-failed

# List recordings by status
python manage.py shell -c "
from language.models import SpeakingAudioRecording
for s in ('uploading','processing','ready','error'):
    c = SpeakingAudioRecording.objects.filter(status=s).count()
    print(f'{s}: {c}')
"

# Purge stuck audio queue (emergency)
celery -A flexicash purge -Q audio

# Restart audio worker gracefully
celery -A flexicash control shutdown --destination audio@%
# Then restart the container/process

# Verify ffmpeg health
python manage.py shell -c "
from language.tasks.audio import _has_ffmpeg, _has_ffprobe
print('ffmpeg:', _has_ffmpeg())
print('ffprobe:', _has_ffprobe())
"

# Trigger cleanup immediately
python manage.py shell -c "
from language.tasks.audio import cleanup_temp_files
result = cleanup_temp_files()
print(result)
"
```
