"""Shared private store for student-data export documents.

Both student-data export flows — the GDPR DSAR "right of access"
export (``dsar-{user_id}-{rand}.json``, accounts.services.
privacy_service) and the FERPA education-record export
(``er-{user_id}-{rand}.json``, academic.services.
education_record_service) — write here so they share one
retention scope and one delivery queue:

- The directory lives under BASE_DIR/privacy_exports/ on the
  server's own filesystem. Exports contain a subject's complete
  personal/academic record, so they must never touch the shared
  media backend (S3); they are delivered out-of-band by an
  administrator and can be wiped afterwards.
- One directory = one retention policy and one place for
  compliance to inspect, instead of two parallel stores.

Filename prefixes keep the two document types distinguishable
(``dsar-`` vs ``er-``), and ``PrivacyRequest.result_path`` is the
registry that ties each queued request to its file.
"""

import os

from django.conf import settings
from django.core.files.storage import FileSystemStorage

#: Directory name under BASE_DIR holding all student-data exports.
EXPORT_DIR = "privacy_exports"


def student_export_storage() -> FileSystemStorage:
    """Filesystem storage for student-data export documents.

    Both the DSAR and the education-record exporters use this so
    every student-data export lands in the same private store
    (one listing, one retention sweep, one delivery queue).
    """
    location = os.path.join(settings.BASE_DIR, EXPORT_DIR)
    os.makedirs(location, exist_ok=True)
    return FileSystemStorage(location=location)
