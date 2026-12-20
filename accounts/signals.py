from django.db.models.signals import post_save
from django.dispatch import receiver
from accounts.models import CustomUser

# Permissions assignment for tenant admins is handled during onboarding.
# No automatic post-save permission hooks needed.
