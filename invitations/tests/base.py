"""Общие фикстуры для тестов."""

from __future__ import annotations

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.utils import timezone

from invitations.models import Event, Invitation

User = get_user_model()


class BaseTestCase(TestCase):
    """Создаёт события, пользователей и приглашения для тестов."""

    def setUp(self) -> None:
        super().setUp()
        self.now = timezone.now()

        self.event = Event.objects.create(
            title="Демо-день", starts_at=self.now + timedelta(days=7), capacity=2
        )
        self.started_event = Event.objects.create(
            title="Уже началось", starts_at=self.now - timedelta(days=1), capacity=5
        )

        self.guest_user = User.objects.create_user(username="guest", password="guest123")
        self.manager = User.objects.create_user(username="manager", password="manager123")
        self.manager.user_permissions.add(Permission.objects.get(codename="can_cancel_invitation"))
        # кэш прав пользователя нужно сбросить после выдачи permission
        self.manager = User.objects.get(pk=self.manager.pk)
        self.staff = User.objects.create_user(
            username="staff", password="staff123", is_staff=True, is_superuser=True
        )

    def make_invitation(self, event=None, **kwargs) -> Invitation:
        defaults = {
            "event": event or self.event,
            "guest_name": "Тестовый гость",
            "guest_email": "guest@example.com",
            "expires_at": self.now + timedelta(days=3),
        }
        defaults.update(kwargs)
        return Invitation.objects.create(**defaults)

    def send(self, invitation: Invitation, actor=None) -> Invitation:
        """Переводит приглашение в SENT через общий помощник."""
        from invitations.fsm import perform_transition

        return perform_transition(invitation, "send", actor=actor)

    def make_sent(self, event=None, **kwargs) -> Invitation:
        invitation = self.make_invitation(event=event, **kwargs)
        return self.send(invitation, actor=self.manager)
