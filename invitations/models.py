"""Модели демо-приложения: событие, приглашение с конечным автоматом, журнал.

Вся логика статусов описана декларативно через ``FSMField`` и декоратор
``@transition`` из библиотеки `django-fsm <https://github.com/viewflow/django-fsm>`_.
Метод с декоратором — это обычная бизнес-операция: библиотека сама проверяет
исходный статус, условия (``conditions``), права (``permission``) и подменяет
статус на целевой, а при ошибке может перевести объект в аварийный статус
(``on_error``).
"""

from __future__ import annotations

import logging

from django.conf import settings
from django.db import models
from django.utils import timezone
from django_fsm import (
    RETURN_VALUE,
    ConcurrentTransitionMixin,
    FSMField,
    FSMModelMixin,
    State,
    this,
    transition,
)

from invitations.services import deliver_invitation

logger = logging.getLogger(__name__)


class InvitationState(models.TextChoices):
    """Статусы приглашения — вершины конечного автомата."""

    DRAFT = "draft", "Черновик"
    SENT = "sent", "Отправлено"
    VIEWED = "viewed", "Просмотрено"
    ACCEPTED = "accepted", "Принято"
    DECLINED = "declined", "Отклонено"
    EXPIRED = "expired", "Просрочено"
    CANCELLED = "cancelled", "Отменено"
    FAILED = "failed", "Ошибка доставки"


#: Статусы, из которых нет ни одного исходящего перехода.
TERMINAL_STATES = frozenset({InvitationState.EXPIRED, InvitationState.CANCELLED})

#: Активные приглашения (участвуют в подсчёте занятых мест).
ACTIVE_STATES = frozenset(
    {
        InvitationState.SENT,
        InvitationState.VIEWED,
        InvitationState.ACCEPTED,
        InvitationState.DECLINED,
    }
)


class Event(models.Model):
    """Событие, на которое приглашают гостей.

    Нужно в демо, чтобы показать ``conditions`` — переходы, зависящие от
    связанных данных (свободные места, дата начала).
    """

    title = models.CharField("Название", max_length=200)
    starts_at = models.DateTimeField("Начало")
    capacity = models.PositiveSmallIntegerField("Вместимость", default=3)

    class Meta:
        verbose_name = "Событие"
        verbose_name_plural = "События"
        ordering = ["starts_at"]

    def __str__(self) -> str:
        return f"{self.title} ({timezone.localtime(self.starts_at):%d.%m.%Y %H:%M})"

    @property
    def accepted_count(self) -> int:
        return self.invitations.filter(state=InvitationState.ACCEPTED).count()

    @property
    def seats_left(self) -> int:
        return max(self.capacity - self.accepted_count, 0)

    @property
    def is_started(self) -> bool:
        return self.starts_at <= timezone.now()


