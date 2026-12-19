"""Просрочивает приглашения, у которых истёк срок ответа.

Пример системного вызова перехода: пользователь не передаётся, поэтому проверка
прав пропускается, а условия (``is_overdue``) по-прежнему проверяет автомат.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.utils import timezone
from django_fsm import TransitionNotAllowed
from django_fsm.fields import ConcurrentTransition

from invitations.fsm import can_proceed_transition, perform_transition
from invitations.models import Invitation, InvitationState


class Command(BaseCommand):
    help = "Перевести в EXPIRED приглашения с истёкшим сроком ответа"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true", help="Только показать, что будет сделано"
        )

    def handle(self, *args, **options):
        candidates = Invitation.objects.filter(
            state__in=[InvitationState.SENT, InvitationState.VIEWED, InvitationState.DECLINED],
            expires_at__isnull=False,
            expires_at__lte=timezone.now(),
        ).select_related("event")

        expired, skipped = 0, 0
        for invitation in candidates:
            if not can_proceed_transition(invitation, "expire"):
                skipped += 1
                continue
            if options["dry_run"]:
                self.stdout.write(f"#{invitation.pk} {invitation.guest_name} → expired")
                expired += 1
                continue
            try:
                perform_transition(invitation, "expire")
            except (TransitionNotAllowed, ConcurrentTransition) as exc:
                skipped += 1
                self.stdout.write(self.style.WARNING(f"#{invitation.pk} пропущено: {exc}"))
            else:
                expired += 1
                self.stdout.write(f"#{invitation.pk} → {InvitationState.EXPIRED}")

        prefix = "Будет просрочено" if options["dry_run"] else "Просрочено"
        self.stdout.write(self.style.SUCCESS(f"{prefix}: {expired}, пропущено: {skipped}"))
