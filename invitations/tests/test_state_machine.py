"""Тесты самого конечного автомата: статусы, условия, права, on_error, сигналы."""

from __future__ import annotations

from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.test import tag
from django.utils import timezone
from django_fsm import TransitionNotAllowed, can_proceed, has_transition_perm
from django_fsm.fields import ConcurrentTransition

from invitations.fsm import (
    can_proceed_transition,
    describe_transitions,
    payload_fields,
    perform_transition,
)
from invitations.models import Invitation, InvitationLog, InvitationState
from invitations.services import DeliveryError
from invitations.tests.base import BaseTestCase


class StateFieldTests(BaseTestCase):
    def test_new_invitation_starts_in_draft(self):
        invitation = self.make_invitation()
        self.assertEqual(invitation.state, InvitationState.DRAFT)
        self.assertFalse(invitation.is_terminal)

    def test_state_is_protected_from_direct_assignment(self):
        invitation = self.make_invitation()
        with self.assertRaises(AttributeError):
            invitation.state = InvitationState.SENT

    def test_state_is_saved_through_transition_only(self):
        invitation = self.make_invitation()
        invitation.send()
        invitation.save()
        invitation.refresh_from_db()
        self.assertEqual(invitation.state, InvitationState.SENT)


class HappyPathTests(BaseTestCase):
    def test_full_accept_path(self):
        invitation = self.make_invitation()
        perform_transition(invitation, "send", actor=self.manager)
        perform_transition(invitation, "mark_viewed", actor=self.guest_user)
        perform_transition(invitation, "accept", actor=self.guest_user)

        self.assertEqual(invitation.state, InvitationState.ACCEPTED)
        self.assertIsNotNone(invitation.sent_at)
        self.assertIsNotNone(invitation.viewed_at)
        self.assertIsNotNone(invitation.responded_at)
        self.assertEqual(invitation.event.seats_left, 1)

    def test_decline_stores_reason_and_can_be_reversed(self):
        invitation = self.make_sent()
        perform_transition(invitation, "mark_viewed", actor=self.guest_user)
        perform_transition(invitation, "decline", actor=self.guest_user, reason="Командировка")

        self.assertEqual(invitation.state, InvitationState.DECLINED)
        self.assertEqual(invitation.decline_reason, "Командировка")

        # гость передумал — из DECLINED можно принять, если места есть
        perform_transition(invitation, "accept", actor=self.guest_user)
        self.assertEqual(invitation.state, InvitationState.ACCEPTED)
        self.assertEqual(invitation.decline_reason, "")

    def test_withdraw_frees_the_seat(self):
        invitation = self.make_sent()
        perform_transition(invitation, "mark_viewed", actor=self.guest_user)
        perform_transition(invitation, "accept", actor=self.guest_user)
        self.assertEqual(invitation.event.seats_left, 1)

        perform_transition(invitation, "withdraw", actor=self.guest_user)
        self.assertEqual(invitation.state, InvitationState.VIEWED)
        self.assertEqual(invitation.event.seats_left, 2)
        self.assertIsNone(invitation.responded_at)

    def test_remind_keeps_state_and_counts_reminders(self):
        invitation = self.make_sent()
        perform_transition(invitation, "remind", actor=self.manager)

        self.assertEqual(invitation.state, InvitationState.SENT)
        self.assertEqual(invitation.reminders_sent, 1)

        perform_transition(invitation, "mark_viewed", actor=self.guest_user)
        perform_transition(invitation, "remind", actor=self.manager)
        self.assertEqual(invitation.state, InvitationState.VIEWED)
        self.assertEqual(invitation.reminders_sent, 2)

    def test_decline_payload_is_declared_in_transition_metadata(self):
        invitation = self.make_invitation()
        self.assertEqual(payload_fields(invitation, "decline"), ["reason"])
        self.assertEqual(payload_fields(invitation, "send"), [])


