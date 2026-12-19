"""Интеграция django-fsm с REST API и админкой.

Здесь три вещи:

1. :func:`perform_transition` — единая точка выполнения перехода (проверка прав,
   вызов метода, сохранение, фиксация аварийного статуса при ``on_error``).
2. :func:`describe_transitions` — описание исходящих переходов для UI: что можно
   нажать, куда оно ведёт и почему нельзя, если нельзя.
3. ``current_actor`` / ``ActorMiddleware`` — кто именно выполнил переход
   (используется журналом из сигналов).
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from functools import partial
from typing import Any

from django.core.exceptions import PermissionDenied
from django_fsm import State, TransitionNotAllowed
from django_fsm.base import TransitionBoundMethod
from django_fsm.fields import FSMFieldMixin
from django_fsm.this_object import ThisObject

_current_actor: ContextVar[Any] = ContextVar("current_actor", default=None)


def current_actor():
    """Пользователь, в контексте которого выполняется переход (или ``None``)."""
    return _current_actor.get()


@contextmanager
def actor_as(user):
    """Устанавливает исполнителя перехода для сигналов django-fsm."""
    token = _current_actor.set(user)
    try:
        yield user
    finally:
        _current_actor.reset(token)


class ActorMiddleware:
    """Пробрасывает пользователя запроса в ``current_actor``."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        token = _current_actor.set(user if getattr(user, "is_authenticated", False) else None)
        try:
            return self.get_response(request)
        finally:
            _current_actor.reset(token)


def get_state_field(model_or_instance, field_name: str = "state") -> FSMFieldMixin:
    field = model_or_instance._meta.get_field(field_name)
    if not isinstance(field, FSMFieldMixin):
        raise TypeError(f"{field_name} не является FSMField")
    return field


def get_transition_method(instance, name: str):
    """Возвращает связанный transition-метод или ``None``."""
    if not name or name.startswith("_"):
        return None
    bound = getattr(instance, name, None)
    return bound if isinstance(bound, TransitionBoundMethod) else None


def payload_fields(instance, name: str) -> list[str]:
    """Поля запроса, которые переход готов принять как аргументы.

    Объявляются прямо в декораторе: ``custom={"payload": ["reason"]}``.
    """
    for info in instance.get_all_state_transitions():
        if info.name == name:
            return list((info.custom or {}).get("payload", []))
    return []


def can_proceed_transition(instance, name: str) -> bool:
    """Можно ли выполнить переход сейчас (статус + условия), без проверки прав."""
    bound = get_transition_method(instance, name)
    return bool(bound is not None and bound.can_proceed())


def _first_doc_line(func: Any) -> str:
    doc = (getattr(func, "__doc__", "") or "").strip().splitlines()
    return doc[0] if doc else ""


def _condition_reason(condition: Any, result: Any) -> str:
    message = getattr(result, "message", "")
    if message:
        return message
    return _first_doc_line(condition) or getattr(condition, "__name__", str(condition))


def _permission_label(permission: Any, model=None) -> str:
    """Человекочитаемое описание проверки прав для UI и документации."""
    if permission is None:
        return "любой аутентифицированный пользователь"
    if isinstance(permission, str):
        return f"Django-permission «{permission}»"
    if isinstance(permission, ThisObject):
        func = getattr(model, permission.name, None) if model is not None else None
        doc = _first_doc_line(func)
        return f"{permission.name}(user)" + (f" — {doc}" if doc else "")
    if isinstance(permission, partial):
        names = [arg for arg in permission.args if isinstance(arg, str)]
        if names:
            return f"Django-permission «{names[0]}»"
    return _first_doc_line(permission) or getattr(permission, "__name__", "проверка прав")


def _condition_labels(conditions, model=None) -> list[dict]:
    labels = []
    for item in conditions or []:
        if isinstance(item, ThisObject):
            name = item.name
            func = getattr(model, name, None) if model is not None else None
        else:
            func = item
            name = getattr(item, "__name__", str(item))
        labels.append({"name": name, "description": _first_doc_line(func)})
    return labels


def _payload_fields(info) -> list[str]:
    custom = getattr(info, "custom", None) or {}
    return list(custom.get("payload", []))


def _target_kind(info) -> str:
    """Как определяется целевой статус перехода.

    * ``static`` — цель объявлена в декораторе;
    * ``return_value`` — цель возвращает сам метод (``target=RETURN_VALUE(...)``);
    * ``get_state`` — цель вычисляется функцией;
    * ``guard`` — перехода состояния нет (только побочный эффект).
    """
    target = info.target
    if target is None:
        return "guard"
    if isinstance(target, State.RETURN_VALUE):
        return "return_value"
    if isinstance(target, State.GET_STATE):
        return "get_state"
    return "static"


