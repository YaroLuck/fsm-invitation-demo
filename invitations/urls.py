from django.urls import path

from invitations.views import client_view

urlpatterns = [
    path("", client_view, name="client"),
]
