"""URL-ы REST API."""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from invitations import api

router = DefaultRouter()
router.register("invitations", api.InvitationViewSet, basename="invitation")
router.register("events", api.EventViewSet, basename="event")

urlpatterns = [
    path("", api.api_root, name="api-root"),
    path("health/", api.health, name="health"),
    path("chart/", api.ChartView.as_view(), name="chart"),
    path("chart.svg", api.chart_svg, name="chart-svg"),
    path("chart.dot", api.chart_dot, name="chart-dot"),
    path("auth/session/", api.SessionView.as_view(), name="session"),
    path("auth/login/", api.LoginView.as_view(), name="login"),
    path("auth/logout/", api.LogoutView.as_view(), name="logout"),
    path("", include(router.urls)),
]
