"""REST API демо-проекта.

Ключевая идея: клиент не знает правил бизнес-процесса. Он спрашивает у API
«какие переходы сейчас доступны?» (``GET /api/invitations/{id}/transitions/``)
и рисует кнопки, а выполнение — это ``POST`` в тот же ресурс. Все проверки
(исходный статус, условия, права) делает django-fsm.
"""

from __future__ import annotations

from django.contrib.auth import authenticate, login, logout
from django.db.models import Count, Q
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.reverse import reverse
from rest_framework.views import APIView

from invitations import charts
from invitations.fsm import (
    describe_transitions,
    get_transition_method,
    payload_fields,
    perform_transition,
)
from invitations.models import Event, Invitation, InvitationState
from invitations.serializers import (
    EventSerializer,
    InvitationLogSerializer,
    InvitationSerializer,
    TransitionRequestSerializer,
)
from invitations.services import DeliveryError


def _transition_url(request, pk: int, name: str) -> str:
    try:
        return reverse("invitation-transition", args=[pk, name], request=request)
    except Exception:  # pragma: no cover - запасной вариант
        return f"/api/invitations/{pk}/transitions/{name}/"


def _payload_fields_for(invitation: Invitation, name: str) -> list[str]:
    """Какие поля запроса переход готов принять (объявлено в ``custom``)."""
    return payload_fields(invitation, name)


