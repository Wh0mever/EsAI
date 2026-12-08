from django.urls import path

from . import views

app_name = "subscriptions"

urlpatterns = [
    path("", views.SubscriptionsView.as_view(), name="list"),
    path("checkout/", views.CheckoutView.as_view(), name="checkout"),
]
