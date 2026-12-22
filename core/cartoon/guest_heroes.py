"""Герой гостя: своё фото без регистрации и тот же герой в аккаунте после входа.

Задача Fara 22.12.2026: гость загружает персонажа и ведёт его в сцены, а войдя, находит
в своей библиотеке — без повторной загрузки.

Чей герой. Аккаунта ещё нет, поэтому хозяин — браузер: ключ устройства, который сайт держит
в localStorage и cookie (next/src/tools/deviceKey.ts). В базе лежит отпечаток ключа, а не
сам ключ: ключ пишется ещё и в воронку, и по строке героя в чужой браузер не попасть.

При входе герой переходит человеку ТЕМ ЖЕ номером (claim): лента гостя и память возврата
(studioDraft.ts, studioReturn.ts) продолжают на него указывать.

Сколько стоит. Моделям фото гостя не показываем: описание героя (платный запрос) пишется
перед первой примеркой, а примерка — после входа. Тратим только диск и процессор, их берегут
лимиты (refusal) и срок хранения (purge_old). Упёрся в лимит — прежнее окно входа, а не ошибка.
"""
from __future__ import annotations

import hashlib
import logging
import shutil
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import CartoonCharacter

logger = logging.getLogger(__name__)

HEADER = "X-Device-Key"
COOKIE = "esai_device_key"
# Короче — не ключ, а мусор: тот же порог, что у бесплатной примерки (views._guest_try_on).
MIN_KEY = 16
DAY = 24 * 60 * 60
# Последние гигабайты диска — не для гостей: 16.12.2026 полный диск остановил генерации на сутки.
# Это же место adminapi/health.py считает аварийным.
MIN_FREE_BYTES = 6 * 1024 ** 3


# ------------------------------------------------------------ чей герой

def _fingerprint(raw) -> str:
    key = str(raw or "").strip()[:128]
    if len(key) < MIN_KEY:
        return ""
    return hashlib.sha256(f"guest-hero:{key}".encode("utf-8", "ignore")).hexdigest()


def keys_of(request) -> list[str]:
    """Отпечатки ключей этого браузера: из заголовка, затем из cookie.

    Обычно ключ один. Cookie нужна соцвходу: браузер возвращается от Google или Telegram
    обычным переходом, заголовок к нему не прикрепить.
    """
    found: list[str] = []
    for raw in (request.META.get("HTTP_X_DEVICE_KEY"), request.COOKIES.get(COOKIE)):
        mark = _fingerprint(raw)
        if mark and mark not in found:
            found.append(mark)
    return found


def library() -> Q:
    """Общая библиотека. Без хозяина живут и герои гостей, поэтому одного user=NULL мало."""
    return Q(is_public=True, user__isnull=True)


def own(request) -> Q:
    """«Мои герои»: у вошедшего — по аккаунту, у гостя — по браузеру."""
    if request.user.is_authenticated:
        return Q(user=request.user)
    keys = keys_of(request)
    # Пустой ключ в фильтр не пускаем: guest_key="" стоит у всех остальных героев.
    return Q(user__isnull=True, guest_key__in=keys) if keys else Q(pk__in=[])


# ------------------------------------------------------------ можно ли загрузить

def daily_cap() -> int:
    """Сколько героев гости могут добавить за сутки на весь сайт. 0 — только после входа."""
    from adminapi.runtime import get_runtime

    default = int(settings.STUDIO_GUEST_HERO_DAILY_CAP)
    try:
        return int(get_runtime("studio_guest_hero_daily_cap", default))
    except (TypeError, ValueError):
        return default


def _room_on_disk() -> bool:
    try:
        return shutil.disk_usage(default_storage.location).free >= MIN_FREE_BYTES
    except (OSError, AttributeError):
        logger.warning("герой гостя: место на диске не измеряется", exc_info=True)
        return True


def _place(request) -> str:
    """Откуда грузят. У IPv6 — вся сеть абонента (/64): по одному адресу лимит обходился бы перебором."""
    from users.antifraud import get_client_ip, ip_subnet

    ip = get_client_ip(request) or ""
    return ip_subnet(ip) if ":" in ip else ip


def take_turn(request) -> str | None:
    """Одна загрузка гостя с адреса за раз: ключ места, None — предыдущая ещё идёт.

    Поток gunicorn (их 24 на весь сайт) занят всё время разбора фото, а «5 героев на браузер»
    считается по базе: пачка одновременных запросов прошла бы лимит целиком. Место
    освобождает release_turn; если процесс упал, оно истечёт само.
    """
    from merge.views import take_upload_slot

    return take_upload_slot(_place(request), prefix="studio:guest-hero-now")


def release_turn(turn: str) -> None:
    from merge.views import release_upload_slot

    release_upload_slot(turn)


