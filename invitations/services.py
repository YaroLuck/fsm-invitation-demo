"""Побочные эффекты переходов: "отправка" писем.

В реальном проекте здесь был бы SMTP/SendGrid/Telegram. В демо письмо
логируется, а сбой доставки имитируется, чтобы показать работу ``on_error``.
"""

from __future__ import annotations

import logging
import random

from django.conf import settings

logger = logging.getLogger(__name__)


class DeliveryError(RuntimeError):
    """Доставка приглашения не удалась."""


def deliver_invitation(invitation, *, reminder: bool = False) -> None:
    """ "Отправить" письмо гостю. Бросает :class:`DeliveryError` при сбое."""
    subject = (
        f"Напоминание: {invitation.event.title}"
        if reminder
        else f"Приглашение: {invitation.event.title}"
    )
    if getattr(invitation, "simulate_delivery_failure", False):
        # Флажок снимается после первого сбоя, чтобы повторная отправка удалась.
        invitation.simulate_delivery_failure = False
        message = "Почтовый сервер ответил 550 (имитация сбоя доставки)"
        invitation.delivery_error = message
        raise DeliveryError(message)

    failure_rate = getattr(settings, "DEMO_DELIVERY_FAILURE_RATE", 0)
    if failure_rate and random.random() < failure_rate:
        message = f"Случайный сбой доставки (rate={failure_rate})"
        invitation.delivery_error = message
        raise DeliveryError(message)

    logger.info(
        "✉️  %s → %s <%s>: %s",
        subject,
        invitation.guest_name,
        invitation.guest_email,
        invitation.message or "(без текста)",
    )
