"""
Submission receipt PDF (Blackboard parity row #65): a printable proof of
submission with the receipt id, timing, and question counts.
"""

from django.utils import timezone


def render_receipt_html(*, receipt, student, assessment) -> str:
    submitted_local = timezone.localtime(receipt.submitted_at)
    minutes, seconds = divmod(receipt.time_spent_total_seconds or 0, 60)
    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  body {{ font-family: Helvetica, Arial, sans-serif; margin: 48px; color: #1f2937; }}
  .card {{ border: 1px solid #d1d5db; border-radius: 8px; padding: 24px; max-width: 640px; }}
  h1 {{ font-size: 20px; margin: 0 0 4px; }}
  .muted {{ color: #6b7280; font-size: 12px; }}
  .row {{ display: flex; justify-content: space-between; padding: 8px 0;
          border-bottom: 1px solid #f3f4f6; font-size: 14px; }}
  .row span:first-child {{ color: #6b7280; }}
  .receipt {{ font-family: monospace; background: #f9fafb; padding: 8px 12px;
              border-radius: 6px; font-size: 13px; margin-top: 16px; }}
  .check {{ color: #16a34a; font-weight: bold; }}
</style>
</head>
<body>
  <div class="card">
    <h1><span class="check">✓</span> Submission received</h1>
    <p class="muted">{assessment.title} — {assessment.course_offering.course.code}</p>
    <div class="row"><span>Student</span><span>{student.get_full_name()}</span></div>
    <div class="row"><span>Submitted at</span>
      <span>{submitted_local:%Y-%m-%d %H:%M:%S %Z}</span></div>
    <div class="row"><span>Attempt number</span><span>{receipt.attempt.attempt_number}</span></div>
    <div class="row"><span>Questions answered</span>
      <span>{receipt.questions_answered} / {receipt.total_questions}</span></div>
    <div class="row"><span>Flagged for review</span><span>{receipt.questions_flagged}</span></div>
    <div class="row"><span>Time spent</span><span>{minutes}m {seconds}s</span></div>
    <div class="receipt">Receipt ID: {receipt.receipt_id}</div>
    <p class="muted">Keep this receipt as proof of submission.</p>
  </div>
</body>
</html>"""


def generate_receipt_pdf(receipt) -> bytes:
    """Render the receipt as PDF (WeasyPrint, same pipeline as transcripts)."""
    from weasyprint import HTML

    html = render_receipt_html(
        receipt=receipt,
        student=receipt.attempt.student,
        assessment=receipt.attempt.assessment,
    )
    return HTML(string=html).write_pdf()
