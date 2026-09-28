from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login
from django_tenants.utils import get_tenant
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from .forms import TenantLoginForm

def tenant_homepage(request):
    tenant = request.tenant  # From django-tenants middleware
    form = TenantLoginForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        username = form.cleaned_data["username"]
        password = form.cleaned_data["password"]
        user = authenticate(request, username=username, password=password)

        if user:
            if user.is_active:
                login(request, user)
                return redirect("tenant:dashboard")
            else:
                messages.error(request, "Your account is inactive.")
        else:
            messages.error(request, "Invalid username or password.")

    return render(request, "tenants/home.html", {"tenant": tenant, "form": form})


@login_required
def tenant_dashboard(request):
    tenant = get_tenant(request)
    context = {
        "tenant": tenant,
    }
    return render(request, "tenants/dashboard.html", context)
