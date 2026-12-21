from django.apps import AppConfig


class AdminapiConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "adminapi"
    verbose_name = "Админ-панель (API)"

    def ready(self):
        # Вход Django (/admin/) — под тем же замком от подбора, что и /admin-new.
        from django.contrib import admin

        from .login_guard import GuardedAdminLoginForm

        admin.site.login_form = GuardedAdminLoginForm
