from django.conf import settings
from django.db import models


class Profile(models.Model):
    """User profile information — the editable "who I am" layer.

    Identity fields that drive auth/roles live on CustomUser; this model
    holds everything the user can curate about themselves. `avatar` is
    served wherever the user appears (header, sidebar, chats, attendance,
    rosters) via UserMiniSerializer.avatar_url.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    bio = models.TextField(
        blank=True,
        max_length=2000,
        help_text="Short self-introduction shown on the profile card.",
    )
    date_of_birth = models.DateField(null=True, blank=True)
    avatar = models.ImageField(
        upload_to="avatars/%Y/%m/",
        blank=True,
        null=True,
        help_text="Profile photo shown across the platform (chats, rosters, header).",
    )
    job_title = models.CharField(
        max_length=120,
        blank=True,
        help_text="e.g. 'Associate Professor' or 'Graduate Student'.",
    )
    pronouns = models.CharField(
        max_length=40,
        blank=True,
        help_text="e.g. 'she/her' — optional, shown next to the display name.",
    )
    phone_number_secondary = models.CharField(
        max_length=20,
        blank=True,
        help_text="Optional second contact number (the primary lives on the user).",
    )
    timezone = models.CharField(
        max_length=64,
        blank=True,
        default="UTC",
        help_text="IANA zone used to render dates for this user, e.g. 'Africa/Lagos'.",
    )
    website_url = models.URLField(blank=True, max_length=300)
    linkedin_url = models.URLField(blank=True, max_length=300)
    office_location = models.CharField(
        max_length=120,
        blank=True,
        help_text="Physical office / room — useful for instructors and staff.",
    )
    address = models.TextField(blank=True)

    # ── Global Views spec §2 — Additional / Contact / Job information ──
    pronunciation = models.CharField(
        max_length=120,
        blank=True,
        help_text="Phonetic pronunciation of the name, e.g. 'so-FEE-a'.",
    )
    gender = models.CharField(
        max_length=40,
        blank=True,
        help_text="Self-described gender (free text, optional).",
    )
    middle_name = models.CharField(
        max_length=150,
        blank=True,
        help_text="Additional/middle name (Global Views spec §2).",
    )
    education_level = models.CharField(
        max_length=80,
        blank=True,
        help_text="Highest education level, e.g. 'Undergraduate'.",
    )
    business_fax = models.CharField(
        max_length=20,
        blank=True,
        help_text="Business fax number (legacy contact field kept for parity).",
    )
    company = models.CharField(
        max_length=120,
        blank=True,
        help_text="Company / employing organization.",
    )
    department = models.CharField(
        max_length=120,
        blank=True,
        help_text="Department within the institution or company.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["user"], name="profile_user_idx"),
        ]

    def __str__(self):
        return f"{self.user.first_name} {self.user.last_name}'s profile"
