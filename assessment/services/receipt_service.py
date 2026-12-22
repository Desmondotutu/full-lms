"""
Submission receipt PDF (Blackboard parity row #65): a printable proof of
submission with the receipt id, timing, and question counts.
"""
from django.utils import timezone


def generate_receipt_pdf(receipt) -> bytes:
    """Render the receipt as PDF using reportlab (pure Python)."""
    import io

    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas as pdf_canvas
    from core_platform.pdf_fonts import register_pdf_fonts

    font_regular, font_bold = register_pdf_fonts()
    student = receipt.attempt.student
    assessment = receipt.attempt.assessment
    submitted_local = timezone.localtime(receipt.submitted_at)
    minutes, seconds = divmod(receipt.time_spent_total_seconds or 0, 60)

    buffer = io.BytesIO()
    c = pdf_canvas.Canvas(buffer, pagesize=letter)
    y = 720
    c.setFont(font_bold, 16)
    c.drawString(72, y, "Submission received")
    y -= 24
    c.setFont(font_regular, 10)
    c.drawString(72, y, f"{assessment.title} - {assessment.course_offering.course.code}")
    y -= 20
    lines = [
        ("Student", student.get_full_name()),
        ("Submitted at", submitted_local.strftime("%Y-%m-%d %H:%M:%S %Z")),
        ("Attempt number", str(receipt.attempt.attempt_number)),
        ("Questions answered", f"{receipt.questions_answered} / {receipt.total_questions}"),
        ("Flagged for review", str(receipt.questions_flagged)),
        ("Time spent", f"{minutes}m {seconds}s"),
        ("Receipt ID", receipt.receipt_id),
    ]
    for label, value in lines:
        c.drawString(72, y, f"{label}: {value}")
        y -= 16
    c.save()
    return buffer.getvalue()
