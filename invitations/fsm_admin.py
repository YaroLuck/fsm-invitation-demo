"""Многоразовый миксин: кнопки переходов конечного автомата в Django-админке.

``django-fsm`` не навязывает способ показа переходов в админке, поэтому здесь
минимальная реализация (~100 строк), которая использует те же API, что и REST:
``get_all_state_transitions()``, ``can_proceed()``, ``has_perm()``.
"""

from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import HttpResponse, HttpResponseRedirect
from django.urls import path, reverse
from django.utils.html import format_html
from django_fsm import TransitionNotAllowed
from django_fsm.fields import ConcurrentTransition

from invitations.charts import build_dot, render_svg
from invitations.fsm import (
    describe_transitions,
    get_state_field,
    payload_fields,
    perform_transition,
)


class FSMTransitionAdminMixin:
    """Добавляет в форму объекта кнопки доступных переходов и диаграмму."""

    fsm_field = "state"
    fsm_transition_input = "_fsm_transition"
    fsm_reason_input = "reason"
    fsm_change_form_template = "admin/fsm/change_form.html"

    # --- внешний вид -------------------------------------------------------

    def fsm_state_badge(self, obj) -> str:
        field = get_state_field(type(obj), self.fsm_field)
        value = field.get_state(obj)
        labels = dict(field.choices or ())
        label = labels.get(value, value)
        return format_html('<span class="fsm-badge fsm-badge--{}">{}</span>', value, label)

    fsm_state_badge.short_description = "Статус"
    fsm_state_badge.allow_tags = True

    def get_readonly_fields(self, request, obj=None):
        readonly = list(super().get_readonly_fields(request, obj))
        if self.fsm_field not in readonly:
            readonly.append(self.fsm_field)
        return readonly

    # --- URL-ы -------------------------------------------------------------

    def get_urls(self):
        opts = self.model._meta
        info = opts.app_label, opts.model_name
        custom = [
            path(
                "fsm-chart/",
                self.admin_site.admin_view(self.fsm_chart_view),
                name=f"{info[0]}_{info[1]}_fsm_chart",
            ),
        ]
        return custom + super().get_urls()

    def fsm_chart_view(self, request):
        svg = render_svg(build_dot(self.model, self.fsm_field))
        if svg is None:
            svg = (
                "<svg xmlns='http://www.w3.org/2000/svg' width='420' height='40'>"
                "<text x='10' y='24'>graphviz не установлен</text></svg>"
            )
        return HttpResponse(svg, content_type="image/svg+xml")

    # --- контекст формы ----------------------------------------------------

    def fsm_context(self, request, obj) -> dict:
        field = get_state_field(self.model, self.fsm_field)
        labels = dict(field.choices or ())
        opts = self.model._meta
        chart_url = reverse(
            f"admin:{opts.app_label}_{opts.model_name}_fsm_chart",
            current_app=self.admin_site.name,
        )

        transitions = []
        for item in describe_transitions(obj, request.user, self.fsm_field) if obj else []:
            transitions.append(
                {
                    **item,
                    "target_labels": [labels.get(t, t) for t in item["targets"]],
                    "payload_fields": payload_fields(obj, item["name"]) if obj else [],
                }
            )

        return {
            "fsm_field_name": self.fsm_field,
            "fsm_state": labels.get(field.get_state(obj), "") if obj else "",
            "fsm_transitions": transitions,
            "fsm_chart_url": chart_url,
            "fsm_transition_input": self.fsm_transition_input,
        }

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        obj = self.get_object(request, object_id) if object_id else None

        if (
            request.method == "POST"
            and obj is not None
            and self.fsm_transition_input in request.POST
        ):
            return self._perform_transition(request, obj)

        context = {**(extra_context or {}), **self.fsm_context(request, obj)}
        return super().changeform_view(request, object_id, form_url, context)

    def changelist_view(self, request, extra_context=None):
        opts = self.model._meta
        context = {
            **(extra_context or {}),
            "fsm_chart_url": reverse(
                f"admin:{opts.app_label}_{opts.model_name}_fsm_chart",
                current_app=self.admin_site.name,
            ),
        }
        return super().changelist_view(request, context)

    # --- выполнение перехода ----------------------------------------------

    def _perform_transition(self, request, obj):
        name = request.POST[self.fsm_transition_input]
        source = get_state_field(type(obj), self.fsm_field).get_state(obj)
        kwargs = {field: request.POST.get(field, "") for field in payload_fields(obj, name)}

        try:
            perform_transition(obj, name, actor=request.user, **kwargs)
        except DjangoPermissionDenied as exc:
            messages.error(request, f"Недостаточно прав: {exc}")
        except TransitionNotAllowed as exc:
            messages.error(request, f"Переход отклонён автоматом: {exc}")
        except ConcurrentTransition:
            messages.error(
                request,
                "Статус в базе изменился, пока вы открывали форму. Обновите страницу.",
            )
        except Exception as exc:  # noqa: BLE001 - показываем причину в демо
            messages.error(request, f"{type(exc).__name__}: {exc}")
        else:
            messages.success(
                request,
                f"Выполнен переход «{obj.get_state_display()}»: {source} → "
                f"{get_state_field(type(obj), self.fsm_field).get_state(obj)}",
            )

        opts = self.model._meta
        url = reverse(
            f"admin:{opts.app_label}_{opts.model_name}_change",
            args=[obj.pk],
            current_app=self.admin_site.name,
        )
        return HttpResponseRedirect(url)
