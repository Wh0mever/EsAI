"""Отписка от рассылок по ссылке из письма.

GET  /api/mails/unsubscribe/<token>/ — страница «Отписаться?» с кнопкой (сама ссылка
     ничего не меняет: почтовые сканеры открывают ссылки из писем сами).
POST тот же адрес — отписать. Так же приходит «отписка в один клик» от Gmail и
     Яндекса (заголовок List-Unsubscribe-Post, тело List-Unsubscribe=One-Click).
Письма с кодом входа и о покупках отписка не трогает.
"""
import html

from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .broadcast import email_from_token, unsubscribe

_PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>Отписка от рассылки — EsAI</title>
<style>
body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;background:#f4f4f2;color:#141414;
font:16px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif;box-sizing:border-box}}
main{{width:100%;max-width:420px;background:#fff;border:1px solid #e8e8e4;border-radius:20px;padding:28px 24px;text-align:center}}
h1{{font-size:19px;margin:0 0 8px}} p{{margin:0 0 18px;color:#5c5c5c;font-size:14px}}
button,a.btn{{display:inline-block;width:100%;min-height:46px;border:0;border-radius:999px;background:#F5C518;color:#141414;
font-family:inherit;font-size:15px;font-weight:600;cursor:pointer;text-decoration:none;line-height:46px}}
.alt{{display:inline-block;margin-top:14px;color:#5c5c5c;font-size:14px}}
</style></head><body><main>{content}</main></body></html>"""


def _mask(email: str) -> str:
    name, _, domain = email.partition("@")
    shown = name[:2] + "•" * max(1, len(name) - 2)
    return f"{shown}@{domain}"


def _page(content: str, status: int = 200) -> HttpResponse:
    resp = HttpResponse(_PAGE.format(content=content), status=status, content_type="text/html; charset=utf-8")
    resp["X-Robots-Tag"] = "noindex"
    resp["Cache-Control"] = "no-store"
    return resp


@csrf_exempt
@require_http_methods(["GET", "POST"])
def unsubscribe_view(request, token: str):
    email = email_from_token(token)
    if not email:
        return _page(
            "<h1>Ссылка устарела или повреждена</h1>"
            "<p>Напишите нам на support@esai.kg — отпишем вручную.</p>"
            '<a class="alt" href="/">На сайт EsAI</a>',
            status=400,
        )
    if request.method == "POST":
        one_click = (request.POST.get("List-Unsubscribe") or "") == "One-Click"
        unsubscribe(email, "one-click" if one_click else "link")
        if one_click:
            return HttpResponse(status=200)
        return _page(
            "<h1>Вы отписались</h1>"
            f"<p>Письма с новостями на {html.escape(_mask(email))} больше не придут. "
            "Письма с кодом входа и о покупках приходят как раньше.</p>"
            '<a class="btn" href="/">На сайт EsAI</a>'
        )
    return _page(
        "<h1>Отписаться от рассылки EsAI?</h1>"
        f"<p>Больше не присылать новости на {html.escape(_mask(email))}. "
        "Письма с кодом входа и о покупках продолжат приходить.</p>"
        '<form method="post"><button type="submit">Отписаться</button></form>'
        '<a class="alt" href="/">Нет, остаться</a>'
    )
