"""
Celery tasks for asynchronous AI evaluation.

DEC-14: Run AIServiceProvider.evaluate() via Celery so the HTTP request
thread doesn't block on AI API calls (which can take 5-30 seconds).
"""

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    autoretry_for=(Exception,),
    retry_kwargs={"max_retries": 3, "countdown": 5},
    retry_backoff=True,
    retry_backoff_max=60,
    retry_jitter=True,
)
def run_ai_evaluation(self, evaluation_result_id: int):
    """
    Run an AI evaluation asynchronously via Celery.

    Loads the pending AIEvaluationResult, calls AIServiceProvider.evaluate()
    synchronously (the actual API call), and updates the result status.

    Retries: 3 attempts with exponential backoff (5s, 10s, 20s by default,
    doubled each time up to 60s max, with jitter).

    Args:
        evaluation_result_id: Primary key of the AIEvaluationResult to process.
    """
    from ai.models import AIEvaluationResult, AIServiceProvider

    try:
        result = AIEvaluationResult.objects.select_related(
            "model", "prompt_template",
            "attempt_answer__attempt",
        ).get(pk=evaluation_result_id)
    except AIEvaluationResult.DoesNotExist:
        logger.error("AIEvaluationResult pk=%s not found. Aborting task.", evaluation_result_id)
        return

    if result.status != "pending":
        logger.info(
            "AIEvaluationResult pk=%s status is '%s' — skipping.",
            evaluation_result_id,
            result.status,
        )
        return

    capability = (
        result.model.capabilities[0]
        if result.model and result.model.capabilities
        else "writing_scoring"
    )

    logger.info(
        "Starting AI evaluation for result pk=%s, type=%s, capability=%s",
        evaluation_result_id,
        result.evaluation_type,
        capability,
    )

    # Reconstruct input_content from the associated model
    input_content = ""
    if result.attempt_answer_id:
        input_content = getattr(result.attempt_answer, "student_answer", "") or ""
    elif result.language_attempt_id:
        input_content = getattr(result.language_attempt, "user_response", "") or ""

    if not input_content:
        logger.warning(
            "AIEvaluationResult pk=%s has no input content to evaluate. Marking as failed.",
            evaluation_result_id,
        )
        AIServiceProvider.handle_failure(result, "No input content found for evaluation")
        return

    # Build context from the attempt
    context: dict = {}
    if result.attempt_answer_id and result.attempt_answer.attempt_id:
        context["student_id"] = result.attempt_answer.attempt.user_id

    # Run the actual AI evaluation using the existing result record
    AIServiceProvider.evaluate(
        evaluation_type=result.evaluation_type,
        input_content=input_content,
        capability=capability,
        context=context,
        result_id=evaluation_result_id,
    )
