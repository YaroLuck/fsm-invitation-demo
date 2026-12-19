"""Обработчик исключений DRF, который понимает ошибки конечного автомата.

Обычный DRF ничего не знает про ``TransitionNotAllowed`` и ``ConcurrentTransition``,
поэтому без этого модуля клиент получил бы голую 500. Здесь мы превращаем их
в понятные ответы 409 c описанием причины отказа.
"""

from __future__ import annotations

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django_fsm import TransitionConditionsUnmet, TransitionNotAllowed
from django_fsm.fields import ConcurrentTransition
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler


def _condition_name(exc: TransitionConditionsUnmet) -> str:
    condition = exc.failed_condition
    return getattr(condition, "__name__", repr(condition))


def _condition_label(exc: TransitionConditionsUnmet) -> str:
    condition = exc.failed_condition
    doc = (getattr(condition, "__doc__", "") or "").strip().splitlines()
    return doc[0] if doc else _condition_name(exc)


def fsm_error_payload(exc: Exception) -> dict:
    """Собирает машиночитаемое описание FSM-ошибки."""
    payload: dict = {
        "error": "transition_not_allowed",
        "detail": str(exc),
    }
    if isinstance(exc, TransitionConditionsUnmet):
        payload.update(
            error="conditions_unmet",
            condition=_condition_name(exc),
            condition_label=_condition_label(exc),
            reason=exc.unmet_message or _condition_label(exc),
            transition=exc.transition.label,
        )
    elif isinstance(exc, TransitionNotAllowed):
        payload["error"] = "invalid_state"
    elif isinstance(exc, ConcurrentTransition):
        payload.update(
            error="concurrent_transition",
            detail="Состояние изменилось в базе, пока вы готовили запрос. "
            "Обновите объект и повторите действие.",
        )
    return payload


def fsm_exception_handler(exc, context):
    """Точка входа DRF: сначала стандартная обработка, потом FSM-специфика."""
    if isinstance(exc, DjangoPermissionDenied):
        return Response(
            {
                "error": "permission_denied",
                "detail": str(exc) or "Недостаточно прав для этого перехода.",
            },
            status=status.HTTP_403_FORBIDDEN,
        )

    if isinstance(exc, (TransitionNotAllowed, ConcurrentTransition)):
        return Response(fsm_error_payload(exc), status=status.HTTP_409_CONFLICT)

    return exception_handler(exc, context)
