"""Чтение/запись runtime-настроек (adminapi.AppSetting) поверх env/settings.

Паттерн подключения в чужом коде — ЛЕНИВО и безопасно:

    value = <прежний источник>
    try:
        from adminapi.runtime import get_runtime
        value = get_runtime("KEY", value)
    except Exception:
        pass

get_runtime НИКОГДА не бросает исключений: пока миграция adminapi.0001 не
накатана (или БД недоступна), тихо возвращается default — прод не падает.
"""
from contextlib import contextmanager
from contextvars import ContextVar

from django.core.cache import cache

CACHE_TTL = 30  # секунд
CACHE_PREFIX = "appset:"

# Ключи, управляемые из админки (/api/manage/settings/).
KEYS = (
    # Заставка EsAI в конце готового мультфильма: on — ставить (по умолчанию выключена, 25.10.2026).
    "cartoon_outro",
    "OPENROUTER_API_KEY",
    # Ниже какого остатка ($) система сама переключается на запасной аккаунт.
    "openrouter_auto_switch_below",
    "WELCOME_BONUS_TOKENS",
    "REFERRAL_BONUS_TOKENS",
    "DAILY_RETENTION_TARGET",
    # Порог ежедневного бонуса: кому доводим баланс до TARGET. Обязан быть
    # управляемым из админки вместе с TARGET — иначе рассинхрон убивает всю
    # механику (реальный инцидент: в .env стоял THRESHOLD=1, админ поднял
    # TARGET до 10, и бонус получал только тот, кто выжег баланс ровно в ноль).
    "DAILY_RETENTION_THRESHOLD",
    "WEB_SEARCH_SURCHARGE_CREDITS",
    "FREE_DAILY_REQUESTS",
    "PAID_DAILY_REQUESTS",
    "IMAGE_GEN_AUTO_ROUTE",
    # Калькулятор ценности кредитов (plans/credit_value.py): эталонные модели
    # по категориям (строка — openrouter_id) + размер "страницы" в токенах +
    # "типичный" размер текстового сообщения в токенах.
    "credit_calc_text_model",
    "credit_calc_image_model",
    "credit_calc_video_model",
    "credit_calc_document_model",
    "credit_calc_document_tokens_per_page",
    "credit_calc_text_tokens_per_reply",
    # Калькулятор "На что хватит?" (Этап 3, п.14): пороги "разумно полезного
    # объёма" за категорию — ниже порога пакет не считается "рекомендованным"
    # под сценарий использования (plans/credit_value.py _mark_recommended).
    "credit_calc_text_min_count",
    "credit_calc_image_min_count",
    "credit_calc_video_min_count",
    "credit_calc_document_min_count",
    # Витринный курс пересчёта цен KGS -> RUB (задача клиента: ЮKassa/показ цен
    # в рублях). НЕ платёжный курс — см. комментарий у settings.CURRENCY_KGS_TO_RUB_RATE.
    "currency_kgs_to_rub_rate",
    # Криптооплата. Режим off/staff/on, ключи процессора (наружу только маска),
    # курс сом->доллар (в отличие от рублёвого — ПЛАТЁЖНЫЙ: по нему выставляется
    # счёт) и список монет на витрине.
    "crypto_payments_mode",
    "NOWPAYMENTS_API_KEY",
    "NOWPAYMENTS_IPN_SECRET",
    "currency_kgs_to_usd_rate",
    "crypto_allowed_currencies",
    "crypto_fee_paid_by_user",
    "crypto_settlement_currency",
    # Оплата в сомах: выбор способа до ухода на FreedomPay (payments/kgs_methods.py).
    # Режим off/staff/on, список включённых способов через запятую и код единого
    # QR — его FreedomPay выдаёт магазину отдельно, пока не выдал — пусто.
    "kgs_methods_mode",
    "kgs_methods_enabled",
    "kgs_elqr_ps_code",
    # Единый QR через GoPay (payments/gopay/config.py). Режим off/staff/on, среда
    # test/live, срок жизни счёта в минутах, передавать ли GoPay почту покупателя,
    # и по три ключа на среду: публичный API-ключ, секрет подписи запросов и
    # секрет вебхуков. Наружу — только хвост публичного ключа и «задан / не
    # задан»; менять их может только главный администратор.
    "gopay_mode",
    "gopay_env",
    "gopay_lifetime_minutes",
    "gopay_send_buyer_email",
    "GOPAY_TEST_API_KEY",
    "GOPAY_TEST_API_SECRET",
    "GOPAY_TEST_WEBHOOK_SECRET",
    "GOPAY_LIVE_API_KEY",
    "GOPAY_LIVE_API_SECRET",
    "GOPAY_LIVE_WEBHOOK_SECRET",
    # Видеостудия: режим off/staff/on поверх VSTUDIO_MODE из окружения
    # (выключить или открыть студию без выкладки; читает vstudio.views.studio_mode).
    "vstudio_mode",
    # Видеостудия: сколько роликов в карусели первого экрана (целое 5…48, нет
    # значения — 12). Пишет только панель витрины (PATCH vstudio/showcase/, там
    # же проверка границ); в общем PATCH settings/ ключа нет намеренно. Читает
    # vstudio.showcase.reel_size — он зажимает в границы и то, что в базе.
    "vstudio_reel_size",
    # Студия: сколько бесплатных примерок героя гости получают за сутки.
    "studio_guest_tryon_daily_cap",
    # Студия: сколько своих героев гости могут загрузить без входа за сутки на весь сайт
    # (нет значения — STUDIO_GUEST_HERO_DAILY_CAP из окружения, 500; 0 — только после входа).
    "studio_guest_hero_daily_cap",
    # Студия: цена сцены мультфильма (5 с) в кредитах; 0 — по тарифу модели.
    # Только режим цен legacy: в режиме markup не читается.
    "studio_scene_credits",
    # Мультстудия: модель (openrouter_id), качество и длительность новых
    # мультфильмов. Действуют, только если модель включена и это умеет; иначе
    # новые мультфильмы снимаются по пресету. Проверка и запись — эндпоинт
    # cartoon manage/defaults/ (cartoon.pricing.validate_defaults).
    "cartoon_default_model",
    "cartoon_default_resolution",
    "cartoon_default_duration",
    # Склейка видео (/merge): цена одной склейки в кредитах (0 — бесплатно, нет
    # значения — 20). Списывается только за готовый ролик. Пишет эндпоинт
    # merge manage/settings/, читает merge.config.price_credits.
    "merge_price_credits",
    # Склейка: сколько музык по описанию делается разом на весь сайт (целое 1…8, нет
    # значения — MERGE_MUSIC_CONCURRENCY из окружения, 2). Панели нет — пишется из shell
    # (docs/UPDATE.md); читает merge.config.music_concurrency, он же зажимает в границы.
    "merge_music_concurrency",
    # Склейка: бесплатных склеек (при цене 0) у человека за сутки по Бишкеку (целое
    # 0…1000, 0 — без предела, нет значения — 10). При цене больше нуля не действует.
    # Панели нет — пишется из shell; читает merge.config.free_daily_limit.
    "merge_free_daily_limit",
    # Цены по себестоимости (ai/pricing.py): режим legacy/markup, общая наценка и
    # нижний порог в процентах к себестоимости OpenRouter (0…1000), закреплённый
    # курс сом/$ (пусто — живой). Проверка — ai.pricing.validate_setting, после
    # сохранения — ai.pricing.invalidate_price_caches(), иначе цены ждут кэша.
    "pricing_mode",
    "price_markup_pct",
    "price_floor_pct",
    "price_kgs_per_usd",
    # Звук студии: ключ ElevenLabs и цены.
    "ELEVENLABS_API_KEY",
    "studio_voice_credits_per_1k",
    "studio_voice_min_credits",
    "studio_music_credits_per_min",
    "studio_sfx_credits",
    # Автоозвучка реплики голосом героя: on (нет значения — так же), staff или off.
    # Читает cartoon.audio.line_mode.
    "studio_line_voice_mode",
    # Программа EsAI Creators (creators/flags.py): режим off/staff/on, срок холда
    # комиссии в днях и рубильник приёма заявок на вывод — без выкладки.
    "creators_mode",
    "creators_hold_days",
    "creators_payouts_enabled",
    # Академия: «Предложить курс» — ссылка, e-mail или текст (links.parse_suggest).
    # Пусто — на сайте ничего. Пишет только панель Академии (PATCH academy/settings/,
    # там же разбор: @имя → https://t.me/имя, mailto:…?subject → адрес); в общем
    # PATCH settings/ ключа нет намеренно. Читает academy.public.suggest, он проверяет ещё раз.
    "academy_suggest_url",
    # Creative Studio: режим off/staff/on поверх CREATIVE_MODE из окружения и общая
    # наценка инструментов в % к себестоимости (0…1000, нет значения — 40). Пишет
    # панель /api/manage/creative/settings/ (наценку — только главный администратор);
    # читают creative.access.creative_mode и creative.pricing.global_markup_pct.
    "creative_mode",
    "creative_markup_pct",
    # Подписки: режим off/staff/on поверх SUBSCRIPTIONS_MODE и допущение «оплата и
    # налоги, % от цены» для расчёта экономики тарифов. Пишет панель
    # /api/manage/subscriptions/settings/ (только главный администратор); читают
    # subscriptions.access.mode и subscriptions.economics.fee_pct.
    "subscriptions_mode",
    "subscriptions_fee_pct",
    # Почта: сколько писем в час принимает хостинг от всего сайта (целое 1…100000, нет
    # значения — MAIL_HOURLY_LIMIT, 5). Пишет PATCH mailing/limits/ (только главный
    # администратор), читает mails.budget.hourly_limit.
    "mail_hourly_limit",
)

