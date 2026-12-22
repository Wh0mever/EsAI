# -*- coding: utf-8 -*-
"""Код входа с почты: какой код слать, сколько он живёт и что написано в письме.

Страница входа, повторная отправка и бот пользуются одними правилами (22.12.2026):

- повторное письмо несёт ТОТ ЖЕ код, пока он годится. Раньше каждое письмо
  приносило новый, а старый умирал: человек открывал первое письмо из двух и
  получал «код неверен»;
- пауза между письмами занимается ДО отправки: двойное нажатие уходило двумя
  письмами, а хостинг принимает их считанные штуки в час на весь сайт;
- по той же причине пауза растёт с каждым письмом на один адрес: иначе кнопкой
  «Отправить ещё раз» один человек забирал бы все письма часа;
- код стоит в теме письма — виден прямо в уведомлении, письмо можно не открывать.

Счётчики неверных кодов живут в users/views.py и здесь не меняются.
"""
from __future__ import annotations

import secrets
import time

from django.core.cache import cache

# Столько живёт код после письма — ровно это письмо и обещает.
CODE_TTL = 600
# Пауза до следующего письма на тот же адрес: после первого, второго, третьего и дальше.
PAUSES = (60, 180, 600)
RESEND_AFTER = PAUSES[0]
# За это время считаем письма на адрес. Человек вошёл — счёт сначала.
LETTERS_WINDOW = 3600
# Код старше этого повторно не шлём, делаем новый: вместе с CODE_TTL один и тот
# же код не живёт дольше 19 минут, сколько его ни пересылай. Запас до CODE_TTL —
# на случай, если почта думает полминуты: код не должен истечь по дороге.
REUSE_MAX_AGE = CODE_TTL - 60
# После стольких промахов по коду — новый: у старого осталось бы одна-две попытки.
REUSE_MAX_MISSES = 3

LANGS = ("ru", "en", "kg")

_TEXTS = {
    "ru": {
        "subject": "{code} — код входа в EsAI",
        "title": "Ваш код для входа в EsAI",
        "life": "Код действует 10 минут. Введите его там, где запросили вход.",
        "secret": "Никому не сообщайте этот код — сотрудники EsAI его не спрашивают.",
        "ignore": "Если вы не запрашивали код, ничего делать не нужно: без него в аккаунт никто не войдёт.",
    },
    "en": {
        "subject": "{code} is your EsAI sign-in code",
        "title": "Your EsAI sign-in code",
        "life": "The code is valid for 10 minutes. Enter it where you asked to sign in.",
        "secret": "Don’t share this code with anyone — EsAI staff never ask for it.",
        "ignore": "If you didn’t request a code, you don’t need to do anything: nobody can sign in without it.",
    },
    "kg": {
        "subject": "{code} — EsAI'ге кирүү коду",
        "title": "EsAI'ге кирүү кодуңуз",
        "life": "Код 10 мүнөт иштейт. Аны кирүүнү сураган жерге жазыңыз.",
        "secret": "Бул кодду эч кимге айтпаңыз — EsAI кызматкерлери аны сурабайт.",
        "ignore": "Эгер код сурабаган болсоңуз, эч нерсе кылуунун кереги жок: кодсуз аккаунтка эч ким кире албайт.",
    },
}


def _code_key(email: str) -> str:
    return f"email_code:{email}"


def _born_key(email: str) -> str:
    return f"email_code_born:{email}"


def _hold_key(email: str) -> str:
    return f"otp_cooldown:{email}"


def _misses_key(email: str) -> str:
    return f"otp_attempts:{email}"


def _mailed_key(email: str) -> str:
    return f"email_code_mailed:{email}"


def _letters_key(email: str) -> str:
    return f"email_code_letters:{email}"


def _int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def mail_lang(raw) -> str:
    """Язык письма. Страница шлёт язык сайта; бот и старые вкладки — ничего (русский)."""
    code = str(raw or "").strip().lower()[:2]
    if code == "ky":
        code = "kg"
    return code if code in LANGS else "ru"


def live_code(email: str) -> str:
    """Код, который сейчас откроет вход, или пустая строка."""
    code = cache.get(_code_key(email))
    if isinstance(code, (bytes, bytearray)):
        code = code.decode()
    return str(code or "")