class InvitationViewSet(viewsets.ModelViewSet):
    """CRUD приглашений + выполнение переходов конечного автомата."""

    queryset = Invitation.objects.select_related("event").all()
    serializer_class = InvitationSerializer
    permission_classes = [AllowAny]  # чтение открыто, переходы проверяет FSM

    def get_permissions(self):
        if self.action in {"create", "update", "partial_update", "destroy"}:
            return [IsAuthenticated()]
        return super().get_permissions()

    def get_queryset(self):
        queryset = super().get_queryset()
        params = self.request.query_params

        if state := params.get("state"):
            queryset = queryset.filter(state__in=[s.strip() for s in state.split(",")])
        if event := params.get("event"):
            queryset = queryset.filter(event_id=event)
        if search := params.get("search"):
            queryset = queryset.filter(
                Q(guest_name__icontains=search) | Q(guest_email__icontains=search)
            )
        if params.get("overdue") == "1":
            queryset = queryset.filter(
                expires_at__isnull=False,
                expires_at__lte=timezone.now(),
                state__in=[InvitationState.SENT, InvitationState.VIEWED],
            )
        return queryset

    # --- переходы ----------------------------------------------------------

    @action(
        detail=True,
        methods=["get"],
        url_path="transitions",
        permission_classes=[AllowAny],
    )
    def transitions(self, request, pk=None):
        """Какие переходы доступны из текущего статуса и почему недоступны остальные."""
        invitation = self.get_object()
        described = describe_transitions(invitation, request.user)
        for item in described:
            item["url"] = _transition_url(request, invitation.pk, item["name"])
        return Response(
            {
                "id": invitation.pk,
                "current_state": invitation.state,
                "current_state_display": invitation.get_state_display(),
                "is_terminal": invitation.is_terminal,
                "transitions": described,
            }
        )

    @action(
        detail=True,
        methods=["post"],
        url_path="transitions/(?P<name>[a-z_][a-z0-9_]*)",
        permission_classes=[IsAuthenticated],
    )
    def transition(self, request, pk=None, name=None):
        """Выполняет переход. Отказ автомата приходит как 409 с причиной."""
        invitation = self.get_object()

        if get_transition_method(invitation, name) is None:
            return Response(
                {
                    "error": "unknown_transition",
                    "detail": f"Переход «{name}» не объявлен в конечного автомате",
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        payload_fields = _payload_fields_for(invitation, name)
        data = {key: request.data[key] for key in payload_fields if key in request.data}
        if payload_fields:
            validator = TransitionRequestSerializer(data=data)
            validator.is_valid(raise_exception=True)
            data = dict(validator.validated_data)

        # Без transaction.atomic(): при on_error аварийный статус должен остаться в БД.
        try:
            perform_transition(invitation, name, actor=request.user, **data)
        except DeliveryError as exc:
            # Побочный эффект упал, но on_error уже перевёл объект в аварийный статус.
            invitation.refresh_from_db()
            return Response(
                {
                    "error": "side_effect_failed",
                    "detail": str(exc),
                    "state": invitation.state,
                    "state_display": invitation.get_state_display(),
                    "invitation": self.get_serializer(invitation).data,
                },
                status=status.HTTP_409_CONFLICT,
            )

        invitation.refresh_from_db()
        return Response(self.get_serializer(invitation).data)

    @action(detail=True, methods=["get"], url_path="logs", permission_classes=[AllowAny])
    def logs(self, request, pk=None):
        """Журнал переходов конкретного приглашения."""
        invitation = self.get_object()
        logs = invitation.logs.select_related("actor").all()
        return Response(InvitationLogSerializer(logs, many=True).data)

    # --- аналитика ---------------------------------------------------------

    @action(detail=False, methods=["get"], permission_classes=[AllowAny])
    def stats(self, request):
        counts = charts.state_counts(Invitation.objects.all())
        by_event = list(
            Invitation.objects.values("event__id", "event__title", "state")
            .annotate(total=Count("id"))
            .order_by("event__id", "state")
        )
        return Response(
            {
                "total": sum(counts.values()),
                "by_state": [
                    {"state": value, "label": label, "count": counts.get(value, 0)}
                    for value, label in InvitationState.choices
                ],
                "by_event": by_event,
            }
        )


class EventViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Event.objects.all()
    serializer_class = EventSerializer
    permission_classes = [AllowAny]


class ChartView(APIView):
    """Диаграмма автомата: JSON-граф, DOT и ссылка на SVG."""

    permission_classes = [AllowAny]
    authentication_classes: list = []

    def get(self, request):
        counts = charts.state_counts(Invitation.objects.all())
        return Response(
            {
                "states": charts.state_choices(Invitation),
                "counts": counts,
                "graph": charts.build_graph(Invitation),
                "dot": charts.build_dot(Invitation, counts=counts),
                "dot_plain": charts.library_dot(Invitation),
                "svg_url": reverse("chart-svg", request=request),
                "dot_url": reverse("chart-dot", request=request),
            }
        )


@api_view(["GET"])
@permission_classes([AllowAny])
def chart_svg(request):
    counts = charts.state_counts(Invitation.objects.all())
    styled = request.query_params.get("plain") != "1"
    dot = charts.build_dot(Invitation, counts=counts, styled=styled)
    svg = charts.render_svg(dot)
    if svg is None:
        return HttpResponse(
            "<svg xmlns='http://www.w3.org/2000/svg' width='420' height='40'>"
            "<text x='10' y='24'>graphviz не установлен — доступен только DOT</text>"
            "</svg>",
            content_type="image/svg+xml",
        )
    return HttpResponse(svg, content_type="image/svg+xml")


@api_view(["GET"])
@permission_classes([AllowAny])
def chart_dot(request):
    counts = charts.state_counts(Invitation.objects.all())
    styled = request.query_params.get("plain") != "1"
    dot = charts.build_dot(Invitation, counts=counts, styled=styled)
    return HttpResponse(dot, content_type="text/vnd.graphviz")


def django_request(request):
    """DRF оборачивает HttpRequest; auth-функции Django работают с оригиналом."""
    return getattr(request, "_request", request)


def session_payload(user) -> dict:
    """Что клиенту нужно знать о текущем пользователе и его FSM-правах."""
    authenticated = bool(user and user.is_authenticated)
    can_cancel = bool(authenticated and user.has_perm("invitations.can_cancel_invitation"))
    return {
        "authenticated": authenticated,
        "username": user.username if authenticated else None,
        "is_staff": bool(authenticated and user.is_staff),
        "permissions": {
            "can_cancel_invitation": can_cancel,
            "can_manage_invitations": can_cancel or bool(authenticated and user.is_staff),
        },
        "states": [{"value": value, "label": label} for value, label in InvitationState.choices],
    }


class SessionView(APIView):
    """Кто текущий пользователь и какие FSM-права у него есть."""

    permission_classes = [AllowAny]
    # аутентификация — стандартная (сессия/Basic), чтобы видеть request.user

    def get(self, request):
        return Response(session_payload(request.user))


class LoginView(APIView):
    """Вход по логину/паролю.

    ``authentication_classes`` пусты намеренно: до входа сессии нет, а DRF без
    аутентификаторов не требует CSRF-заголовок. Клиент всё равно его присылает.
    """

    permission_classes = [AllowAny]
    authentication_classes: list = []

    def post(self, request):
        username = (request.data.get("username") or "").strip()
        password = request.data.get("password") or ""
        user = authenticate(django_request(request), username=username, password=password)
        if user is None:
            return Response(
                {"detail": "Неверное имя пользователя или пароль"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        login(django_request(request), user)
        return Response(session_payload(user))


class LogoutView(APIView):
    permission_classes = [AllowAny]
    authentication_classes: list = []

    def post(self, request):
        underlying = django_request(request)
        logout(underlying)
        return Response(session_payload(underlying.user))


@api_view(["GET"])
@permission_classes([AllowAny])
def health(request):
    """Проверка живости для smoke-теста в GitHub Actions."""
    return Response(
        {
            "status": "ok",
            "invitations": Invitation.objects.count(),
            "events": Event.objects.count(),
            "states": [value for value, _ in InvitationState.choices],
        }
    )


@api_view(["GET"])
@permission_classes([AllowAny])
def api_root(request):
    return Response(
        {
            "invitations": reverse("invitation-list", request=request),
            "events": reverse("event-list", request=request),
            "stats": reverse("invitation-stats", request=request),
            "chart": reverse("chart", request=request),
            "session": reverse("session", request=request),
            "login": reverse("login", request=request),
            "logout": reverse("logout", request=request),
            "health": reverse("health", request=request),
            "admin": "/admin/",
            "client": "/",
        }
    )