# Сентинел «в кэше пусто» — None невалиден: мы кэшируем и None («ключа нет в БД»).
_MISSING = object()


_reading: ContextVar[dict | None] = ContextVar("runtime_reading", default=None)


@contextmanager
def one_reading():
    """Внутри блока каждая настройка читается один раз. Для витрин с сотнями цен.

    22.12.2026: чтобы показать цены 153 сцен, студия 3366 раз ходила в Redis за теми же
    четырьмя настройками — 2–4 секунды на каждое открытие. Ставится декоратором на ответы,
    которые цены только ПОКАЗЫВАЮТ; списания читают настройки как раньше.
    """
    if _reading.get() is not None:  # вложенный блок пользуется внешним
        yield
        return
    token = _reading.set({})
    try:
        yield
    finally:
        _reading.reset(token)


def once(key, read):
    """read() — один раз за блок one_reading(); вне блока — просто read()."""
    memo = _reading.get()
    if memo is None:
        return read()
    if key not in memo:
        memo[key] = read()
    return memo[key]


def _forget(key: str) -> None:
    memo = _reading.get()
    if memo is not None:
        memo.pop(CACHE_PREFIX + key, None)


def _stored(key: str):
    """Строка настройки из кэша или БД; None — настройки нет."""
    cache_key = CACHE_PREFIX + key
    raw = cache.get(cache_key, _MISSING)
    if raw is _MISSING:
        from .models import AppSetting
        row = AppSetting.objects.filter(key=key).only("value").first()
        raw = row.value if row is not None else None
        cache.set(cache_key, raw, CACHE_TTL)
    return raw