def _count_attempt(request) -> bool:
    """Ещё одна попытка с этого адреса. False — за сутки их уже слишком много.

    Считаем попытки, а не удачные загрузки: битый файл тоже занимает процессор. За одним
    адресом у мобильного оператора сидит много людей, поэтому потолок с запасом (замер
    22.12.2026: не больше 8 телефонов и 5 загрузок в сутки с адреса).
    """
    where = _place(request)
    if not where:
        return True
    key = f"studio:guest-hero:{where}"
    cache.add(key, 0, timeout=DAY)
    try:
        tries = int(cache.incr(key))
    except ValueError:
        # Ключ истёк между add и incr — это первая попытка новых суток.
        cache.set(key, 1, timeout=DAY)
        return True
    if tries == 1:
        cache.touch(key, DAY)
    return tries <= int(settings.STUDIO_GUEST_HERO_PER_IP_DAY)


def refusal(request) -> str:
    """Почему гостю нужен вход, чтобы загрузить героя. Пустая строка — можно без входа.

    Зовётся ДО чтения файла: проверка обязана стоить дешевле разбора картинки.
    """
    cap = daily_cap()
    if cap <= 0:
        return "off"
    keys = keys_of(request)
    if not keys:
        # Не узнаем браузер — не сможем и отдать героя после входа.
        return "no_device"
    waiting = CartoonCharacter.objects.filter(user__isnull=True).exclude(guest_key="")
    if waiting.filter(guest_key__in=keys).count() >= int(settings.STUDIO_GUEST_HERO_PER_DEVICE):
        return "device_limit"
    if waiting.filter(created_at__gte=timezone.now() - timedelta(seconds=DAY)).count() >= cap:
        return "daily_cap"
    if not _room_on_disk():
        logger.error("герой гостя: на диске меньше %s ГБ — загрузка только после входа",
                     MIN_FREE_BYTES // 1024 ** 3)
        return "disk"
    if not _count_attempt(request):
        return "ip_limit"
    return ""


# ------------------------------------------------------------ вход: герой переходит в аккаунт

def claim(user, request) -> int:
    """Отдать вошедшему героев, которых он загрузил в этом браузере до входа. Сколько перешло.

    Зовётся при каждом входе и ещё раз, когда вошедший открывает студию. Повтор безвреден:
    условие user=NULL пропускает каждого героя один раз. Осечка вход не ломает — следующий
    запрос студии попробует снова.
    """
    try:
        keys = keys_of(request)
        if not keys or not getattr(user, "pk", None):
            return 0
        # Своя точка сохранения: ошибка базы здесь не должна испортить чужую транзакцию.
        with transaction.atomic():
            rows = CartoonCharacter.objects.filter(user__isnull=True, guest_key__in=keys)
            # Сначала читаем: почти у всех запросов таких героев нет, писать в базу незачем.
            if not rows.exists():
                return 0
            moved = rows.update(user=user, guest_key="")
        if moved:
            logger.info("герои гостя перешли в аккаунт: user=%s, героев %s", user.pk, moved)
        return moved
    except Exception:
        logger.exception("герои гостя не перешли в аккаунт: user=%s", getattr(user, "pk", None))
        return 0


# ------------------------------------------------------------ удаление

def drop(char: CartoonCharacter) -> None:
    """Удалить героя гостя вместе с фото: вернуться к нему уже некому."""
    names = [f.name for f in (char.image, char.image_thumb) if f]
    char.delete()
    # После коммита: откатившееся удаление не должно оставить героя без картинки.
    transaction.on_commit(lambda: _delete_files(names))


def _delete_files(names: list[str]) -> None:
    for name in names:
        try:
            default_storage.delete(name)
        except Exception:
            logger.warning("герой гостя: файл %s не удалился", name, exc_info=True)


def purge_old(limit: int = 1000) -> int:
    """Удалить героев, за которыми гости не вернулись. Сколько удалено.

    Каждого перечитываем под замком: пока шёл список, человек мог войти, и герой уже его.
    """
    days = int(settings.STUDIO_GUEST_HERO_KEEP_DAYS)
    if days <= 0:
        return 0
    edge = timezone.now() - timedelta(days=days)
    abandoned = CartoonCharacter.objects.filter(
        user__isnull=True, is_public=False, created_at__lt=edge).exclude(guest_key="")
    done = 0
    for pk in list(abandoned.order_by("pk").values_list("pk", flat=True)[:limit]):
        try:
            with transaction.atomic():
                char = abandoned.select_for_update().filter(pk=pk).first()
                if char is None:
                    continue
                drop(char)
            done += 1
        except Exception:
            logger.exception("герой гостя %s не удалился", pk)
    if done:
        logger.info("герои гостей старше %s дней удалены: %s", days, done)
    return done
