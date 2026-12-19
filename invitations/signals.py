"""Журналирование переходов через сигналы django-fsm.

Бизнес-код ничего не знает про аудит: ``post_transition`` приходит и на успешный
переход, и на сбой (тогда в сигнале есть ``exception``, а статус уже подменён
значением ``on_error``).
"""

from __future__ import annotations

import logging

from django_fsm.signals import post_transition

from invitations.fsm import current_actor
from invitations.models import InvitationLog

logger = logging.getLogger(__name__)


def _transition_label(instance, name: str, source) -> str:
    """Ищет человекочитаемую метку перехода по имени и исходному статусу."""
    try:
        for info in instance.get_all_state_transitions():
            if info.name == name and (info.source == "*" or info.source == source):
                return info.label
    except Exception:  # pragma: no cover - защита от необычных моделей
        logger.exception("Не удалось определить метку перехода %s", name)
    return name


def write_transition_log(
    sender, instance, name, source, target, field=None, exception=None, **kwargs
) -> None:
    """Создаёт запись журнала для любого перехода FSM-поля ``state``."""
    if field is not None and getattr(field, "name", None) != "state":
        return

    actor = current_actor()
    if actor is not None and not getattr(actor, "is_authenticated", False):
        actor = None

    error = "" if exception is None else f"{type(exception).__name__}: {exception}"

    InvitationLog.objects.create(
        invitation=instance,
        transition=name,
        label=_transition_label(instance, name, source),
        source=str(source),
        target="" if target is None else str(target),
        actor=actor,
        error=error,
    )

    if error:
        logger.warning("Переход %s.%s завершился ошибкой: %s", instance.pk, name, error)
    else:
        logger.info("Переход #%s: %s → %s (%s)", instance.pk, source, target, name)


def register_signals() -> None:
    post_transition.connect(write_transition_log, dispatch_uid="invitations-post-transition")
