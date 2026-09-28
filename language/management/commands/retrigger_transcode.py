"""
Management command: re-queue failed or stuck audio transcode tasks.

Usage:
    python manage.py retrigger_transcode <recording_pk>
        Re-queue a single recording for transcoding.

    python manage.py retrigger_transcode --all-failed
        Re-queue all recordings with status "error" or "processing" that
        have been stuck for > 1 hour.

The command resets the recording to "processing" status and enqueues a new
transcode_audio Celery task on the "audio" queue.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from language.models import SpeakingAudioRecording
from language.tasks.audio import transcode_audio


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument(
            "recording_pk",
            nargs="?",
            type=int,
            help="Primary key of the recording to re-queue.",
        )
        group.add_argument(
            "--all-failed",
            action="store_true",
            help="Re-queue all recordings stuck in error/processing for > 1 hour.",
        )

    def handle(self, **options):
        recording_pk = options.get("recording_pk")
        all_failed = options.get("all_failed")

        if recording_pk is not None:
            self._retrigger_one(recording_pk)
        elif all_failed:
            self._retrigger_all_failed()

    def _retrigger_one(self, pk: int):
        """Re-queue a single recording by primary key."""
        try:
            recording = SpeakingAudioRecording.objects.get(pk=pk)
        except SpeakingAudioRecording.DoesNotExist:
            self.stdout.write(
                self.style.ERROR(f"Recording pk={pk} not found.")
            )
            return

        self._requeue(recording)

    def _retrigger_all_failed(self):
        """Re-queue all recordings with status error or stuck processing."""
        cutoff = timezone.now() - timedelta(hours=1)

        candidates = SpeakingAudioRecording.objects.filter(
            status__in=["error", "processing"],
        ).filter(
            updated_at__lt=cutoff,
        )

        count = candidates.count()
        if count == 0:
            self.stdout.write(
                self.style.SUCCESS(
                    "No stuck or failed recordings found "
                    "(status=error/processing, updated > 1 hour ago)."
                )
            )
            return

        self.stdout.write(
            self.style.WARNING(
                f"Found {count} stuck/failed recording(s). Re-queuing..."
            )
        )

        requeued = 0
        for recording in candidates:
            try:
                self._requeue(recording)
                requeued += 1
            except Exception as exc:
                self.stdout.write(
                    self.style.ERROR(
                        f"Failed to re-queue recording pk={recording.pk}: {exc}"
                    )
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"Re-queued {requeued} of {count} recording(s). "
                f"Check celery_worker_audio logs for transcode progress."
            )
        )

    def _requeue(self, recording: SpeakingAudioRecording):
        """Reset status and enqueue transcode task on the audio queue."""
        old_status = recording.status

        recording.status = "processing"
        recording.error_message = ""
        recording.save(update_fields=["status", "error_message", "updated_at"])

        # Enqueue with tenant context (DEC-14 fix)
        from core_platform.tenant_context import tenant_task_payload
        payload = tenant_task_payload(
            schema_name="public",  # Will be set via connection.schema_name
            recording_pk=recording.pk,
        )
        transcode_audio.apply_async(
            args=[payload],
            queue="audio",
        )

        self.stdout.write(
            f"  pk={recording.pk}  status: {old_status} → processing  "
            f"(upload_id={recording.upload_id or 'N/A'})"
        )
