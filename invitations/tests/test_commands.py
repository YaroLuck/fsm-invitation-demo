"""Тесты management-команд: демо-данные, просрочка, экспорт документации."""

from __future__ import annotations

import json
from datetime import timedelta
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from invitations.models import Event, Invitation, InvitationLog, InvitationState


class SeedDemoTests(TestCase):
    def call(self, *args) -> str:
        out = StringIO()
        call_command("seed_demo", *args, stdout=out)
        return out.getvalue()

    def test_creates_users_events_and_all_states(self):
        self.call("--reset")

        self.assertEqual(Event.objects.count(), 3)
        self.assertTrue(Invitation.objects.count() >= 10)

        states = set(Invitation.objects.values_list("state", flat=True))
        self.assertEqual(
            states,
            {
                InvitationState.DRAFT,
                InvitationState.SENT,
                InvitationState.VIEWED,
                InvitationState.ACCEPTED,
                InvitationState.DECLINED,
                InvitationState.EXPIRED,
                InvitationState.CANCELLED,
                InvitationState.FAILED,
            },
        )
        # журнал заполнен сигналами, а не вручную
        self.assertTrue(InvitationLog.objects.filter(transition="send").exists())
        self.assertTrue(InvitationLog.objects.exclude(error="").exists())

    def test_second_run_does_not_duplicate(self):
        self.call("--reset")
        first = Invitation.objects.count()
        self.call()
        self.assertEqual(Invitation.objects.count(), first)

    def test_demo_users_have_expected_permissions(self):
        from django.contrib.auth import get_user_model

        self.call("--reset")
        User = get_user_model()
        manager = User.objects.get(username="manager")
        guest = User.objects.get(username="guest")
        self.assertTrue(manager.has_perm("invitations.can_cancel_invitation"))
        self.assertFalse(guest.has_perm("invitations.can_cancel_invitation"))
        self.assertTrue(manager.check_password("manager123"))


class ExpireInvitationsTests(TestCase):
    def setUp(self) -> None:
        out = StringIO()
        call_command("seed_demo", "--reset", stdout=out)
        self.event = Event.objects.get(title="Демо-день django-fsm")

    def make_overdue(self, email: str) -> Invitation:
        invitation = Invitation.objects.create(
            event=self.event,
            guest_name="Просроченный",
            guest_email=email,
            expires_at=timezone.now() - timedelta(hours=2),
        )
        invitation.send()
        invitation.save()
        return invitation

    def test_expires_overdue_only(self):
        overdue = self.make_overdue("overdue@example.com")
        fresh = Invitation.objects.create(
            event=self.event,
            guest_name="Свежий",
            guest_email="fresh@example.com",
            expires_at=timezone.now() + timedelta(days=2),
        )
        fresh.send()
        fresh.save()

        out = StringIO()
        call_command("expire_invitations", stdout=out)

        self.assertEqual(Invitation.objects.get(pk=overdue.pk).state, InvitationState.EXPIRED)
        self.assertEqual(Invitation.objects.get(pk=fresh.pk).state, InvitationState.SENT)

    def test_dry_run_changes_nothing(self):
        overdue = self.make_overdue("dry@example.com")
        call_command("expire_invitations", "--dry-run", stdout=StringIO())
        self.assertEqual(Invitation.objects.get(pk=overdue.pk).state, InvitationState.SENT)


class ExportDocsTests(TestCase):
    def test_exports_html_svg_dot_and_json(self):
        outdir = Path("/tmp/opencode/fsm-docs-test")
        call_command("export_fsm_docs", "--output", str(outdir), stdout=StringIO())

        index = (outdir / "index.html").read_text(encoding="utf-8")
        dot = (outdir / "state-machine.dot").read_text(encoding="utf-8")
        report = json.loads((outdir / "fsm-report.json").read_text(encoding="utf-8"))

        self.assertIn("digraph", dot)
        self.assertIn("Черновик", index)
        self.assertIn("send()", index)
        self.assertEqual(len(report["nodes"]), len(InvitationState))
        self.assertTrue(any(edge["transition"] == "send" for edge in report["edges"]))
        self.assertTrue((outdir / "state-machine.svg").exists())
