"""Тесты REST API: CRUD, переходы, ошибки автомата, диаграмма, авторизация."""

from __future__ import annotations

from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from invitations.models import Invitation, InvitationLog, InvitationState
from invitations.tests.base import BaseTestCase


class APITestCase(BaseTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client = APIClient()
        self.manager_client = APIClient()
        self.manager_client.force_authenticate(self.manager)
        self.guest_client = APIClient()
        self.guest_client.force_authenticate(self.guest_user)

    def transition_url(self, invitation: Invitation, name: str) -> str:
        return reverse("invitation-transition", args=[invitation.pk, name])

    def db_state(self, invitation: Invitation) -> str:
        """Статус из базы: refresh_from_db не перечитывает protected FSM-поле."""
        return Invitation.objects.get(pk=invitation.pk).state


class InvitationCrudTests(APITestCase):
    def test_list_is_public_and_contains_available_transitions(self):
        invitation = self.make_sent()
        response = self.client.get(reverse("invitation-list"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        row = response.data["results"][0]
        self.assertEqual(row["id"], invitation.pk)
        self.assertEqual(row["state"], InvitationState.SENT)
        self.assertEqual(row["state_display"], "Отправлено")
        names = {item["name"] for item in row["transitions"]}
        self.assertIn("mark_viewed", names)

    def test_create_always_starts_in_draft(self):
        response = self.manager_client.post(
            reverse("invitation-list"),
            {
                "event": self.event.pk,
                "guest_name": "Новый гость",
                "guest_email": "new@example.com",
                "expires_at": (timezone.now() + timedelta(days=2)).isoformat(),
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data["state"], InvitationState.DRAFT)

    def test_state_cannot_be_changed_through_serializer(self):
        invitation = self.make_invitation()
        response = self.manager_client.patch(
            reverse("invitation-detail", args=[invitation.pk]),
            {"state": InvitationState.ACCEPTED},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(self.db_state(invitation), InvitationState.DRAFT)

    def test_create_requires_authentication(self):
        response = self.client.post(
            reverse("invitation-list"),
            {"event": self.event.pk, "guest_name": "X", "guest_email": "x@example.com"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_filters_by_state_and_search(self):
        self.make_sent(guest_name="Анна", guest_email="anna@example.com")
        self.make_invitation(guest_name="Иван", guest_email="ivan@example.com")

        response = self.client.get(reverse("invitation-list"), {"state": "sent"})
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["guest_name"], "Анна")

        response = self.client.get(reverse("invitation-list"), {"search": "ivan"})
        self.assertEqual(response.data["count"], 1)


class TransitionEndpointTests(APITestCase):
    def test_transitions_endpoint_reports_availability_and_reasons(self):
        invitation = self.make_invitation()
        response = self.guest_client.get(reverse("invitation-transitions", args=[invitation.pk]))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["current_state"], InvitationState.DRAFT)
        by_name = {item["name"]: item for item in response.data["transitions"]}

        self.assertTrue(by_name["send"]["url"].endswith("/transitions/send/"))
        self.assertFalse(by_name["send"]["allowed"])
        self.assertFalse(by_name["send"]["has_permission"])
        self.assertIn("Недостаточно прав", by_name["send"]["reason"])

    def test_manager_sends_invitation(self):
        invitation = self.make_invitation()
        response = self.manager_client.post(
            self.transition_url(invitation, "send"), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["state"], InvitationState.SENT)
        self.assertIsNotNone(response.data["sent_at"])
        self.assertEqual(self.db_state(invitation), InvitationState.SENT)

    def test_guest_cannot_send(self):
        invitation = self.make_invitation()
        response = self.guest_client.post(
            self.transition_url(invitation, "send"), {}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.db_state(invitation), InvitationState.DRAFT)

    def test_anonymous_cannot_transition(self):
        # SessionAuthentication стоит первой и не отдаёт WWW-Authenticate,
        # поэтому DRF возвращает 403 вместо 401 (без браузерного диалога логина).
        invitation = self.make_invitation()
        response = self.client.post(self.transition_url(invitation, "send"), {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data["detail"].code, "not_authenticated")
        self.assertEqual(self.db_state(invitation), InvitationState.DRAFT)

    def test_transition_from_wrong_state_returns_409(self):
        invitation = self.make_invitation()  # draft
        response = self.guest_client.post(
            self.transition_url(invitation, "accept"), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["error"], "invalid_state")

    def test_unmet_condition_returns_409_with_reason(self):
        invitation = self.make_invitation(event=self.started_event)
        response = self.manager_client.post(
            self.transition_url(invitation, "send"), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["error"], "conditions_unmet")
        self.assertEqual(response.data["condition"], "event_not_started")
        self.assertIn("уже началось", response.data["reason"])

    def test_unknown_transition_returns_404(self):
        invitation = self.make_invitation()
        response = self.manager_client.post(
            self.transition_url(invitation, "teleport"), {}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_decline_accepts_payload_from_custom_metadata(self):
        invitation = self.make_sent()
        response = self.guest_client.post(
            self.transition_url(invitation, "decline"),
            {"reason": "Не смогу приехать"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["state"], InvitationState.DECLINED)
        self.assertEqual(response.data["decline_reason"], "Не смогу приехать")

    def test_delivery_failure_is_reported_and_persisted(self):
        invitation = self.make_invitation(simulate_delivery_failure=True)
        response = self.manager_client.post(
            self.transition_url(invitation, "send"), {}, format="json"
        )

        # переход упал, но on_error сохранил аварийный статус
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(response.data["error"], "side_effect_failed")
        saved = Invitation.objects.get(pk=invitation.pk)
        self.assertEqual(saved.state, InvitationState.FAILED)
        self.assertIn("550", saved.delivery_error)

        retry = self.manager_client.post(
            self.transition_url(invitation, "retry_send"), {}, format="json"
        )
        self.assertEqual(retry.status_code, status.HTTP_200_OK, retry.data)
        self.assertEqual(retry.data["state"], InvitationState.SENT)

    def test_full_guest_flow_through_api(self):
        invitation = self.make_invitation()
        self.manager_client.post(self.transition_url(invitation, "send"), {}, format="json")
        self.guest_client.post(self.transition_url(invitation, "mark_viewed"), {}, format="json")
        response = self.guest_client.post(
            self.transition_url(invitation, "accept"), {}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data["state"], InvitationState.ACCEPTED)
        self.assertEqual(response.data["seats_left"], 1)


class AnalyticsEndpointTests(APITestCase):
    def test_logs_endpoint(self):
        invitation = self.make_sent()
        response = self.client.get(reverse("invitation-logs", args=[invitation.pk]))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["transition"], "send")
        self.assertEqual(response.data[0]["actor"], "manager")

    def test_stats_endpoint(self):
        self.make_sent()
        self.make_invitation()
        response = self.client.get(reverse("invitation-stats"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["total"], 2)
        by_state = {row["state"]: row["count"] for row in response.data["by_state"]}
        self.assertEqual(by_state["draft"], 1)
        self.assertEqual(by_state["sent"], 1)

    def test_chart_endpoints(self):
        json_response = self.client.get(reverse("chart"))
        self.assertEqual(json_response.status_code, status.HTTP_200_OK)
        self.assertIn("digraph", json_response.data["dot"])
        self.assertTrue(json_response.data["graph"]["edges"])
        self.assertEqual(len(json_response.data["states"]), len(InvitationState))

        svg_response = self.client.get(reverse("chart-svg"))
        self.assertEqual(svg_response.status_code, status.HTTP_200_OK)
        self.assertEqual(svg_response["Content-Type"], "image/svg+xml")

        dot_response = self.client.get(reverse("chart-dot"))
        self.assertIn(b"digraph", dot_response.content)

    def test_health_endpoint(self):
        response = self.client.get(reverse("health"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "ok")

    def test_events_endpoint_exposes_seats(self):
        self.make_sent()
        response = self.client.get(reverse("event-list"))
        row = next(item for item in response.data["results"] if item["id"] == self.event.pk)
        self.assertEqual(row["capacity"], 2)
        self.assertEqual(row["seats_left"], 2)
        self.assertFalse(row["is_started"])


class SessionEndpointTests(APITestCase):
    def test_session_reports_anonymous(self):
        response = self.client.get(reverse("session"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["authenticated"])

    def test_login_and_logout_flow(self):
        response = self.client.post(
            reverse("login"),
            {"username": "manager", "password": "manager123"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertTrue(response.data["authenticated"])
        self.assertTrue(response.data["permissions"]["can_cancel_invitation"])

        session = self.client.get(reverse("session"))
        self.assertEqual(session.data["username"], "manager")

        logout_response = self.client.post(reverse("logout"), {}, format="json")
        self.assertFalse(logout_response.data["authenticated"])

    def test_login_rejects_bad_credentials(self):
        response = self.client.post(
            reverse("login"), {"username": "manager", "password": "nope"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class AuditTrailTests(APITestCase):
    def test_api_transitions_are_logged_with_actor(self):
        invitation = self.make_invitation()
        self.manager_client.post(self.transition_url(invitation, "send"), {}, format="json")
        self.guest_client.post(self.transition_url(invitation, "mark_viewed"), {}, format="json")

        logs = list(InvitationLog.objects.filter(invitation=invitation).order_by("id"))
        self.assertEqual([log.transition for log in logs], ["send", "mark_viewed"])
        self.assertEqual([log.actor.username for log in logs], ["manager", "guest"])
