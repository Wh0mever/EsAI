"""GET /api/manage/users/<id>/history/ — «История действий» человека для сотрудника.

Та же лента, что видит сам человек в профиле (plans.history), плюс служебное:
сырая ошибка провайдера, модель, ID у провайдера, стоимость, meta транзакции.
Ежедневные бонусы здесь не склеиваются: сотруднику нужна каждая строка.
Зачем (Fara, 10.12.2026): спор «с меня списали за видео, которое не получилось»
решается одним взглядом — строки списания нет, есть строка «не получилось».
"""
from __future__ import annotations

from django.contrib.auth import get_user_model
from django.shortcuts import get_object_or_404

from plans.views_history import history_page

from .views import StaffAPIView


class UserHistoryView(StaffAPIView):
    def get(self, request, pk):
        user = get_object_or_404(get_user_model(), pk=pk)
        response = history_page(request, user, admin=True)
        response.data["user"] = {"id": user.pk, "email": user.email, "username": user.username,
                                 "token_balance": int(getattr(user, "token_balance", 0) or 0)}
        return response
