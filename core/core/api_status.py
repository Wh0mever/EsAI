# -*- coding: utf-8 -*-
"""502/504 из нашего API, пришедшего через Cloudflare, уходят наружу как 503.

Cloudflare подменяет ЛЮБОЙ ответ 502 или 504 от сервера своей страницей, а на
запрос с Accept: application/json — своим JSON. Человек видел английское «The
origin web server returned an invalid or incomplete response to Cloudflare…»
вместо нашего русского текста, а фронт получал чужой error_code (число 502) и
не узнавал свои отказы (жалоба Fara 05.12.2026 на «Озвучить весь мультфильм»).

503 Cloudflare пропускает как есть. Исходный код едет в заголовке
X-Origin-Status: общий клиент сайта (next/src/tools/fetchData.ts) возвращает его
на место, и вся логика фронта, которая отличает 502 от 503, работает как раньше —
только уже с нашим текстом.

Меняем только то, что действительно идёт через Cloudflare (у запроса есть его
заголовок CF-Ray / CF-Connecting-IP; nginx передаёт заголовки клиента дальше).
Бот, задачи и тесты ходят в ядро напрямую — для них ответы прежние. Только /api/:
страницы сайта отдаёт Next.
"""

API_PREFIX = "/api/"
REWRITE = {502, 504}
EDGE_HEADERS = ("HTTP_CF_RAY", "HTTP_CF_CONNECTING_IP")


def via_cloudflare(request) -> bool:
    meta = getattr(request, "META", None) or {}
    return any(meta.get(name) for name in EDGE_HEADERS)


class ApiUpstreamStatusMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        code = getattr(response, "status_code", None)
        if (code in REWRITE and (getattr(request, "path", "") or "").startswith(API_PREFIX)
                and via_cloudflare(request)):
            response["X-Origin-Status"] = str(code)
            response.status_code = 503
        return response