class ForbiddenTransitionTests(BaseTestCase):
    def test_cannot_accept_without_viewing(self):
        invitation = self.make_sent()
        self.assertFalse(can_proceed(invitation.accept))
        with self.assertRaises(TransitionNotAllowed):
            invitation.accept()

    def test_cannot_send_twice(self):
        invitation = self.make_sent()
        with self.assertRaises(TransitionNotAllowed):
            invitation.send()

    def test_terminal_states_have_no_transitions(self):
        invitation = self.make_sent()
        perform_transition(invitation, "cancel", actor=self.manager)

        self.assertEqual(invitation.state, InvitationState.CANCELLED)
        self.assertTrue(invitation.is_terminal)
        self.assertEqual(describe_transitions(invitation, self.manager), [])

    def test_direct_call_skips_permission_check(self):
        """Демонстрация: прямой вызов метода не проверяет права."""
        invitation = self.make_invitation()
        self.assertFalse(has_transition_perm(invitation.cancel, self.guest_user))
        # но если вызвать напрямую — автомат проверит только статус и условия
        invitation.cancel()
        invitation.save()
        self.assertEqual(invitation.state, InvitationState.CANCELLED)

    def test_perform_transition_enforces_permission(self):
        invitation = self.make_invitation()
        with self.assertRaises(PermissionDenied):
            perform_transition(invitation, "cancel", actor=self.guest_user)
        self.assertEqual(invitation.state, InvitationState.DRAFT)

    def test_unknown_transition_name(self):
        invitation = self.make_invitation()
        with self.assertRaises(TransitionNotAllowed):
            perform_transition(invitation, "fly_to_moon", actor=self.manager)
        self.assertFalse(can_proceed_transition(invitation, "fly_to_moon"))


class ConditionTests(BaseTestCase):
    def test_accept_blocked_when_no_seats_left(self):
        first = self.make_sent(guest_email="a@example.com")
        second = self.make_sent(guest_email="b@example.com")
        third = self.make_sent(guest_email="c@example.com")

        for invitation in (first, second):
            perform_transition(invitation, "mark_viewed", actor=self.guest_user)
            perform_transition(invitation, "accept", actor=self.guest_user)

        self.assertEqual(self.event.seats_left, 0)
        perform_transition(third, "mark_viewed", actor=self.guest_user)

        self.assertFalse(can_proceed(third.accept))
        with self.assertRaises(TransitionNotAllowed) as ctx:
            third.accept()
        self.assertIn("Свободных мест нет", str(ctx.exception))

        described = {item["name"]: item for item in describe_transitions(third, self.guest_user)}
        self.assertFalse(described["accept"]["allowed"])
        self.assertIn("мест", described["accept"]["reason"])

    def test_send_blocked_when_event_already_started(self):
        invitation = self.make_invitation(event=self.started_event)
        self.assertFalse(can_proceed(invitation.send))
        with self.assertRaises(TransitionNotAllowed) as ctx:
            invitation.send()
        self.assertIn("уже началось", str(ctx.exception))

    def test_expire_requires_overdue_deadline(self):
        invitation = self.make_sent()
        self.assertFalse(can_proceed(invitation.expire))

        invitation.expires_at = timezone.now() - timedelta(hours=1)
        invitation.save()
        self.assertTrue(can_proceed(invitation.expire))
        perform_transition(invitation, "expire", actor=self.manager)
        self.assertEqual(invitation.state, InvitationState.EXPIRED)

    def test_conditions_are_reported_with_human_readable_reason(self):
        invitation = self.make_invitation(event=self.started_event)
        described = {item["name"]: item for item in describe_transitions(invitation, self.manager)}
        self.assertFalse(described["send"]["conditions_met"])
        self.assertIn("уже началось", described["send"]["reason"])