def get_runtime(key: str, default):
    """Значение настройки из БД с кэшем 30с; тип приводится по типу default.

    bool-default: строка из ("1", "true", "True") -> True, иначе False.
    int-default: int(value). float-default: float(value). Остальное — str(value).
    При ЛЮБОЙ ошибке (нет таблицы, нет БД, кривое значение) -> default.
    """
    try:
        raw = once(CACHE_PREFIX + key, lambda: _stored(key))
        if raw is None:
            return default
        # ВАЖНО: bool раньше int (bool — подкласс int).
        if isinstance(default, bool):
            return raw in ("1", "true", "True")
        if isinstance(default, int):
            return int(raw)
        if isinstance(default, float):
            return float(raw)
        return str(raw)
    except Exception:
        return default


def set_runtime(key: str, value) -> None:
    """Upsert настройки + сброс кэша. bool сериализуем как "1"/"0"."""
    from .models import AppSetting

    if isinstance(value, bool):
        value = "1" if value else "0"
    AppSetting.objects.update_or_create(key=key, defaults={"value": str(value)})
    cache.delete(CACHE_PREFIX + key)
    _forget(key)


def delete_runtime(key: str) -> None:
    """Удалить override настройки (строку AppSetting) + сбросить кэш.

    После вызова get_runtime(key, default) снова начнёт возвращать default —
    это единственный способ вернуть runtime-настройку в состояние "не задано"
    (set_runtime может только ПЕРЕЗАПИСАТЬ значение, не стереть его). Безопасно
    вызывать для ключа, которого и так нет в БД (просто ничего не удалит).
    """
    from .models import AppSetting

    AppSetting.objects.filter(key=key).delete()
    cache.delete(CACHE_PREFIX + key)
    _forget(key)
