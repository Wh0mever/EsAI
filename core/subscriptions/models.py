"""Подписки EsAI (ТЗ Fara 08.12.2026, C2): недельная норма кредитов на месяц или на год.

- SubscriptionPlan — тариф: недельная норма кредитов и цены за месяц и за год (сом).
- Subscription — подписка человека: тариф, период, срок. Норма и цена — снимок на
  момент оплаты: правка тарифа в админке купленное не меняет.
- SubscriptionCharge — оплата, которая завела или продлила подписку. payment уникален:
  это и есть защита от двойного исполнения одного платежа (постбэк, сверка и вебхук
  могут прийти одновременно).
- AllowanceWindow — неделя подписки: сколько кредитов нормы пришло на баланс и когда
  сгорает неистраченный остаток.

Кредиты нормы лежат на общем балансе, как Creator Credits: в журнале TokenTransaction
начисление — причина "subscription", сгоревший остаток — "subscription_expire".
Как считается остаток нормы и когда он сгорает — subscriptions/service.py.
"""
from __future__ import annotations

import math
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

PERIOD_MONTH = "month"
PERIOD_YEAR = "year"
PERIOD_CHOICES = ((PERIOD_MONTH, "Месяц"), (PERIOD_YEAR, "Год"))
PERIOD_DAYS = {PERIOD_MONTH: 30, PERIOD_YEAR: 365}
WEEK = timedelta(days=7)


def credits_per_days(weekly: int, days: int) -> int:
    """Сколько кредитов нормы приходит за days дней (последняя неделя — пропорционально)."""
    full, rest = divmod(int(days), 7)
    return int(weekly) * full + (math.ceil(int(weekly) * rest / 7) if rest else 0)


class SubscriptionPlan(models.Model):
    code = models.SlugField("Код", max_length=32, unique=True)
    name = models.CharField("Название", max_length=60)
    name_en = models.CharField("Название (EN)", max_length=60, blank=True, default="")
    name_kg = models.CharField("Название (KG)", max_length=60, blank=True, default="")
    description = models.CharField("Подпись", max_length=200, blank=True, default="")
    description_en = models.CharField("Подпись (EN)", max_length=200, blank=True, default="")
    description_kg = models.CharField("Подпись (KG)", max_length=200, blank=True, default="")
    weekly_credits = models.PositiveIntegerField("Кредитов в неделю")
    price_month = models.DecimalField("Цена за месяц", max_digits=10, decimal_places=2,
                                      null=True, blank=True)
    price_year = models.DecimalField("Цена за год", max_digits=10, decimal_places=2,
                                     null=True, blank=True)
    currency = models.CharField("Валюта", max_length=3, default="KGS")
    is_active = models.BooleanField("Продаётся", default=False)
    featured = models.BooleanField("Выделить", default=False)
    sort_order = models.IntegerField("Порядок", default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "id"]
        verbose_name = "Тариф подписки"
        verbose_name_plural = "Тарифы подписки"

    def __str__(self):
        return f"{self.name} ({self.weekly_credits} кр/нед)"

    def price_for(self, period: str) -> Decimal | None:
        """Цена за период или None — такого периода у тарифа нет."""
        price = self.price_month if period == PERIOD_MONTH else self.price_year if period == PERIOD_YEAR else None
        if price is None or price <= 0:
            return None
        return price

    def credits_for(self, period: str) -> int:
        """Сколько кредитов нормы придёт за весь период (если тратить каждую неделю)."""
        return credits_per_days(self.weekly_credits, PERIOD_DAYS.get(period, 0))


class Subscription(models.Model):
    STATUS_ACTIVE = "active"
    STATUS_REFUNDED = "refunded"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = (
        (STATUS_ACTIVE, "Действует"),
        (STATUS_REFUNDED, "Деньги возвращены"),
        (STATUS_CANCELLED, "Отменена"),
    )

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="weekly_subscriptions", verbose_name="Пользователь")
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT,
                             related_name="subscriptions", verbose_name="Тариф")
    period = models.CharField("Период", max_length=8, choices=PERIOD_CHOICES)
    weekly_credits = models.PositiveIntegerField("Кредитов в неделю")
    price = models.DecimalField("Цена", max_digits=10, decimal_places=2)
    currency = models.CharField("Валюта", max_length=3, default="KGS")
    status = models.CharField("Статус", max_length=12, choices=STATUS_CHOICES,
                              default=STATUS_ACTIVE, db_index=True)
    starts_at = models.DateTimeField("Начало", db_index=True)
    ends_at = models.DateTimeField("Конец", db_index=True)
    cancelled_at = models.DateTimeField("Отменена", null=True, blank=True)
    note = models.CharField("Заметка", max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-starts_at", "-id"]
        verbose_name = "Подписка"
        verbose_name_plural = "Подписки"
        indexes = [models.Index(fields=["user", "status", "ends_at"], name="subs_user_status_end")]

    def __str__(self):
        return f"{self.user_id}: {self.plan_id} {self.period} до {self.ends_at:%d.%m.%Y}"

    def is_live(self, now=None) -> bool:
        now = now or timezone.now()
        return self.status == self.STATUS_ACTIVE and self.starts_at <= now < self.ends_at

    def window_index(self, now) -> int:
        return int((now - self.starts_at) // WEEK)

    def window_bounds(self, index: int):
        start = self.starts_at + WEEK * int(index)
        return start, min(start + WEEK, self.ends_at)


class SubscriptionCharge(models.Model):
    KIND_START = "start"
    KIND_RENEW = "renew"
    KIND_QUEUED = "queued"
    KIND_CHOICES = ((KIND_START, "Оформление"), (KIND_RENEW, "Продление"),
                    (KIND_QUEUED, "Следом за текущей"))

    subscription = models.ForeignKey(Subscription, on_delete=models.CASCADE,
                                     related_name="charges", verbose_name="Подписка")
    payment = models.OneToOneField("payments.Payment", on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="subscription_charge", verbose_name="Платёж")
    kind = models.CharField("Что сделала", max_length=8, choices=KIND_CHOICES)
    period = models.CharField("Период", max_length=8, choices=PERIOD_CHOICES)
    days = models.PositiveIntegerField("Дней")
    amount = models.DecimalField("Сумма", max_digits=10, decimal_places=2)
    currency = models.CharField("Валюта", max_length=3, default="KGS")
    refunded_at = models.DateTimeField("Возвращена", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "Оплата подписки"
        verbose_name_plural = "Оплаты подписок"


class AllowanceWindow(models.Model):
    subscription = models.ForeignKey(Subscription, on_delete=models.CASCADE,
                                     related_name="windows", verbose_name="Подписка")
    index = models.PositiveIntegerField("Неделя №")
    starts_at = models.DateTimeField("Начало")
    ends_at = models.DateTimeField("Конец", db_index=True)
    credits = models.PositiveIntegerField("Начислено", default=0)
    closed_at = models.DateTimeField("Закрыта", null=True, blank=True, db_index=True)
    burned = models.PositiveIntegerField("Сгорело", default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["subscription_id", "index"]
        verbose_name = "Неделя подписки"
        verbose_name_plural = "Недели подписки"
        constraints = [models.UniqueConstraint(fields=["subscription", "index"], name="subs_window_once")]

    def __str__(self):
        return f"{self.subscription_id}#{self.index}: {self.credits} кр до {self.ends_at:%d.%m %H:%M}"