class PermissionTests(BaseTestCase):
    def test_manager_can_cancel_but_guest_cannot(self):
        invitation = self.make_sent()
        self.assertTrue(has_transition_perm(invitation.cancel, self.manager))
        self.assertTrue(has_transition_perm(invitation.cancel, self.staff))
        self.assertFalse(has_transition_perm(invitation.cancel, self.guest_user))

    def test_guest_can_respond(self):
        invitation = self.make_sent()
        perform_transition(invitation, "mark_viewed", actor=self.guest_user)
        self.assertTrue(has_transition_perm(invitation.accept, self.guest_user))
        self.assertTrue(has_transition_perm(invitation.decline, self.guest_user))

    def test_manager_only_transitions_are_hidden_from_guest(self):
        invitation = self.make_sent()
        guest_names = {
            item["name"]
            for item in describe_transitions(invitation, self.guest_user)
            if item["allowed"]
        }
        manager_names = {
            item["name"]
            for item in describe_transitions(invitation, self.manager)
            if item["allowed"]
        }
        self.assertEqual(guest_names, {"mark_viewed", "decline"})
        self.assertIn("cancel", manager_names)
        self.assertIn("remind", manager_names)


@tag("on_error")
class OnErrorTests(BaseTestCase):
    def test_delivery_failure_moves_to_failed_state(self):
        invitation = self.make_invitation(simulate_delivery_failure=True)

        with self.assertRaises(DeliveryError):
            perform_transition(invitation, "send", actor=self.manager)

        invitation.refresh_from_db()
        self.assertEqual(invitation.state, InvitationState.FAILED)
        self.assertIn("550", invitation.delivery_error)
        self.assertFalse(invitation.simulate_delivery_failure)

    def test_failure_is_logged_with_exception(self):
        invitation = self.make_invitation(simulate_delivery_failure=True)
        with self.assertRaises(DeliveryError):
            perform_transition(invitation, "send", actor=self.manager)

        log = InvitationLog.objects.get(invitation=invitation, transition="send")
        self.assertEqual(log.source, InvitationState.DRAFT)
        self.assertEqual(log.target, InvitationState.FAILED)
        self.assertIn("DeliveryError", log.error)

    def test_retry_send_recovers_from_failed(self):
        invitation = self.make_invitation(simulate_delivery_failure=True)
        with self.assertRaises(DeliveryError):
            perform_transition(invitation, "send", actor=self.manager)

        perform_transition(invitation, "retry_send", actor=self.manager)
        self.assertEqual(invitation.state, InvitationState.SENT)
        self.assertEqual(invitation.delivery_error, "")


class AuditLogTests(BaseTestCase):
    def test_transitions_are_logged_by_signals(self):
        invitation = self.make_invitation()
        perform_transition(invitation, "send", actor=self.manager)
        perform_transition(invitation, "mark_viewed", actor=self.guest_user)

        logs = list(InvitationLog.objects.filter(invitation=invitation).order_by("id"))
        self.assertEqual(
            [(log.transition, log.source, log.target) for log in logs],
            [
                ("send", "draft", "sent"),
                ("mark_viewed", "sent", "viewed"),
            ],
        )
        self.assertEqual(logs[0].actor, self.manager)
        self.assertEqual(logs[1].actor, self.guest_user)
        self.assertEqual(logs[0].label, "Отправить")

    def test_system_transition_has_no_actor(self):
        invitation = self.make_sent()
        invitation.expires_at = timezone.now() - timedelta(minutes=1)
        invitation.save()

        perform_transition(invitation, "expire")
        log = InvitationLog.objects.get(invitation=invitation, transition="expire")
        self.assertIsNone(log.actor)


class ConcurrencyTests(BaseTestCase):
    def test_stale_instance_cannot_overwrite_state(self):
        invitation = self.make_invitation()
        stale = Invitation.objects.get(pk=invitation.pk)

        # первый клиент успел отправить приглашение
        perform_transition(invitation, "send", actor=self.manager)

        # второй клиент держит устаревшую копию и пытается отменить
        with self.assertRaises(ConcurrentTransition), transaction.atomic():
            stale.cancel()
            stale.save()

        fresh = Invitation.objects.get(pk=invitation.pk)
        self.assertEqual(fresh.state, InvitationState.SENT)
