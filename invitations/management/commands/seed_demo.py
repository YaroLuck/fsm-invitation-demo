"""Наполнение базы демо-данными.

Создаёт пользователей с разными правами, события и приглашения во всех статусах
(переходы выполняются по-настоящему, поэтому журнал тоже заполняется).
"""

from __future__ import annotations

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from invitations.fsm import perform_transition
from invitations.models import Event, Invitation, InvitationLog, InvitationState
from invitations.services import DeliveryError

User = get_user_model()


EVENTS = [
    {
        "title": "Демо-день django-fsm",
        "starts_in_days": 14,
        "capacity": 3,
    },
    {
        "title": "Встреча, которая уже началась",
        "starts_in_days": -1,
        "capacity": 5,
    },
    {
        "title": "Конференция «Места закончились»",
        "starts_in_days": 30,
        "capacity": 2,
    },
]


def ensure_users() -> dict:
    users = {}

    admin, created = User.objects.get_or_create(
        username="admin",
        defaults={"is_staff": True, "is_superuser": True, "email": "admin@example.com"},
    )
    if created:
        admin.set_password("admin123")
        admin.save()
    users["admin"] = admin

    manager, created = User.objects.get_or_create(
        username="manager",
        defaults={"email": "manager@example.com"},
    )
    if created:
        manager.set_password("manager123")
        manager.save()
    permission = Permission.objects.get(codename="can_cancel_invitation")
    manager.user_permissions.add(permission)
    users["manager"] = manager

    guest, created = User.objects.get_or_create(
        username="guest", defaults={"email": "guest@example.com"}
    )
    if created:
        guest.set_password("guest123")
        guest.save()
    users["guest"] = guest

    return users


def ensure_events() -> list[Event]:
    now = timezone.now()
    events = []
    for item in EVENTS:
        event, _ = Event.objects.get_or_create(
            title=item["title"],
            defaults={
                "starts_at": now + timedelta(days=item["starts_in_days"], hours=3),
                "capacity": item["capacity"],
            },
        )
        events.append(event)
    return events


def _create(event, name, email, *, message="", expires_in_days=7, simulate_failure=False):
    expires_at = None
    if expires_in_days is not None:
        expires_at = timezone.now() + timedelta(days=expires_in_days)
    return Invitation.objects.create(
        event=event,
        guest_name=name,
        guest_email=email,
        message=message or f"Приглашаем вас на «{event.title}».",
        expires_at=expires_at,
        simulate_delivery_failure=simulate_failure,
    )


def _run(invitation, name, actor, **kwargs):
    perform_transition(invitation, name, actor=actor, **kwargs)
    invitation.refresh_from_db()
    return invitation


@transaction.atomic
def build_demo_invitations(users, events) -> list[Invitation]:
    demo, started, full = events
    manager, guest = users["manager"], users["guest"]
    created: list[Invitation] = []

    # 1. Черновик — ничего ещё не отправлено.
    created.append(_create(demo, "Анна Смирнова", "anna@example.com", expires_in_days=7))

    # 2. Отправлено, срок ответа в будущем.
    invitation = _create(demo, "Иван Петров", "ivan@example.com", expires_in_days=5)
    created.append(_run(invitation, "send", manager))

    # 3. Просмотрено гостем.
    invitation = _create(demo, "Ольга Кузнецова", "olga@example.com", expires_in_days=5)
    _run(invitation, "send", manager)
    created.append(_run(invitation, "mark_viewed", guest))

    # 4. Принято.
    invitation = _create(full, "Пётр Соколов", "petr@example.com", expires_in_days=10)
    _run(invitation, "send", manager)
    _run(invitation, "mark_viewed", guest)
    created.append(_run(invitation, "accept", guest))

    # 5. Второе принято — места на событии заканчиваются (вместимость 2).
    invitation = _create(full, "Мария Волкова", "maria@example.com", expires_in_days=10)
    _run(invitation, "send", manager)
    _run(invitation, "mark_viewed", guest)
    created.append(_run(invitation, "accept", guest))

    # 6. Просмотрено, но мест уже нет — accept заблокирован условием.
    invitation = _create(full, "Сергей Зайцев", "sergey@example.com", expires_in_days=10)
    _run(invitation, "send", manager)
    _run(invitation, "remind", manager)
    created.append(_run(invitation, "mark_viewed", guest))

    # 7. Отклонено с причиной.
    invitation = _create(demo, "Елена Морозова", "elena@example.com", expires_in_days=6)
    _run(invitation, "send", manager)
    _run(invitation, "mark_viewed", guest)
    created.append(_run(invitation, "decline", guest, reason="В этот день командировка"))

    # 8. Сбой доставки -> статус FAILED через on_error.
    invitation = _create(
        demo,
        "Кирилл Лебедев",
        "kirill@example.com",
        expires_in_days=4,
        simulate_failure=True,
    )
    try:
        _run(invitation, "send", manager)
    except DeliveryError:
        # on_error уже перевёл объект в FAILED и perform_transition его сохранил
        invitation.refresh_from_db()
        assert invitation.state == InvitationState.FAILED, invitation.state
    created.append(invitation)

    # 9. Просрочено: срок ответа уже прошёл.
    invitation = _create(demo, "Дарья Новикова", "darya@example.com", expires_in_days=-1)
    _run(invitation, "send", manager)
    created.append(_run(invitation, "expire", manager))

    # 10. Отменено организатором (нужно право can_cancel_invitation).
    invitation = _create(demo, "Алексей Козлов", "alexey@example.com", expires_in_days=9)
    _run(invitation, "send", manager)
    created.append(_run(invitation, "cancel", manager))

    # 11. Черновик на уже начавшееся событие — send заблокирован условием.
    created.append(_create(started, "Наталья Орлова", "natalia@example.com", expires_in_days=None))

    return created


class Command(BaseCommand):
    help = "Создать демо-пользователей, события и приглашения во всех статусах"

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Удалить существующие приглашения, события и журнал перед наполнением",
        )

    def handle(self, *args, **options):
        if options["reset"]:
            deleted_logs, _ = InvitationLog.objects.all().delete()
            deleted_invitations, _ = Invitation.objects.all().delete()
            deleted_events, _ = Event.objects.all().delete()
            self.stdout.write(
                f"Удалено: журналов {deleted_logs}, приглашений {deleted_invitations}, "
                f"событий {deleted_events}"
            )

        users = ensure_users()
        events = ensure_events()

        if Invitation.objects.exists():
            self.stdout.write(
                self.style.WARNING(
                    "Приглашения уже есть — пропускаю наполнение. "
                    "Запустите с --reset, чтобы пересоздать демо-данные."
                )
            )
        else:
            invitations = build_demo_invitations(users, events)
            self.stdout.write(f"Создано приглашений: {len(invitations)}")

        self.stdout.write(
            self.style.SUCCESS(
                "Готово. Пользователи: admin/admin123 (staff), manager/manager123 "
                "(право can_cancel_invitation), guest/guest123 (обычный)."
            )
        )
