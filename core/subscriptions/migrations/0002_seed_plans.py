"""Четыре тарифа из предложения (vstudio2-notes/dec08/research/C2_proposal.md).

Все выключены (is_active=False) и режим продажи off: включает владелец в админке
«Подписки», когда утвердит цены. Повторный прогон и уже существующие коды не трогает.
"""
from decimal import Decimal

from django.db import migrations

PLANS = (
    # код, название, EN, KG, кредитов в неделю, сом в месяц, сом в год, выделить, порядок
    ("start", "Старт", "Start", "Старт", 168, "490", "4990", False, 10),
    ("plus", "Плюс", "Plus", "Плюс", 350, "990", "9990", True, 20),
    ("pro", "Про", "Pro", "Про", 700, "1990", "19990", False, 30),
    ("ultra", "Ультра", "Ultra", "Ультра", 1400, "3990", "39990", False, 40),
)


def seed(apps, schema_editor):
    Plan = apps.get_model("subscriptions", "SubscriptionPlan")
    for code, name, name_en, name_kg, weekly, month, year, featured, order in PLANS:
        Plan.objects.get_or_create(code=code, defaults={
            "name": name, "name_en": name_en, "name_kg": name_kg, "weekly_credits": weekly,
            "price_month": Decimal(month), "price_year": Decimal(year), "currency": "KGS",
            "is_active": False, "featured": featured, "sort_order": order,
        })


class Migration(migrations.Migration):

    dependencies = [("subscriptions", "0001_initial")]

    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
