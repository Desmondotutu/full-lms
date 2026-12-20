"""Keep the academic Activity placement in sync for assessments."""
from django.db.models.signals import post_save
from django.dispatch import receiver

from assessment.models import Assessment


@receiver(post_save, sender=Assessment)
def assessment_placement(sender, instance, **kwargs):
    from academic.services.course_delivery_service import ensure_activity_for_assessment
    ensure_activity_for_assessment(instance)
