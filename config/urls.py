"""Корневые URL-ы проекта."""

from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("invitations.api_urls")),
    path("", include("invitations.urls")),
]
