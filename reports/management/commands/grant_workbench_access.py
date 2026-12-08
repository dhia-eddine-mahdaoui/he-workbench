from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from reports.models import InstitutionalIdentity, Membership, Organisation


class Command(BaseCommand):
    help = "Assign an existing local account an organisation role and optionally link an OIDC subject."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("organisation")
        parser.add_argument("role", choices=Membership.Role.values)
        parser.add_argument("--oidc-subject")

    @transaction.atomic
    def handle(self, *args, username, organisation, role, oidc_subject, **options):
        user = get_user_model().objects.filter(username=username).first()
        org = Organisation.objects.filter(slug=organisation).first()
        if user is None or org is None:
            raise CommandError("Create the local account and organisation first.")
        if oidc_subject:
            if not settings.OIDC_ISSUER:
                raise CommandError("Configure WORKBENCH_OIDC_ISSUER before linking an account.")
            identity, _ = InstitutionalIdentity.objects.get_or_create(
                issuer=settings.OIDC_ISSUER, subject=oidc_subject, defaults={"user": user},
            )
            if identity.user_id != user.pk:
                raise CommandError("This OIDC subject is linked to another local account.")
        Membership.objects.update_or_create(organisation=org, user=user, defaults={"role": role})
        self.stdout.write(f"{username} has the {role} role in {org.name}.")
