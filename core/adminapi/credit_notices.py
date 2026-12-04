"""GET /api/manage/credit-notices/?days=30 — что дают напоминания о кредитах (ТЗ 04.12.2026).

По событиям CreditNoticeEvent за период:
  events      — сколько раз и скольким людям показали, закрыли, нажали кнопку;
  conversion  — сколько из увидевших потом купили (в течение 7 дней после показа):
                первая покупка (предложение первой покупки) и повторное пополнение
                (20 %/10 %), и какая выручка пришла от этих покупок по валютам.
Покупка = TokenTransaction(reason="purchase"), сумма — платёж по order_id из её meta.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count
from django.utils import timezone
from rest_framework.response import Response

from payments.models import Payment
from plans.low_balance import EVENT_KIND
from plans.models import CreditNoticeEvent, TokenTransaction

from .views import StaffAPIView

ATTRIBUTION = timedelta(days=7)


def report(days: int) -> dict:
    since = timezone.now() - timedelta(days=days)
    events = CreditNoticeEvent.objects.filter(created_at__gte=since)

    counts = {name: {"count": 0, "users": 0} for name in EVENT_KIND}
    for row in events.values("event").annotate(n=Count("id"), u=Count("user", distinct=True)):
        counts[row["event"]] = {"count": row["n"], "users": row["u"]}

    # Первый показ каждого вида напоминания каждому человеку за период.
    first_seen: dict[tuple[str, int], object] = {}
    clicked: set[tuple[str, int]] = set()
    for e in events.order_by("created_at").values("user_id", "kind", "event", "created_at"):
        group = "first" if e["kind"] == "first" else "warning"
        key = (group, e["user_id"])
        if e["event"].endswith("_shown") and key not in first_seen:
            first_seen[key] = e["created_at"]
        if e["event"].endswith("_click"):
            clicked.add(key)

    users = {uid for _, uid in first_seen}
    purchases = defaultdict(list)
    for tx in (TokenTransaction.objects
               .filter(user_id__in=users, reason="purchase", delta__gt=0, created_at__gte=since)
               .order_by("created_at").values("user_id", "created_at", "meta")):
        purchases[tx["user_id"]].append(tx)

    orders = {}
    order_ids = {str((tx["meta"] or {}).get("order_id") or "") for lst in purchases.values() for tx in lst}
    order_ids.discard("")
    for p in Payment.objects.filter(order_id__in=order_ids, success=True).values("order_id", "amount", "currency"):
        orders[p["order_id"]] = (Decimal(p["amount"]), p["currency"])

    def convert(group: str) -> dict:
        seen = [(uid, at) for (g, uid), at in first_seen.items() if g == group]
        bought, after_click = 0, 0
        revenue = defaultdict(Decimal)
        for uid, at in seen:
            hits = [tx for tx in purchases.get(uid, []) if at <= tx["created_at"] <= at + ATTRIBUTION]
            if not hits:
                continue
            bought += 1
            if (group, uid) in clicked:
                after_click += 1
            for tx in hits:
                amount = orders.get(str((tx["meta"] or {}).get("order_id") or ""))
                if amount:
                    revenue[amount[1]] += amount[0]
        return {
            "saw": len(seen),
            "clicked": sum(1 for uid, _ in seen if (group, uid) in clicked),
            "bought": bought,
            "bought_after_click": after_click,
            "revenue": {cur: str(val.quantize(Decimal("0.01"))) for cur, val in sorted(revenue.items())},
        }

    return {
        "days": days,
        "attribution_days": ATTRIBUTION.days,
        "events": counts,
        "first_purchase": convert("first"),
        "repeat_purchase": convert("warning"),
    }


class CreditNoticesReportView(StaffAPIView):
    def get(self, request):
        try:
            days = max(1, min(365, int(request.query_params.get("days") or 30)))
        except (TypeError, ValueError):
            days = 30
        return Response(report(days))
