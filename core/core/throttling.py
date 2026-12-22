"""Лимит запросов без входа: чтение отдельно от действий.

Общие 30 запросов в минуту на адрес считались вместе: страница тарифов делает семь чтений,
и четыре открытые страницы за минуту закрывали витрину. А за одним адресом у мобильных
операторов сидят сотни людей. Вход, коды и промокоды держит прежний лимит.
"""
from rest_framework.permissions import SAFE_METHODS
from rest_framework.throttling import AnonRateThrottle


class AnonThrottle(AnonRateThrottle):
    """GET — ставка anon_read, всё остальное — anon (как раньше)."""

    read_scope = "anon_read"

    def allow_request(self, request, view):
        if request.method in SAFE_METHODS and self.scope == "anon":
            self.scope = self.read_scope
            self.rate = self.get_rate()
            self.num_requests, self.duration = self.parse_rate(self.rate)
        return super().allow_request(request, view)


class SharedPageThrottle(AnonRateThrottle):
    """Страницы, которые собирает сервер Next: все его запросы идут с ОДНОГО адреса.

    22.12.2026: ролик по ссылке /v/<код> под общим лимитом закрывался для всех, как только
    его открывали чаще 30 раз в минуту, — вместо видео люди видели 404.
    """

    scope = "shared_page"
