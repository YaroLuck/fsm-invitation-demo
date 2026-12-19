"""Регистрация моделей в Django-админке.

``FSMTransitionAdminMixin`` добавляет кнопки переходов в форму объекта и ссылку
на диаграмму состояний в список — без единой строчки бизнес-логики здесь.
"""

from __future__ import annotations

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.utils.html import format_html
from django_fsm import TransitionNotAllowed
from django_fsm.fields import ConcurrentTransition

from invitations.fsm import perform_transition
from invitations.fsm_admin import FSMTransitionAdminMixin
from invitations.models import Event, Invitation, InvitationLog

admin.site.site_header = "Демо django-fsm · Приглашения"
admin.site.site_title = "django-fsm demo"
admin.site.index_title = "Приглашения и конечный автомат статусов"


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ("title", "starts_at", "capacity", "seats_info")
    search_fields = ("title",)
    date_hierarchy = "starts_at"

    @admin.display(description="Места")
    def seats_info(self, obj: Event) -> str:
        return format_html("{} / {} принято", obj.seats_left, obj.capacity)


class InvitationLogInline(admin.TabularInline):
    model = InvitationLog
    extra = 0
    can_delete = False
    fields = ("created_at", "transition", "label", "source", "target", "actor", "error")
    readonly_fields = fields
    verbose_name = "Запись журнала"
    verbose_name_plural = "Журнал переходов (пишется сигналами django-fsm)"

    def has_add_permission(self, request, obj=None) -> bool:
        return False


@admin.register(Invitation)
class InvitationAdmin(FSMTransitionAdminMixin, admin.ModelAdmin):
    change_form_template = "admin/fsm/change_form.html"
    change_list_template = "admin/fsm/change_list.html"

    list_display = (
        "id",
        "guest_name",
        "event",
        "fsm_state_badge",
        "expires_at",
        "reminders_sent",
        "updated_at",
    )
    list_filter = ("state", "event", "simulate_delivery_failure")
    search_fields = ("guest_name", "guest_email", "message", "decline_reason")
    date_hierarchy = "created_at"
    readonly_fields = (
        "sent_at",
        "viewed_at",
        "responded_at",
        "decline_reason",
        "delivery_error",
        "reminders_sent",
        "created_at",
        "updated_at",
    )
    fieldsets = (
        (None, {"fields": ("event", "guest_name", "guest_email", "message")}),
        (
            "Состояние автомата",
            {
                "fields": (
                    "state",
                    "expires_at",
                    "simulate_delivery_failure",
                )
            },
        ),
        (
            "Служебные поля (заполняются переходами)",
            {
                "classes": ("collapse",),
                "fields": (
                    "sent_at",
                    "viewed_at",
                    "responded_at",
                    "decline_reason",
                    "delivery_error",
                    "reminders_sent",
                    "created_at",
                    "updated_at",
                ),
            },
        ),
    )
    inlines = [InvitationLogInline]
    actions = ("remind_selected", "expire_overdue", "cancel_selected")

    # --- массовые действия: тот же perform_transition, что и в API ---------

    def _bulk(self, request, queryset, transition_name: str, success_text: str):
        done, skipped = 0, []
        for obj in queryset.select_related("event"):
            try:
                perform_transition(obj, transition_name, actor=request.user)
            except DjangoPermissionDenied:
                skipped.append(f"#{obj.pk}: нет прав")
            except TransitionNotAllowed as exc:
                skipped.append(f"#{obj.pk}: {exc}")
            except ConcurrentTransition:
                skipped.append(f"#{obj.pk}: состояние изменилось параллельно")
            else:
                done += 1
        message = f"{success_text}: {done} шт."
        if skipped:
            message += " Пропущены — " + "; ".join(skipped[:5])
            if len(skipped) > 5:
                message += f" …и ещё {len(skipped) - 5}"
            self.message_user(request, message, level=messages.WARNING)
        else:
            self.message_user(request, message, level=messages.SUCCESS)

    @admin.action(description="Отправить напоминание (FSM: remind)")
    def remind_selected(self, request, queryset):
        self._bulk(request, queryset, "remind", "Напоминания отправлены")

    @admin.action(description="Просрочить неотвеченные (FSM: expire)")
    def expire_overdue(self, request, queryset):
        self._bulk(request, queryset, "expire", "Просрочено")

    @admin.action(description="Отменить выбранные (FSM: cancel)")
    def cancel_selected(self, request, queryset):
        self._bulk(request, queryset, "cancel", "Отменено")


@admin.register(InvitationLog)
class InvitationLogAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "invitation",
        "transition",
        "source",
        "target",
        "actor",
        "status_mark",
    )
    list_filter = ("transition", "source", "target")
    search_fields = ("invitation__guest_name", "invitation__guest_email", "error")
    readonly_fields = [field.name for field in InvitationLog._meta.concrete_fields]
    date_hierarchy = "created_at"

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return request.user.is_superuser

    @admin.display(description="Результат")
    def status_mark(self, obj: InvitationLog) -> str:
        if obj.is_error:
            return format_html('<span class="fsm-badge fsm-badge--failed">ошибка</span>')
        return format_html('<span class="fsm-badge fsm-badge--accepted">ок</span>')
