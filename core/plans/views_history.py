"""GET /api/plans/history/ — «История действий» человека в профиле (Fara, 10.12.2026).

Лента — plans.history.build: каждое движение кредитов и каждая генерация,
которая ничего не стоила (не получилась, в работе, бесплатная), с причиной.
Параметры: filter=all|spend|income|failed, cursor (из прошлого ответа «next»),
limit (до 100), lang=ru|en|kg (названия сцен и пакетов).
"""
from __future__ import annotations

from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication

from core.langutils import request_lang

from . import history


def history_page(request, user, *, admin: bool = False) -> Response:
    params = request.query_params
    page = history.build(user, cursor=params.get("cursor"), flt=params.get("filter") or history.FILTER_ALL,
                         limit=params.get("limit") or history.PAGE_DEFAULT, lang=request_lang(request),
                         admin=admin)
    response = Response(page)
    # Личные данные: ни браузер, ни прокси не должны отдавать их из кэша другому.
    response["Cache-Control"] = "private, no-store"
    return response


class HistoryView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return history_page(request, request.user)
