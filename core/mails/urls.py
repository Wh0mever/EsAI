from django.urls import path

from .views import unsubscribe_view

urlpatterns = [
    # Отписка по ссылке из письма рассылки (и «в один клик» от почтовых сервисов).
    path("unsubscribe/<str:token>/", unsubscribe_view, name="mails-unsubscribe"),
]
