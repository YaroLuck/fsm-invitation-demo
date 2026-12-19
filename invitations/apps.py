from django.apps import AppConfig


class InvitationsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "invitations"
    verbose_name = "Приглашения (демо django-fsm)"

    def ready(self) -> None:
        from invitations.signals import register_signals

        register_signals()
