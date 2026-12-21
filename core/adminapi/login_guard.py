# -*- coding: utf-8 -*-
"""Замок от подбора пароля администратора: вход /admin-new и /admin/.

Раньше держал только общий предел 10 попыток в минуту с одного адреса: с десятка адресов
пароль администратора можно было перебирать без остановки, а вход Django (/admin/) не
держало ничего.

Два счёта. Почта + адрес: пять промахов — пауза 15 минут. Почта целиком: 40 промахов за час
с любых адресов — пауза на час, но не для адресов, с которых в эту почту уже входили:
иначе любой прохожий закрывал бы хозяину его собственный вход.
"""
from __future__ import annotations

import hashlib
import logging
import unicodedata
from datetime import timedelta

from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.utils import timezone

logger = logging.getLogger("adminapi.login")

PAIR_FAILS, PAIR_LOCK = 5, 15 * 60
EMAIL_FAILS, EMAIL_LOCK = 40, 60 * 60
KNOWN_TTL = 60 * 24 * 3600


def client_ip(request) -> str:
    try:
        from users.antifraud import get_client_ip

        return get_client_ip(request) or ""
    except Exception:  # noqa: BLE001
        return request.META.get("REMOTE_ADDR") or ""


def _place(ip: str) -> str:
    """Адрес для счёта. IPv6 — по /64: внутри неё человек меняет адреса сколько угодно."""
    if ":" not in str(ip or ""):
        return str(ip or "")
    from users.antifraud import ip_subnet

    return ip_subnet(ip) or str(ip)


def _key(kind: str, *parts: str) -> str:
    # NFKC — как у формы входа Django: иначе «ｂoss@…» широкими буквами получала бы свой счёт,
    # а открывала тот же аккаунт.
    raw = "|".join(unicodedata.normalize("NFKC", str(p or "")).strip().lower() for p in parts)
    return f"admlogin:{kind}:{hashlib.sha256(raw.encode()).hexdigest()[:32]}"


def _bump(key: str, ttl: int) -> int:
    cache.add(key, 0, timeout=ttl)
    try:
        return int(cache.incr(key))
    except ValueError:  # истёк между add и incr
        cache.set(key, 1, timeout=ttl)
        return 1


def _known(email: str, ip: str) -> bool:
    """С этого адреса в эту почту уже входили — здесь или кодом на сайте (журнал входов)."""
    if cache.get(_key("known", email, _place(ip))):
        return True
    if not ip:
        return False
    try:
        from audit.models import EventLog

        return EventLog.objects.filter(
            type="login", user__email__iexact=str(email).strip(), meta__ip=ip,
            created_at__gte=timezone.now() - timedelta(seconds=KNOWN_TTL)).exists()
    except Exception:  # noqa: BLE001
        logger.exception("admin login: журнал входов не прочитался")
        return False


def locked_for(email: str, ip: str) -> int:
    """Сколько секунд вход закрыт (0 — открыт)."""
    if int(cache.get(_key("pair", email, _place(ip))) or 0) >= PAIR_FAILS:
        return PAIR_LOCK
    if int(cache.get(_key("email", email)) or 0) >= EMAIL_FAILS and not _known(email, ip):
        return EMAIL_LOCK
    return 0


def failed(email: str, ip: str) -> None:
    pair = _bump(_key("pair", email, _place(ip)), PAIR_LOCK)
    total = _bump(_key("email", email), EMAIL_LOCK)
    if pair == PAIR_FAILS or total == EMAIL_FAILS:
        logger.warning("admin login: вход закрыт после %s промахов (с адреса %s — %s)", total, ip, pair)
        try:
            from audit.services import log_event

            log_event("login", message="admin_login_locked", meta={"email": email[:150], "ip": ip, "fails": total},
                      level="warning")
        except Exception:  # noqa: BLE001
            logger.exception("admin login: событие не записалось")


def succeeded(email: str, ip: str) -> None:
    cache.delete(_key("pair", email, _place(ip)))
    cache.set(_key("known", email, _place(ip)), 1, timeout=KNOWN_TTL)


def message(wait: int) -> str:
    return f"Слишком много неверных попыток. Попробуйте через {max(1, wait // 60)} мин."


class GuardedAdminLoginForm(AdminAuthenticationForm):
    """Форма /admin/ с тем же замком."""

    def clean(self):
        email = str(self.cleaned_data.get("username") or "")
        ip = client_ip(self.request) if self.request is not None else ""
        wait = locked_for(email, ip)
        if wait:
            raise ValidationError(message(wait), code="locked")
        try:
            cleaned = super().clean()
        except ValidationError:
            failed(email, ip)
            raise
        # Без пароля Django ошибку здесь не бросает: форма не прошла, но это и не вход.
        if self.get_user() is not None:
            succeeded(email, ip)
        return cleaned
