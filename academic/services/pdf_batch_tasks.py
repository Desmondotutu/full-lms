"""
Academic PDF batch Celery task (suggested-feature 3.1).

Renders transcript/education-record PDFs off the request path. The API
creates a job (academic.services.pdf_batch_service.create_job) and enqueues
this task; the client polls job status until download_url is populated.

Beat schedule: none — triggered on demand by POST /api/education-records/
batch-pdf/.
"""

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(
    name="academic.tasks.render_pdf_batch",
    soft_time_limit=600,
    time_limit=900,
)
def render_pdf_batch(job_id: str, kind: str, items: list[dict]) -> dict:
    """Render a batch of PDF documents for a registered job.

    kind: "education_record" — one PDF per student, concatenated into a
    single artifact (or rendered individually per item when multiple).
    """
    from academic.services.pdf_batch_service import run_batch

    if kind == "education_record":

        def render_one(item: dict) -> bytes:
            from academic.services.education_record_pdf import (
                render_education_record_pdf,
            )

            document = item["document"]
            return render_education_record_pdf(document)

        filename = "education-records-batch.pdf"
    else:
        raise ValueError(f"Unknown PDF batch kind '{kind}'")

    return run_batch(job_id, render_one, items, filename)
