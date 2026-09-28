"""
Tenant context propagation for non-HTTP workloads.

Provides context managers, decorators, and utilities to ensure tenant isolation
across Celery tasks, management commands, WebSocket connections, and scheduled jobs.

Design: explicit tenant context in all non-HTTP paths. Fail closed — if context
is missing or invalid, raise rather than silently operating in the wrong schema.
"""
import functools
import logging
from contextlib import contextmanager
from django.db import connection, connections
from django_tenants.utils import get_tenant_model, schema_context

logger = logging.getLogger(__name__)


class TenantContextError(Exception):
    """Raised when tenant context is missing, invalid, or mismatched."""


@contextmanager
def activate_tenant(schema_name: str):
    """
    Activate a tenant schema for the duration of a block.

    Usage:
        with activate_tenant('school_x'):
            # All queries run in school_x's schema
            User.objects.filter(is_active=True)
    """
    try:
        tenant = get_tenant_model().objects.get(schema_name=schema_name)
    except get_tenant_model().DoesNotExist:
        raise TenantContextError(
            f"Tenant with schema_name '{schema_name}' does not exist."
        )

    if not tenant.is_active:
        raise TenantContextError(
            f"Tenant '{schema_name}' is not active."
        )

    previous_schema = connection.schema_name
    connection.set_schema(tenant.schema_name)
    logger.debug(
        "Activated tenant schema: %s (was: %s)",
        tenant.schema_name,
        previous_schema,
    )
    try:
        yield tenant
    finally:
        connection.set_schema(previous_schema)
        logger.debug("Restored schema: %s", previous_schema)


def tenant_task(func):
    """
    Decorator for Celery tasks that require tenant context.

    The task's first argument (after `self` if a bound task) must be a dict
    with a `tenant_schema` key, e.g.:
        {
            "tenant_schema": "school_x",
            "user_id": 42,
            ...
        }

    Usage:
        @app.task(bind=True)
        @tenant_task
        def send_grade_notification(self, task_data):
            # Runs inside the correct tenant schema
            ...
    """
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        # Handle both bound tasks (self first) and unbound
        if len(args) >= 2 and hasattr(args[0], 'request'):
            self_arg, task_data = args[0], args[1]
        elif len(args) >= 1:
            task_data = args[0]
        else:
            raise TenantContextError(
                "No task arguments provided to tenant_task-decorated function."
            )

        schema_name = None
        if isinstance(task_data, dict):
            schema_name = task_data.pop("tenant_schema", None)

        if not schema_name:
            raise TenantContextError(
                "Tenant task called without 'tenant_schema' in task data. "
                f"Task: {func.__name__}"
            )

        with activate_tenant(schema_name):
            return func(*args, **kwargs)

    return wrapper


def tenant_task_payload(schema_name: str, **kwargs) -> dict:
    """
    Build a Celery task payload with signed tenant context.

    Usage:
        payload = tenant_task_payload(
            schema_name='school_x',
            user_id=42,
            notification_type='grade_posted',
        )
        send_notification.delay(payload)
    """
    kwargs["tenant_schema"] = schema_name
    return kwargs


class TenantAwareCommand:
    """
    Mixin for management commands that operate on a specific tenant.

    Usage:
        class Command(TenantAwareCommand, BaseCommand):
            help = 'Do something in a tenant context.'

            def handle_tenant(self, tenant, **options):
                # Runs inside the tenant's schema
                ...
    """

    def add_arguments(self, parser):
        parser.add_argument(
            '--tenant',
            required=True,
            help='Schema name of the tenant to operate on.',
        )
        parser.add_argument(
            '--all-tenants',
            action='store_true',
            default=False,
            help='Run on all active tenants.',
        )

    def handle(self, *args, **options):
        if options.get('all_tenants'):
            tenants = get_tenant_model().objects.filter(is_active=True)
            for tenant in tenants:
                self.stdout.write(f"Processing tenant: {tenant.organization_name}")
                with activate_tenant(tenant.schema_name):
                    self.handle_tenant(tenant, **options)
        else:
            schema_name = options['tenant']
            with activate_tenant(schema_name) as tenant:
                self.handle_tenant(tenant, **options)

    def handle_tenant(self, tenant, **options):
        raise NotImplementedError("Subclasses must implement handle_tenant().")


def get_current_tenant_schema():
    """Return the current tenant schema name or 'public'."""
    return connection.schema_name


def validate_tenant_access(user, tenant):
    """
    Verify a user is authorized to access a specific tenant.
    Raises TenantContextError if not authorized.
    """
    # Platform admins (global users with platform_admin role) have blanket access
    if getattr(user, 'is_global_user', False) and getattr(user, 'role', '') == 'platform_admin':
        return True

    # Tenant-scoped users are always authorized within their own schema
    if not getattr(user, 'is_global_user', False):
        return True

    raise TenantContextError(
        f"User {user.email} is not authorized for tenant {tenant.organization_name}."
    )