def code_left(email: str) -> int:
    """Сколько секунд ещё годится код из последнего письма; 0 — кода нет."""
    if not live_code(email):
        return 0
    return max(0, min(CODE_TTL, _int(cache.get(_mailed_key(email))) + CODE_TTL - int(time.time())))


# --------------------------------------------------------- пауза между письмами

def hold(email: str) -> bool:
    """Занять минуту под письмо. False — письмо только что ушло или уже уходит."""
    return bool(cache.add(_hold_key(email), int(time.time()) + RESEND_AFTER, timeout=RESEND_AFTER))


def release(email: str) -> None:
    """Письмо не ушло — просить код снова можно сразу."""
    cache.delete(_hold_key(email))


def hold_left(email: str) -> int:
    """Через сколько секунд можно просить письмо снова; 0 — уже можно."""
    until = cache.get(_hold_key(email))
    if until is None:
        return 0
    return max(1, min(PAUSES[-1], _int(until) - int(time.time())))


def burnt(email: str) -> int:
    """Попытки по коду кончились, он больше не годится. Новый — через минуту после
    письма, даже если пауза уже длиннее. Возвращает, сколько секунд осталось ждать."""
    now = int(time.time())
    left = min(hold_left(email), max(0, _int(cache.get(_mailed_key(email))) + RESEND_AFTER - now))
    if left:
        cache.set(_hold_key(email), now + left, timeout=left)
    else:
        release(email)
    return left


def used(email: str) -> None:
    """По коду вошли. Следующий вход (второе устройство) просит письмо без ожидания:
    иначе страница звала бы вписать код, который уже использован."""
    cache.delete_many([_code_key(email), _born_key(email), _mailed_key(email),
                       _letters_key(email), _hold_key(email)])


# ------------------------------------------------------------- какой код слать

def pick(email: str) -> tuple[str, bool]:
    """(код для письма, тот же ли это код, что в прошлом письме).

    Тот же — только пока он жив, не стар и по нему почти не промахивались.
    Срок ему продлеваем сразу, до отправки: так он не истечёт, пока почта
    думает, и не оживёт, если за это время по нему вошли.
    """
    code = live_code(email)
    age = int(time.time()) - _int(cache.get(_born_key(email)))
    if (code and age <= REUSE_MAX_AGE and _int(cache.get(_misses_key(email))) < REUSE_MAX_MISSES
            and cache.touch(_code_key(email), CODE_TTL)):
        # Счётчик промахов живёт не меньше кода: иначе пересылка добавляла бы попыток.
        cache.touch(_misses_key(email), CODE_TTL)
        return code, True
    return str(100000 + secrets.randbelow(900000)), False


def sent(email: str, code: str, same: bool) -> int:
    """Письмо ушло: новый код вступает в силу. Возвращает паузу до следующего письма."""
    now = int(time.time())
    if not same:
        cache.set(_code_key(email), code, timeout=CODE_TTL)
        cache.set(_born_key(email), now, timeout=CODE_TTL * 2)
        cache.delete(_misses_key(email))
    cache.set(_mailed_key(email), now, timeout=CODE_TTL)
    cache.add(_letters_key(email), 0, timeout=LETTERS_WINDOW)
    try:
        letters = cache.incr(_letters_key(email))
    except ValueError:  # час истёк между двумя строками
        letters = 1
    pause = PAUSES[min(letters, len(PAUSES)) - 1]
    cache.set(_hold_key(email), now + pause, timeout=pause)
    return pause


# ---------------------------------------------------------------------- письмо

def letter(code: str, lang: str = "ru") -> dict:
    """Аргументы письма для mails.sender.send_template_email."""
    from mails.broadcast import _site_base

    texts = _TEXTS[mail_lang(lang)]
    base = _site_base()
    return {
        "subject": texts["subject"].format(code=code),
        "template_name": "signin_code.html",
        "context": {
            "code": code,
            "lang": "ky" if mail_lang(lang) == "kg" else mail_lang(lang),
            "base": base,
            "company_logo_url": f"{base}/icon-192.png",
            **{k: v for k, v in texts.items() if k != "subject"},
        },
        "raw_text": "\n".join([f"{texts['title']}: {code}", "", texts["life"], texts["secret"], "",
                               texts["ignore"], "", f"EsAI · {base}"]),
    }
