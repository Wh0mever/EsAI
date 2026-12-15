"""Денежный эквивалент кредитов (ТЗ Fara 03.12.2026) — только показ.

GET  /api/plans/credit-value/      — цена кредита: диапазон тарифов и цена тарифа человека.
POST /api/plans/display-currency/  — {currency: KGS|RUB|USD}: валюта показа человека.

Сервер помнит валюту, чтобы эквивалент списания в истории записывался в той
валюте, которую человек видел в момент операции (списания идут и из задач Celery,
где нет ни cookie, ни localStorage).
"""
from __future__ import annotations

from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication

from . import money


class _OptionalJWT(JWTAuthentication):
    """Просроченный или битый токен — не 401, а гость: витрине цена нужна и без входа."""

    def authenticate(self, request):
        try:
            return super().authenticate(request)
        except Exception:  # noqa: BLE001
            return None


class CreditValueView(APIView):
    authentication_classes = [_OptionalJWT]
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        user = request.user if request.user.is_authenticated else None
        response = Response(money.as_json(user))
        # Ответ личный (тариф человека): из кэша другому отдавать нельзя.
        response["Cache-Control"] = "private, no-store"
        return response


class DisplayCurrencyView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        code = money.normalize_currency((request.data or {}).get("currency"))
        if not code:
            return Response({"detail": "unsupported currency", "error_code": "bad_currency"},
                            status=status.HTTP_400_BAD_REQUEST)
        user = request.user
        if user.display_currency != code:
            user.display_currency = code
            user.save(update_fields=["display_currency"])
        return Response({"currency": code})
