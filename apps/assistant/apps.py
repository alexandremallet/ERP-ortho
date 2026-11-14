from django.apps import AppConfig


class AssistantConfig(AppConfig):
    name = "apps.assistant"
    label = "assistant"
    verbose_name = "Assistant"

    def ready(self):
        from .competences import ESSAI
        from .registre import enregistrer

        enregistrer(ESSAI)
