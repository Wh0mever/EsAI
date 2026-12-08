"""Django-админка подписок — для поддержки. Тарифы и цены правят в новой админке
(/admin-new/subscriptions): там проверки и журнал действий. Удалять нельзя ни
тариф, ни подписку: на них держатся оплаты и журнал кредитов.
"""
from django.contrib import admin

from .models import AllowanceWindow, Subscription, SubscriptionCharge, SubscriptionPlan


class _NoDelete:
    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SubscriptionPlan)
class SubscriptionPlanAdmin(_NoDelete, admin.ModelAdmin):
    list_display = ("name", "code", "weekly_credits", "price_month", "price_year", "is_active", "sort_order")
    list_filter = ("is_active",)


class ChargeInline(_NoDelete, admin.TabularInline):
    model = SubscriptionCharge
    extra = 0
    readonly_fields = ("payment", "kind", "period", "days", "amount", "currency", "refunded_at", "created_at")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class WindowInline(_NoDelete, admin.TabularInline):
    model = AllowanceWindow
    extra = 0
    readonly_fields = ("index", "starts_at", "ends_at", "credits", "closed_at", "burned")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Subscription)
class SubscriptionAdmin(_NoDelete, admin.ModelAdmin):
    list_display = ("id", "user", "plan", "period", "weekly_credits", "status", "starts_at", "ends_at")
    list_filter = ("status", "period", "plan")
    search_fields = ("user__email",)
    readonly_fields = ("user", "plan", "period", "weekly_credits", "price", "currency", "created_at")
    inlines = [ChargeInline, WindowInline]

    def has_add_permission(self, request):
        # Подписка появляется только из оплаты: без неё не было бы ни чека, ни возврата.
        return False
