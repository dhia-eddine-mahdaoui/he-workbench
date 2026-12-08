import logging

from django.conf import settings
from django.contrib.auth import login
from django.http import Http404, HttpResponse
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .models import InstitutionalIdentity

logger = logging.getLogger(__name__)


def oidc_client():
    from authlib.integrations.django_client import OAuth

    if not settings.OIDC_ENABLED:
        raise Http404
    oauth = OAuth()
    return oauth.register(
        "institution",
        client_id=settings.OIDC_CLIENT_ID,
        client_secret=settings.OIDC_CLIENT_SECRET,
        server_metadata_url=f"{settings.OIDC_ISSUER}/.well-known/openid-configuration",
        client_kwargs={"scope": "openid", "code_challenge_method": "S256", "timeout": 10},
    )


@require_safe
@never_cache
def institutional_login(request):
    from authlib.integrations.base_client import OAuthError
    from requests import RequestException

    client = oidc_client()
    target = request.GET.get("next", "")
    if url_has_allowed_host_and_scheme(target, {request.get_host()}, require_https=request.is_secure()):
        request.session["institutional_next"] = target
    try:
        return client.authorize_redirect(request, settings.OIDC_CALLBACK_URL)
    except (OAuthError, RequestException):
        logger.warning("OIDC authorization could not be started.")
        return HttpResponse("Institutional sign-in is temporarily unavailable.", status=503)


@require_safe
@never_cache
def institutional_callback(request):
    from authlib.integrations.base_client import OAuthError
    from joserfc.errors import JoseError
    from requests import RequestException

    client = oidc_client()
    target = request.session.pop("institutional_next", "")
    try:
        token = client.authorize_access_token(request)
        claims = token.get("userinfo")
    except (OAuthError, JoseError, RequestException):
        logger.warning("OIDC callback failed validation.")
        return HttpResponse("Institutional sign-in could not be verified.", status=400)

    if not claims or claims.get("iss") != settings.OIDC_ISSUER or not claims.get("sub"):
        return HttpResponse("Institutional sign-in could not be verified.", status=400)
    identity = InstitutionalIdentity.objects.select_related("user").filter(
        issuer=claims["iss"], subject=claims["sub"], user__is_active=True,
    ).first()
    if identity is None:
        return HttpResponse("This institutional account has no workbench access.", status=403)
    login(request, identity.user, backend="django.contrib.auth.backends.ModelBackend")
    return redirect(target or "demo-report")
