from django.contrib.admin import AdminSite
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import Group, Permission
from django.shortcuts import redirect

from accounts.models.custom_user import CustomUser


class SuperAdminUserAdmin(UserAdmin):
    """Full access: shows all users (including global ones)"""

    list_display = ("staff_id", "email", "first_name", "last_name", "role", "is_staff", "is_active")
    list_filter = ("is_staff", "is_active", "role")
    fieldsets = (
        (None, {"fields": ("staff_id", "password")}),
        ("Personal Info", {"fields": ("email", "first_name", "last_name", "phone_number")}),
        (
            "Permissions",
            {
                "fields": (
                    "role",
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                )
            },
        ),
        ("Verification", {"fields": ("is_email_verified", "is_phone_verified")}),
        ("Important dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "staff_id",
                    "email",
                    "password1",
                    "password2",
                    "first_name",
                    "last_name",
                    "role",
                    "is_staff",
                    "is_active",
                ),
            },
        ),
    )
    search_fields = ("staff_id", "email", "first_name", "last_name")
    ordering = ("staff_id",)


class SuperAdminSite(AdminSite):
    site_header = "AviatoLMS Super Admin"
    site_title = "Super Admin Portal"
    index_title = "System Management"

    def has_permission(self, request):
        """Only global superadmins can access this admin"""
        return request.user.is_active and request.user.is_superuser

    def login(self, request, extra_context=None):
        """Override to use our custom login view"""
        if request.method == "GET" and request.user.is_authenticated:
            # Already logged in, redirect to admin index
            return redirect(self.get_index_url(request))
        return super().login(request, extra_context)


super_admin_site = SuperAdminSite(name="super_admin_site")
super_admin_site.register(CustomUser, SuperAdminUserAdmin)
super_admin_site.register(Group)
super_admin_site.register(Permission)
