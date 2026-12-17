"""
Phase 4 Sprint 20 — content interoperability standards.

Four vocabularies, one platform:

* **SCORM 1.2** and **SCORM 2004 4th Ed** — ``cmi.core.*`` and ``cmi.*``, run
  through the ADL API adapter shape (``Initialize`` / ``GetValue`` /
  ``SetValue`` / ``Commit`` / ``Terminate``).
* **cmi5** — the third vocabulary, ``adlcp:``-prefixed, plus ``cmi.activities.*``
  trees, with an ``activityId`` supplied by the launch URL rather than derived
  from enrolment.
* **AICC** — the pre-SCORM data model (``aicc.core.lesson_status`` with C/L/R
  values), which is what the legacy aviation CBT in this tenant's archive
  actually speaks. It is a *different model*, not an older SCORM, and
  translating it is most of the work.
* **xAPI** — statements, not a data model. Events with actor/verb/object, an
  LRS store, and flight and simulator records flowing into it alongside course
  events.

Why an app rather than more of ``academic``: ``academic.SCORMPackage`` already
exists and is referenced by the rollup, the gradebook and the admin UI. This app
adds the *runtime* the standard actually requires without moving those tables,
and writes through to ``SCORMAttempt`` on Commit so every existing consumer
keeps working unchanged.

The rule the whole app is built around: **a key that does not exist in the
content's SCORM version must error, not return an empty string.** Returning ""
is what makes an LMS look conformant while silently dropping the data a package
depends on to bookmark a learner mid-simulation.
"""

from django.apps import AppConfig


class StandardsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "standards"
    verbose_name = "Content interoperability standards"
