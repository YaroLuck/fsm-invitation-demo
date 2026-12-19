"""Сериализаторы DRF для приглашений, событий и журнала переходов."""

from __future__ import annotations

from rest_framework import serializers

from invitations.fsm import describe_transitions
from invitations.models import Event, Invitation, InvitationLog


class EventSerializer(serializers.ModelSerializer):
    seats_left = serializers.IntegerField(read_only=True)
    accepted_count = serializers.IntegerField(read_only=True)
    is_started = serializers.BooleanField(read_only=True)

    class Meta:
        model = Event
        fields = [
            "id",
            "title",
            "starts_at",
            "capacity",
            "accepted_count",
            "seats_left",
            "is_started",
        ]


class InvitationLogSerializer(serializers.ModelSerializer):
    actor = serializers.SlugRelatedField(slug_field="username", read_only=True)
    is_error = serializers.BooleanField(read_only=True)

    class Meta:
        model = InvitationLog
        fields = [
            "id",
            "transition",
            "label",
            "source",
            "target",
            "actor",
            "error",
            "is_error",
            "created_at",
        ]


class InvitationSerializer(serializers.ModelSerializer):
    state_display = serializers.CharField(source="get_state_display", read_only=True)
    event_title = serializers.CharField(source="event.title", read_only=True)
    seats_left = serializers.IntegerField(source="event.seats_left", read_only=True)
    is_terminal = serializers.BooleanField(read_only=True)
    transitions = serializers.SerializerMethodField()

    class Meta:
        model = Invitation
        fields = [
            "id",
            "event",
            "event_title",
            "guest_name",
            "guest_email",
            "message",
            "state",
            "state_display",
            "expires_at",
            "sent_at",
            "viewed_at",
            "responded_at",
            "decline_reason",
            "delivery_error",
            "reminders_sent",
            "seats_left",
            "simulate_delivery_failure",
            "is_terminal",
            "transitions",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "state",
            "sent_at",
            "viewed_at",
            "responded_at",
            "decline_reason",
            "delivery_error",
            "reminders_sent",
            "created_at",
            "updated_at",
        ]

    def get_transitions(self, obj: Invitation) -> list[dict]:
        """Доступные переходы: их рисует клиент как кнопки.

        В списке это выключено (``?transitions=0``), чтобы не множить запросы.
        """
        request = self.context.get("request")
        if request is None or request.query_params.get("transitions") == "0":
            return []
        user = getattr(request, "user", None)
        return describe_transitions(obj, user)


class TransitionRequestSerializer(serializers.Serializer):
    """Тело запроса на переход.

    Конкретные поля определяет сам переход через ``custom={"payload": [...]}``
    в декораторе ``@transition`` — сериализатор только валидирует общий случай.
    """

    reason = serializers.CharField(
        required=False, allow_blank=True, max_length=300, label="Причина"
    )
