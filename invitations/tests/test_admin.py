"""Тесты интеграции с Django-админкой: кнопки переходов, диаграмма, действия."""

from __future__ import annotations

from datetime import timedelta

from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from invitations.models import Invitation, InvitationLog, InvitationState
from invitations.tests.base import BaseTestCase


class AdminTestCase(BaseTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client = Client()
        self.assertTrue(self.client.login(username="staff", password="staff123"))

    def change_url(self, invitation: Invitation) -> str:
        return reverse("admin:invitations_invitation_change", args=[invitation.pk])

    def changelist_url(self) -> str:
        return reverse("admin:invitations_invitation_changelist")

    def db_state(self, invitation: Invitation) -> str:
        return Invitation.objects.get(pk=invitation.pk).state


class ChangeFormTests(AdminTestCase):
    def test_change_form_shows_transition_buttons(self):
        invitation = self.make_invitation()
        response = self.client.get(self.change_url(invitation))

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('value="send"', content)
        self.assertIn("Отправить", content)
        # статус — только для чтения, меняется переходами
        self.assertIn("Черновик", content)

    def test_blocked_transition_is_rendered_disabled_with_reason(self):
        invitation = self.make_invitation(event=self.started_event)
        content = self.client.get(self.change_url(invitation)).content.decode()

        self.assertIn("fsm-btn--blocked", content)
        self.assertIn("уже началось", content)

    def test_transition_button_performs_transition(self):
        invitation = self.make_invitation()
        response = self.client.post(
            self.change_url(invitation), {"_fsm_transition": "send"}, follow=True
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.db_state(invitation), InvitationState.SENT)
        self.assertTrue(InvitationLog.objects.filter(invitation=invitation).exists())
        messages = [message.message for message in response.context["messages"]]
        self.assertTrue(any("Выполнен переход" in text for text in messages), messages)

    def test_transition_with_reason_payload(self):
        invitation = self.make_sent()
        self.client.post(self.change_url(invitation), {"_fsm_transition": "mark_viewed"})
        response = self.client.post(
            self.change_url(invitation),
            {"_fsm_transition": "decline", "reason": "Болею"},
            follow=True,
        )

        self.assertEqual(self.db_state(invitation), InvitationState.DECLINED)
        self.assertEqual(Invitation.objects.get(pk=invitation.pk).decline_reason, "Болею")
        self.assertIn("Отклонено", response.content.decode())

    def test_impossible_transition_reports_error(self):
        invitation = self.make_invitation()  # draft
        response = self.client.post(
            self.change_url(invitation), {"_fsm_transition": "accept"}, follow=True
        )

        self.assertEqual(self.db_state(invitation), InvitationState.DRAFT)
        messages = [message.message for message in response.context["messages"]]
        self.assertTrue(any("отклонён автоматом" in text for text in messages), messages)

    def test_log_inline_is_visible(self):
        invitation = self.make_sent()
        content = self.client.get(self.change_url(invitation)).content.decode()
        self.assertIn("Журнал переходов", content)
        self.assertIn("Отправить", content)


class ChartAndListTests(AdminTestCase):
    def test_chart_view_returns_svg(self):
        response = self.client.get(reverse("admin:invitations_invitation_fsm_chart"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/svg+xml")

    def test_changelist_links_to_chart_and_filters_by_state(self):
        self.make_sent()
        response = self.client.get(self.changelist_url())
        content = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertIn("Диаграмма состояний", content)
        self.assertIn("Отправлено", content)


class AdminActionTests(AdminTestCase):
    def _run_action(self, action: str, invitations):
        return self.client.post(
            self.changelist_url(),
            {
                "action": action,
                "index": "0",
                "select_across": "0",
                ACTION_CHECKBOX_NAME: [str(item.pk) for item in invitations],
            },
            follow=True,
        )

    def test_expire_overdue_action(self):
        overdue = self.make_sent(expires_at=timezone.now() - timedelta(hours=1))
        fresh = self.make_sent(guest_email="fresh@example.com")

        response = self._run_action("expire_overdue", [overdue, fresh])

        self.assertEqual(self.db_state(overdue), InvitationState.EXPIRED)
        self.assertEqual(self.db_state(fresh), InvitationState.SENT)
        messages = [message.message for message in response.context["messages"]]
        self.assertTrue(any("Просрочено: 1" in text for text in messages), messages)

    def test_remind_action(self):
        invitation = self.make_sent()
        self._run_action("remind_selected", [invitation])

        refreshed = Invitation.objects.get(pk=invitation.pk)
        self.assertEqual(refreshed.reminders_sent, 1)
        self.assertEqual(refreshed.state, InvitationState.SENT)

    def test_cancel_action_respects_fsm_rules(self):
        accepted = self.make_sent()
        Invitation.objects.filter(pk=accepted.pk).update(state=InvitationState.ACCEPTED)

        response = self._run_action("cancel_selected", [accepted])
        messages = [message.message for message in response.context["messages"]]

        self.assertEqual(self.db_state(accepted), InvitationState.ACCEPTED)
        self.assertTrue(any("Пропущены" in text for text in messages), messages)
