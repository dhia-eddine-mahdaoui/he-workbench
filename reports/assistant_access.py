import secrets
from datetime import timedelta
from hashlib import sha256
from shlex import quote

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from .access import IMPORT_VIEWERS, workspace_report
from .models import AssistantToken


def can_prepare(user, report):
    return user.is_superuser or report.organisation.memberships.filter(user=user, role__in=IMPORT_VIEWERS).exists()


def issue_token(user, report, label, prepare):
    secret = "hew_" + secrets.token_urlsafe(32)
    AssistantToken.objects.create(
        user=user, report=report, label=label, prefix=secret[:14], digest=sha256(secret.encode()).hexdigest(),
        can_prepare=prepare, expires_at=timezone.now() + timedelta(days=30),
    )
    return secret


class AssistantAuthentication(BaseAuthentication):
    def authenticate_header(self, request):
        return "Bearer"

    def authenticate(self, request):
        header = request.headers.get("Authorization", "")
        scheme, _, secret = header.partition(" ")
        if scheme.lower() != "bearer" or len(secret) != 47 or not secret.startswith("hew_") or not secret.isascii():
            raise AuthenticationFailed("A valid workbench assistant token is required.")
        token = AssistantToken.objects.select_related("user", "report__organisation").filter(
            digest=sha256(secret.encode()).hexdigest(), expires_at__gt=timezone.now(),
            revoked_at__isnull=True, user__is_active=True,
        ).first()
        if token is None or not (
            token.user.is_superuser or token.report.organisation.memberships.filter(user=token.user).exists()
        ):
            raise AuthenticationFailed("The workbench assistant token is invalid or expired.")
        return token.user, token


class TokenForm(forms.Form):
    label = forms.CharField(max_length=80, help_text="Use a label such as Claude Code or Codex.")
    can_prepare = forms.BooleanField(
        required=False, label="Allow the assistant to prepare release comparisons",
    )


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def assistant_access(request, report_id):
    report = workspace_report(request.user, report_id)
    allowed = can_prepare(request.user, report)
    form = TokenForm(request.POST if request.method == "POST" else None)
    if not allowed:
        del form.fields["can_prepare"]
    secret = None
    if request.method == "POST" and form.is_valid():
        secret = issue_token(request.user, report, form.cleaned_data["label"], bool(form.cleaned_data.get("can_prepare")))
        form = TokenForm()
        if not allowed:
            del form.fields["can_prepare"]
    return render(request, "reports/assistant_access.html", {
        "report": report, "section": "assistant", "form": form, "secret": secret, "now": timezone.now(),
        "mcp_url": quote(request.build_absolute_uri("/").rstrip("/")),
        "tokens": report.assistant_tokens.filter(user=request.user).order_by("-pk"),
    })


@login_required
@never_cache
@require_POST
def revoke_assistant_token(request, report_id, token_id):
    report = workspace_report(request.user, report_id)
    token = get_object_or_404(report.assistant_tokens, pk=token_id, user=request.user)
    AssistantToken.objects.filter(pk=token.pk, revoked_at__isnull=True).update(revoked_at=timezone.now())
    messages.success(request, "Assistant token revoked.")
    return redirect("assistant-access", report.slug)