class Invitation(FSMModelMixin, ConcurrentTransitionMixin, models.Model):
    """Приглашение гостя на событие.

    * ``FSMModelMixin`` — корректный ``refresh_from_db`` для защищённого поля.
    * ``ConcurrentTransitionMixin`` — оптимистичная блокировка: если статус в БД
      успел измениться, ``save()`` бросит ``ConcurrentTransition``.
    """

    event = models.ForeignKey(
        Event,
        on_delete=models.CASCADE,
        related_name="invitations",
        verbose_name="Событие",
    )
    guest_name = models.CharField("Гость", max_length=120)
    guest_email = models.EmailField("Эл. почта гостя")
    message = models.TextField("Текст приглашения", blank=True)

    # --- само состояние автомата -------------------------------------------
    # protected=True: прямое присваивание ``invitation.state = "sent"`` запрещено,
    # статус меняется только через transition-методы.
    state = FSMField(
        "Статус",
        default=InvitationState.DRAFT,
        choices=InvitationState.choices,
        protected=True,
        db_index=True,
    )

    # --- служебные поля, которые заполняют переходы ------------------------
    expires_at = models.DateTimeField(
        "Ответить до", null=True, blank=True, help_text="После этой даты приглашение просрочивается"
    )
    sent_at = models.DateTimeField("Отправлено", null=True, blank=True)
    viewed_at = models.DateTimeField("Просмотрено", null=True, blank=True)
    responded_at = models.DateTimeField("Ответ получен", null=True, blank=True)
    decline_reason = models.CharField("Причина отказа", max_length=300, blank=True)
    delivery_error = models.TextField("Ошибка доставки", blank=True)
    reminders_sent = models.PositiveSmallIntegerField("Отправлено напоминаний", default=0)
    simulate_delivery_failure = models.BooleanField(
        "Имитировать сбой доставки",
        default=False,
        help_text="Демо-флажок: следующая отправка упадёт и переведёт приглашение в «Ошибка доставки»",
    )
    created_at = models.DateTimeField("Создано", auto_now_add=True)
    updated_at = models.DateTimeField("Обновлено", auto_now=True)

    class Meta:
        verbose_name = "Приглашение"
        verbose_name_plural = "Приглашения"
        ordering = ["-created_at", "-id"]
        permissions = [
            ("can_cancel_invitation", "Может отменять приглашения"),
        ]

    def __str__(self) -> str:
        return f"#{self.pk} {self.guest_name} — {self.get_state_display()}"

    # =====================================================================
    # Переходы (рёбра автомата)
    # =====================================================================

    @transition(
        field=state,
        source=InvitationState.DRAFT,
        target=InvitationState.SENT,
        conditions=[this.event_not_started],
        permission=this.can_manage,
        on_error=InvitationState.FAILED,  # сбой доставки -> аварийный статус
        label="Отправить",
    )
    def send(self) -> None:
        """Отправить приглашение гостю по электронной почте."""
        self.delivery_error = ""
        deliver_invitation(self)  # может бросить DeliveryError -> on_error=FAILED
        self.sent_at = timezone.now()

    @transition(
        field=state,
        source=InvitationState.FAILED,
        target=InvitationState.SENT,
        conditions=[this.event_not_started],
        permission=this.can_manage,
        on_error=InvitationState.FAILED,
        label="Повторить отправку",
    )
    def retry_send(self) -> None:
        """Повторить доставку после сбоя."""
        self.delivery_error = ""
        deliver_invitation(self)
        self.sent_at = timezone.now()

    @transition(
        field=state,
        source=InvitationState.SENT,
        target=InvitationState.VIEWED,
        permission=None,  # действие гостя — доступно любому аутентифицированному
        label="Гость открыл",
    )
    def mark_viewed(self) -> None:
        """Гость открыл письмо/страницу приглашения."""
        self.viewed_at = timezone.now()

    @transition(
        field=state,
        source=[InvitationState.SENT, InvitationState.VIEWED],
        # цель = возвращаемое значение метода; перечисленные статусы рисуются на схеме
        target=RETURN_VALUE(InvitationState.SENT, InvitationState.VIEWED),
        permission=this.can_manage,
        label="Напомнить",
    )
    def remind(self) -> str:
        """Отправить напоминание, оставив приглашение в текущем статусе."""
        deliver_invitation(self, reminder=True)
        self.reminders_sent += 1
        return self.state

    @transition(
        field=state,
        source=[InvitationState.VIEWED, InvitationState.DECLINED],
        target=InvitationState.ACCEPTED,
        conditions=[this.event_not_started, this.has_free_seats],
        permission=None,
        label="Принять",
    )
    def accept(self) -> None:
        """Гость принимает приглашение."""
        self.responded_at = timezone.now()
        self.decline_reason = ""

    @transition(
        field=state,
        source=[
            InvitationState.SENT,
            InvitationState.VIEWED,
            InvitationState.ACCEPTED,
        ],
        target=InvitationState.DECLINED,
        conditions=[this.event_not_started],
        permission=None,
        custom={"payload": ["reason"]},
        label="Отклонить",
    )
    def decline(self, reason: str = "") -> None:
        """Гость отклоняет приглашение (необязательно с причиной)."""
        self.responded_at = timezone.now()
        self.decline_reason = (reason or "").strip()[:300]

    @transition(
        field=state,
        source=InvitationState.ACCEPTED,
        target=InvitationState.VIEWED,
        permission=None,
        label="Отозвать согласие",
    )
    def withdraw(self) -> None:
        """Гость передумал: место освобождается, ответ снимается."""
        self.responded_at = None

    @transition(
        field=state,
        source=[InvitationState.SENT, InvitationState.VIEWED, InvitationState.DECLINED],
        target=InvitationState.EXPIRED,
        conditions=[this.is_overdue],
        permission=this.can_manage,
        label="Просрочить",
    )
    def expire(self) -> None:
        """Срок ответа истёк. Обычно вызывается cron-командой."""

    @transition(
        field=state,
        source=[
            InvitationState.DRAFT,
            InvitationState.SENT,
            InvitationState.VIEWED,
            InvitationState.DECLINED,
            InvitationState.FAILED,
        ],
        target=InvitationState.CANCELLED,
        # строковая форма permission: проверяется Django-permission
        permission="invitations.can_cancel_invitation",
        label="Отменить",
    )
    def cancel(self) -> None:
        """Отменить приглашение (отзыв организатором)."""
        self.responded_at = None

    # =====================================================================
    # Условия переходов (guards). Возвращают State.CONDITION, чтобы клиент
    # и админка могли показать человеку понятную причину отказа.
    # =====================================================================

    def event_not_started(self) -> State.CONDITION:
        """Событие ещё не началось"""
        if self.event_id and self.event.is_started:
            return State.CONDITION(False, f"Событие «{self.event.title}» уже началось")
        return State.CONDITION(True)

    def has_free_seats(self) -> State.CONDITION:
        """На событии есть свободные места"""
        if self.event_id and self.event.seats_left <= 0:
            return State.CONDITION(
                False,
                f"Свободных мест нет (вместимость {self.event.capacity})",
            )
        return State.CONDITION(True)

    def is_overdue(self) -> State.CONDITION:
        """Срок ответа истёк"""
        if self.expires_at is None:
            return State.CONDITION(False, "Срок ответа не задан")
        if self.expires_at > timezone.now():
            return State.CONDITION(
                False,
                f"Срок ответа ещё не истёк ({timezone.localtime(self.expires_at):%d.%m.%Y %H:%M})",
            )
        return State.CONDITION(True)

    # =====================================================================
    # Права (permissions)
    # =====================================================================

    def can_manage(self, user) -> bool:
        """Организатор: staff или право отменять приглашения."""
        return bool(
            user
            and user.is_authenticated
            and (user.is_staff or user.has_perm("invitations.can_cancel_invitation"))
        )

    # =====================================================================
    # Вспомогательное
    # =====================================================================

    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL_STATES

    @property
    def is_active(self) -> bool:
        return self.state in ACTIVE_STATES

    def available_transitions(self, user=None) -> list:
        """Список переходов, доступных сейчас (условия + права)."""
        if user is None:
            return list(self.get_available_state_transitions())
        return list(self.get_available_user_state_transitions(user))

    def all_transitions(self) -> list:
        """Все переходы, объявленные для этого поля состояния."""
        return list(self.get_all_state_transitions())


class InvitationLog(models.Model):
    """Журнал переходов автомата.

    Записывается автоматически из сигналов ``pre_transition``/``post_transition``
    (см. :mod:`invitations.signals`) — то есть бизнес-код не знает про аудит.
    """

    invitation = models.ForeignKey(
        Invitation,
        on_delete=models.CASCADE,
        related_name="logs",
        verbose_name="Приглашение",
    )
    transition = models.SlugField("Переход", max_length=80)
    label = models.CharField("Название", max_length=120, blank=True)
    source = models.CharField("Из статуса", max_length=50, blank=True)
    target = models.CharField("В статус", max_length=50, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invitation_logs",
        verbose_name="Кто выполнил",
    )
    error = models.TextField("Ошибка", blank=True)
    created_at = models.DateTimeField("Когда", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Запись журнала"
        verbose_name_plural = "Журнал переходов"
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.invitation_id}: {self.source} → {self.target} ({self.transition})"

    @property
    def is_error(self) -> bool:
        return bool(self.error)
