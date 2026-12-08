from django.urls import path

from . import views_manage

app_name = "subscriptions_manage"

urlpatterns = [
    path("", views_manage.SubscriptionsManageView.as_view(), name="overview"),
    path("settings/", views_manage.SettingsView.as_view(), name="settings"),
    path("plans/", views_manage.PlansView.as_view(), name="plans"),
    path("plans/<int:pk>/", views_manage.PlanDetailView.as_view(), name="plan"),
]