def _effective_targets(info, current_state=None) -> list[str]:
    """Цели перехода, которые реально достижимы из ``current_state``.

    Для ``RETURN_VALUE`` объявленный набор — это лишь разрешённые значения:
    из конкретного статуса метод вернёт этот же статус, поэтому лишние рёбра
    на схеме рисовать не нужно.
    """
    targets = [str(target) for target in info.declared_targets()]
    if _target_kind(info) == "return_value" and current_state is not None:
        narrowed = [target for target in targets if target == str(current_state)]
        if narrowed:
            return narrowed
    return targets


def describe_transitions(instance, user=None, field_name: str = "state") -> list[dict]:
    """Описывает переходы из текущего статуса — их рисует клиент и админка.

    Для каждого перехода: можно ли выполнить сейчас, почему нельзя, какие поля
    нужно передать и куда объект попадёт.
    """
    field = get_state_field(instance, field_name)
    current = field.get_state(instance)
    described: list[dict] = []

    for info in instance.get_all_state_transitions():
        source = info.source
        if source != "*" and source != current:
            continue

        unmet = info.get_unmet_condition(instance)
        conditions_met = unmet is None
        reason = _condition_reason(*unmet) if unmet else ""
        allowed_by_perm = bool(info.has_perm(instance, user)) if user is not None else True
        targets = _effective_targets(info, current)
        allowed = conditions_met and allowed_by_perm

        if not conditions_met:
            blocked_reason = reason
        elif not allowed_by_perm:
            blocked_reason = (
                f"Недостаточно прав: {_permission_label(info.permission, type(instance))}"
            )
        else:
            blocked_reason = ""

        described.append(
            {
                "name": info.name,
                "label": info.label,
                "source": str(source),
                "targets": targets,
                "target": targets[0] if len(targets) == 1 else None,
                "allowed": allowed,
                "conditions_met": conditions_met,
                "has_permission": allowed_by_perm,
                "reason": blocked_reason,
                "payload_fields": _payload_fields(info),
                "on_error": str(info.on_error) if info.on_error else None,
                "permission": _permission_label(info.permission, type(instance)),
                "conditions": _condition_labels(info.conditions, type(instance)),
                "target_kind": _target_kind(info),
                "url": None,  # заполняется в API-слое
            }
        )

    described.sort(key=lambda item: (not item["allowed"], item["label"]))
    return described


def describe_all_transitions(model, field_name: str = "state") -> list[dict]:
    """Статическое описание автомата (для документации и диаграммы)."""
    field = get_state_field(model, field_name)
    rows = []
    seen = set()
    for info in field.get_all_transitions(model):
        key = (info.name, str(info.source))
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "name": info.name,
                "label": info.label,
                "source": str(info.source),
                "targets": _effective_targets(info, info.source),
                "target_kind": _target_kind(info),
                "on_error": str(info.on_error) if info.on_error else None,
                "conditions": _condition_labels(info.conditions, model),
                "permission": _permission_label(info.permission, model),
                "payload_fields": _payload_fields(info),
            }
        )
    rows.sort(key=lambda row: (row["source"], row["name"]))
    return rows


def perform_transition(instance, name: str, *, actor=None, save: bool = True, **kwargs):
    """Выполняет переход и сохраняет объект.

    * проверяет права пользователя (``PermissionDenied``);
    * при ``on_error`` сохраняет аварийный статус даже после исключения;
    * исключения django-fsm пробрасываются наружу — их обрабатывает
      :mod:`config.exceptions` (409) и админка (сообщение пользователю).
    """
    bound = get_transition_method(instance, name)
    if bound is None:
        raise TransitionNotAllowed(f"Неизвестный переход «{name}»")

    # Права проверяем, только если переход в принципе возможен из текущего статуса:
    # иначе «не тот статус» превратился бы в 403 вместо честного 409.
    if (
        actor is not None
        and bound.can_proceed(check_conditions=False)
        and not bound.has_perm(actor)
    ):
        raise PermissionDenied(f"Переход «{bound.label}» недоступен для этого пользователя")

    with actor_as(actor):
        try:
            bound(**kwargs)
        except Exception:
            if save:
                instance.save()  # фиксируем on_error-статус и побочные эффекты
            raise
        if save:
            instance.save()
    return instance
