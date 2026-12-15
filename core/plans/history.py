"""История действий человека: за что списались кредиты и за что — нет (Fara, 10.12.2026).

Клиентка уверяла, что за видео с фото реального человека у неё списались
кредиты. Генерация не получилась, и списания не было, но доказать это ей было
нечем: на сайте этого не видно. Теперь у каждого человека есть лента — в
профиле у него самого и в админке у сотрудника:

- каждое движение кредитов: траты (что именно, какой моделью), покупки, бонусы,
  возвраты, переводы, промокоды, подписка;
- каждая генерация, которая ничего не стоила: не получилась (с понятной
  причиной), ещё в работе (сколько зарезервировано) или бесплатная.

Новых таблиц нет — лента собирается из того, что уже пишется:
- plans.TokenTransaction — append-only журнал кредитов. Строка есть — кредиты
  двигались, нет строки — не двигались. Это и есть ответ на «за что списали».
- ai.GenerationLog — журнал платных генераций. В ленту идут только те, что НЕ
  списали кредитов. Выданная за деньги генерация уже стоит в ленте своей
  транзакцией: второй строкой она читалась бы как двойное списание.

Порядок — новые сверху; страницы по курсору «время|источник|id», чтобы строки
двух журналов с одинаковым временем не терялись и не повторялись.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.db.models import Q, Sum
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import history_errors

logger = logging.getLogger(__name__)

PAGE_DEFAULT = 30
PAGE_MAX = 100
TEXT_MAX = 140
SUMMARY_DAYS = 30
# Генерация, «открытая» дольше этого, человеку уже ничего не принесёт: довоз и
# сверки отрабатывают за минуты. Показываем как «не дошло», а не «в работе» навсегда.
OPEN_STALE_AFTER = timedelta(hours=6)
# 30.06.2026 кредиты пересчитаны ÷1000 (миграция plans 0015), а старые строки
# журнала остались в прежнем масштабе: «−15 000 кр» за ответ чата. Человеку они
# только путают — его лента начинается с нынешнего масштаба. Сотрудник видит всё,
# старые строки помечены legacy. (На проде таких строк 222 у 9 человек.)
LEGACY_BEFORE = datetime(2026, 6, 30, 2, 36, tzinfo=dt_timezone.utc)

FILTER_ALL, FILTER_SPEND, FILTER_INCOME, FILTER_FAILED = "all", "spend", "income", "failed"
FILTERS = (FILTER_ALL, FILTER_SPEND, FILTER_INCOME, FILTER_FAILED)

# Источники и их порядок при одинаковом времени (больше — выше в ленте).
SRC_TX, SRC_GEN = 2, 1
_PREFIX = {SRC_TX: "tx", SRC_GEN: "gen"}

STATUS_DONE, STATUS_FAILED, STATUS_RUNNING = "done", "failed", "running"

# Причина транзакции → (что, где). «Что» и «где» — коды: подписи на языке
# человека берёт сайт из своих словарей (locales/*/history.json).
REASONS = {
    "chat": ("chat", "chat"),
    "stt": ("stt", "chat"),
    "purchase": ("purchase", "wallet"),
    "admin": ("admin", "wallet"),
    "bonus": ("bonus", "wallet"),
    "welcome": ("welcome", "wallet"),
    "daily_bonus": ("daily_bonus", "wallet"),
    "refund": ("refund", "wallet"),
    "referral": ("referral", "wallet"),
    "transfer_in": ("transfer_in", "wallet"),
    "transfer_out": ("transfer_out", "wallet"),
    "promo": ("promo", "wallet"),
    "creator_credit": ("creator_credit", "wallet"),
    "subscription": ("subscription", "wallet"),
    "subscription_expire": ("subscription_expire", "wallet"),
    "cartoon_keyframe": ("keyframe", "studio"),
    "cartoon_scene": ("video", "studio"),
    "cartoon_character": ("character", "studio"),
    "cartoon_voice": ("voice", "studio"),
    "cartoon_music": ("music", "studio"),
    "cartoon_sfx": ("sfx", "studio"),
    "vstudio_video": ("video", "vstudio"),
    "vstudio_image": ("image", "vstudio"),
    "merge_video": ("merge", "merge"),
    "merge_voice": ("voice", "merge"),
    "merge_music": ("music", "merge"),
    "creative_image": ("image", "creative"),
    "creative_video": ("video", "creative"),
    "creative_character": ("character", "creative"),
}

# Все коды «что» и «где», которые может прислать лента: по ним сверяются словари сайта.
KINDS = frozenset({kind for kind, _ in REASONS.values()} | {
    "other", "tryon", "image", "video", "keyframe", "character",
    "referral_clawback", "account_merge_in", "account_merge_out"})
AREAS = frozenset({area for _, area in REASONS.values()} | {"bot", "other"})
NOTES = frozenset({"interrupted", "partial", "recovered", "top_up"})

_GEN_AREA = {"chat": "chat", "studio": "studio", "bot": "bot", "vstudio": "vstudio", "creative": "creative"}
# Неудачные попытки мультстудии (cartoon.journal): params.what → что показать.
_STUDIO_WHAT = {"frame": "keyframe", "tryon": "tryon", "character": "character", "scene": "video"}


# --------------------------------------------------------------- курсор ---

def make_cursor(at: datetime, src: int, pk: int) -> str:
    return f"{at.isoformat()}|{src}|{pk}"


def parse_cursor(raw: str | None):
    """(время, источник, id) или None. Кривой курсор — как его отсутствие: первая страница."""
    if not raw:
        return None
    try:
        at_raw, src_raw, pk_raw = str(raw).rsplit("|", 2)
        at = parse_datetime(at_raw)
        src, pk = int(src_raw), int(pk_raw)
    except (TypeError, ValueError, OverflowError):
        return None
    if at is None or src not in _PREFIX or not (2000 <= at.year <= 2999):
        return None
    if timezone.is_naive(at):
        at = timezone.make_aware(at, dt_timezone.utc)
    return at, src, pk


def _after(qs, cursor, src: int):
    """Строки источника src, идущие в ленте строго после курсора.

    Порядок ленты: время ↓, источник ↓, id ↓. При равном времени строка
    «младшего» источника идёт после курсора, «старшего» — до него.
    """
    if cursor is None:
        return qs
    at, c_src, c_pk = cursor
    if src < c_src:
        return qs.filter(created_at__lte=at)
    if src > c_src:
        return qs.filter(created_at__lt=at)
    return qs.filter(Q(created_at__lt=at) | Q(created_at=at, pk__lt=c_pk))


# ------------------------------------------------------------- источники ---

def _tx_rows(user, cursor, flt: str, n: int, admin: bool) -> list:
    from .models import TokenTransaction

    if flt == FILTER_FAILED:
        return []
    qs = TokenTransaction.objects.filter(user=user)
    if not admin:
        qs = qs.filter(created_at__gte=LEGACY_BEFORE)
    if flt == FILTER_SPEND:
        qs = qs.filter(delta__lt=0)
    elif flt == FILTER_INCOME:
        qs = qs.filter(delta__gt=0)
    qs = _after(qs, cursor, SRC_TX).order_by("-created_at", "-pk")
    return [(row.created_at, SRC_TX, row.pk, row) for row in qs[:n]]


def uncharged_logs(user):
    """Генерации человека, которые не списали кредитов: неудачи, «в работе», бесплатные."""
    from ai.models import GenerationLog

    done = (GenerationLog.STATUS_DELIVERED, GenerationLog.STATUS_RECOVERED)
    return (GenerationLog.objects.filter(user=user)
            .exclude(status__in=done, credits_charged__gt=0))


def _failed_q(now):
    from ai.models import GenerationLog

    return (Q(status__in=(GenerationLog.STATUS_FAILED, GenerationLog.STATUS_LOST))
            | Q(status__in=GenerationLog.OPEN_STATES, updated_at__lt=now - OPEN_STALE_AFTER))


def _gen_rows(user, cursor, flt: str, n: int, now) -> list:
    if flt in (FILTER_SPEND, FILTER_INCOME):
        return []
    qs = uncharged_logs(user)
    if flt == FILTER_FAILED:
        qs = qs.filter(_failed_q(now))
    qs = _after(qs, cursor, SRC_GEN).order_by("-created_at", "-pk").defer("stages")
    return [(row.created_at, SRC_GEN, row.pk, row) for row in qs[:n]]


# -------------------------------------------------------------- обогащение ---

def _clip(text, limit: int = TEXT_MAX) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _int(value):
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _meta(row) -> dict:
    meta = getattr(row, "meta", None)
    return meta if isinstance(meta, dict) else {}


def _params(log) -> dict:
    params = getattr(log, "params", None)
    return params if isinstance(params, dict) else {}


class _Context:
    """Всё, на что ссылаются строки страницы, — одним запросом на вид объекта."""

    def __init__(self, rows: list, lang: str, user):
        # Подписи берутся только из объектов этого человека (ревью 11.12): id в meta
        # пишет сервер, но чужой чат или сцена не должны попасть в ленту ни при каком сбое.
        self.user = user
        self.lang = lang
        self.logs, self.scenes, self.characters, self.sessions = {}, {}, {}, {}
        self.models, self.packages, self.takes, self.presets = {}, {}, {}, {}
        tx_meta = [_meta(r[3]) for r in rows if r[1] == SRC_TX]
        gens = [r[3] for r in rows if r[1] == SRC_GEN]
        self._safe(self._load_logs, tx_meta)
        self.all_logs = gens + list(self.logs.values())
        gen_params = [_params(g) for g in self.all_logs]
        self._safe(self._load_scenes, tx_meta)
        self._safe(self._load_characters, tx_meta + gen_params)
        self._safe(self._load_presets, tx_meta + gen_params)
        self._safe(self._load_sessions, tx_meta)
        self._safe(self._load_models, tx_meta)
        self._safe(self._load_packages, tx_meta)
        self._safe(self._load_takes)

    @staticmethod
    def _safe(fn, *args):
        # Подпись к строке — украшение: без неё лента всё равно верна и нужна.
        try:
            fn(*args)
        except Exception:  # noqa: BLE001
            logger.exception("история действий: не загрузилось %s", getattr(fn, "__name__", fn))

    def _load_logs(self, metas):
        from ai.models import GenerationLog

        ids = {_int(m.get("genlog")) for m in metas} | {_int(m.get("generation_log")) for m in metas}
        ids -= {None}
        if ids:
            self.logs = {g.pk: g for g in GenerationLog.objects.filter(pk__in=ids, user=self.user)
                         .defer("stages")}

    def _load_scenes(self, metas):
        from cartoon.models import CartoonScene

        ids = {_int(m.get("scene")) for m in metas} | {g.scene_id for g in self.all_logs}
        ids -= {None}
        if ids:
            self.scenes = {s.pk: s for s in CartoonScene.objects.filter(pk__in=ids, project__user=self.user)
                           .select_related("preset")}

    def _load_characters(self, metas):
        from cartoon.models import CartoonCharacter

        ids = {_int(m.get("character")) for m in metas} - {None}
        if ids:
            self.characters = {c.pk: c for c in CartoonCharacter.objects.filter(pk__in=ids)}

    def _load_presets(self, metas):
        from cartoon.models import CartoonPreset

        ids = {_int(m.get("preset")) for m in metas} - {None}
        if ids:
            self.presets = {p.pk: p for p in CartoonPreset.objects.filter(pk__in=ids)}

    def _load_sessions(self, metas):
        from ai.models import AiChatSession

        ids = {_int(m.get("session_id")) for m in metas} | {g.session_id for g in self.all_logs}
        ids -= {None}
        if ids:
            self.sessions = dict(AiChatSession.objects.filter(pk__in=ids, user=self.user)
                                 .values_list("pk", "title"))

    def _load_models(self, metas):
        from ai.models import GPTModels

        ids = ({str(m.get("model") or "") for m in metas} | {str(m.get("openrouter_id") or "") for m in metas}
               | {g.model for g in self.all_logs if g.kind not in ("voice", "music", "sfx")})
        ids = {i for i in ids if "/" in i}
        if ids:
            self.models = dict(GPTModels.objects.filter(openrouter_id__in=ids).values_list("openrouter_id", "name"))

    def _load_packages(self, metas):
        from .models import TokenPackage

        ids = {_int(m.get("package_id")) for m in metas} - {None}
        if ids:
            self.packages = {p.pk: p for p in TokenPackage.objects.filter(pk__in=ids)}

    def _load_takes(self):
        from vstudio.models import Take

        uids = {str(_params(g).get("take") or "") for g in self.all_logs if g.source == "vstudio"} - {""}
        if uids:
            self.takes = {t.uid: t for t in Take.objects.filter(uid__in=uids, user=self.user)
                          .select_related("shot")}

    # --- подписи

    def model_name(self, raw) -> str:
        raw = str(raw or "")
        if not raw or "/" not in raw:
            return ""
        return self.models.get(raw) or raw.split("/", 1)[1]

    def scene_title(self, scene) -> str:
        from core.langutils import tr

        if scene is None:
            return ""
        if getattr(scene, "custom_title", ""):
            return scene.custom_title
        if scene.preset_id and scene.preset is not None:
            return tr(scene.preset, "title", self.lang)
        return ""

    def preset_title(self, preset_id) -> str:
        from core.langutils import tr

        preset = self.presets.get(_int(preset_id))
        return tr(preset, "title", self.lang) if preset is not None else ""

    def character_name(self, character_id) -> str:
        from core.langutils import tr

        character = self.characters.get(_int(character_id))
        return tr(character, "name", self.lang) if character is not None else ""

    def package_name(self, package_id) -> str:
        from core.langutils import tr

        package = self.packages.get(_int(package_id))
        return tr(package, "name", self.lang) if package is not None else ""

    def session_title(self, session_id) -> str:
        return _clip(self.sessions.get(_int(session_id)) or "", 80)

    def scene_text(self, scene) -> str:
        """Что в сцене происходит — словами человека: его реплика или описание своей сцены."""
        if scene is None:
            return ""
        return _clip(getattr(scene, "dialogue", "") or getattr(scene, "custom_text", "") or "")

    def log_text(self, log) -> str:
        """Что человек просил — его словами, а не служебным промптом для модели."""
        if log is None:
            return ""
        params = _params(log)
        if log.source == "vstudio":
            take = self.takes.get(str(params.get("take") or ""))
            shot = getattr(take, "shot", None)
            return _clip(getattr(shot, "prompt_text", "") or "")
        if log.source == "studio" and log.kind in ("video", "keyframe"):
            # Промпт съёмки — английский текст режиссёра; человеку понятнее его реплика.
            return self.scene_text(self.scenes.get(log.scene_id))
        if log.kind in ("voice", "music", "sfx"):
            return ""   # текст реплики уже есть у сцены; промпт музыки — служебный
        return _clip(log.prompt)


# ------------------------------------------------------------------ строки ---

def _scaled(value: int, legacy: bool) -> int:
    return int(round(value / 1000)) if legacy else int(value)


def _money(meta: dict) -> dict | None:
    """Денежный эквивалент списания, записанный в момент операции (plans.money.snapshot).

    Валюта и сумма — тогдашние: смена курса или валюты человека историю не меняет.
    У старых строк его нет — показываем только кредиты.
    """
    raw = meta.get("money")
    if not isinstance(raw, dict) or raw.get("cur") not in ("KGS", "RUB", "USD"):
        return None
    try:
        lo, hi = float(raw.get("lo")), float(raw.get("hi"))
    except (TypeError, ValueError):
        return None
    if not (lo >= 0 and hi >= lo):
        return None
    return {"cur": raw["cur"], "lo": lo, "hi": hi}


def _tx_item(tx, ctx: _Context, admin: bool) -> dict:
    meta = _meta(tx)
    kind, area = REASONS.get(tx.reason, ("other", "other"))
    legacy = tx.created_at < LEGACY_BEFORE
    item = {
        "id": f"tx:{tx.pk}",
        "at": tx.created_at.isoformat(),
        "source": "credits",
        "kind": kind,
        "area": area,
        "status": STATUS_DONE,
        "credits": _scaled(tx.delta, legacy),
        "balance_after": _scaled(tx.balance_after, legacy),
        "title": "",
        "model": "",
        "text": "",
    }
    reason = tx.reason
    log = ctx.logs.get(_int(meta.get("genlog")) or _int(meta.get("generation_log")))
    if reason == "chat":
        if meta.get("video"):
            item["kind"] = "video"
        elif meta.get("image"):
            item["kind"] = "image"
        item["title"] = ctx.session_title(meta.get("session_id"))
        item["model"] = ctx.model_name(meta.get("openrouter_id") or meta.get("model"))
        if meta.get("interrupted"):
            item["note"] = "interrupted"
        elif meta.get("partial"):
            item["note"] = "partial"
        elif meta.get("recovered"):
            item["note"] = "recovered"
    elif reason == "stt":
        seconds = _int(meta.get("seconds"))
        if seconds:
            item["seconds"] = seconds
    elif area == "studio":
        if reason == "cartoon_character":
            item["title"] = ctx.character_name(meta.get("character"))
        elif reason == "cartoon_keyframe" and not meta.get("scene"):
            item["kind"] = "tryon"     # примерка героя в сцене библиотеки
            item["title"] = ctx.preset_title(meta.get("preset"))
            item["text"] = ctx.character_name(meta.get("character"))
        else:
            scene = ctx.scenes.get(_int(meta.get("scene")))
            item["title"] = ctx.scene_title(scene)
            if reason in ("cartoon_scene", "cartoon_keyframe"):
                item["text"] = ctx.scene_text(scene)
        chars = _int(meta.get("chars"))
        if reason == "cartoon_voice" and chars:
            item["chars"] = chars
    elif area in ("vstudio", "creative"):
        item["model"] = ctx.model_name(meta.get("model") or (log.model if log else ""))
        item["text"] = ctx.log_text(log)
        if area == "creative":
            item["tool"] = str(meta.get("tool") or "")
        if meta.get("partial"):
            item["note"] = "partial"
    elif area == "merge":
        chars, seconds = _int(meta.get("chars")), _int(meta.get("seconds") or meta.get("duration_s"))
        if chars:
            item["chars"] = chars
        if seconds:
            item["seconds"] = seconds
        if meta.get("partial"):
            item["note"] = "partial"
    elif reason == "purchase":
        item["title"] = ctx.package_name(meta.get("package_id"))
        bonus = _int(meta.get("bonus_tokens"))
        if bonus:
            item["bonus"] = _scaled(bonus, legacy)
    elif reason == "promo":
        item["title"] = str(meta.get("code") or "")
    elif reason in ("transfer_in", "transfer_out"):
        # Те же поля показывает страница переводов (users.TransferHistoryView).
        item["title"] = str(meta.get("from_label" if reason == "transfer_in" else "to_label") or "")
        item["text"] = _clip(meta.get("comment") or "")
    elif reason == "referral":
        percent = _int(meta.get("percent"))
        if percent:
            item["percent"] = percent
    elif reason == "refund" and meta.get("kind") == "referral_clawback":
        item["kind"] = "referral_clawback"
    elif reason in ("admin", "creator_credit") and meta.get("kind") in ("merge_in", "merge_out"):
        item["kind"] = "account_merge_in" if meta.get("kind") == "merge_in" else "account_merge_out"
    elif reason == "subscription" and meta.get("top_up"):
        item["note"] = "top_up"
    money = _money(meta) if tx.delta < 0 else None
    if money:
        item["money"] = money
    if admin:
        item["admin"] = {"tx_id": tx.pk, "reason": reason, "meta": meta,
                         "genlog_id": log.pk if log else None, "legacy": legacy,
                         "raw_delta": int(tx.delta), "raw_balance_after": int(tx.balance_after)}
    return item


def _gen_status(log, now) -> tuple[str, str | None]:
    from ai.models import GenerationLog

    if log.status in (GenerationLog.STATUS_DELIVERED, GenerationLog.STATUS_RECOVERED):
        return STATUS_DONE, None
    if log.status in GenerationLog.OPEN_STATES:
        if log.updated_at and now - log.updated_at > OPEN_STALE_AFTER:
            return STATUS_FAILED, history_errors.NOT_DELIVERED
        return STATUS_RUNNING, None
    lost = log.status == GenerationLog.STATUS_LOST
    return STATUS_FAILED, history_errors.error_code(log.error, lost=lost)


def _gen_item(log, ctx: _Context, admin: bool, now) -> dict:
    params = _params(log)
    area = _GEN_AREA.get(log.source, "other")
    if params.get("merge"):
        area = "merge"
    kind = log.kind
    what = str(params.get("what") or "")
    if log.source == "studio" and what in _STUDIO_WHAT:
        kind = _STUDIO_WHAT[what]
    status, error = _gen_status(log, now)
    item = {
        "id": f"gen:{log.pk}",
        "at": log.created_at.isoformat(),
        "source": "generation",
        "kind": kind,
        "area": area,
        "status": status,
        # Ни одна из этих генераций кредитов не списала: «0» — честный ответ.
        "credits": 0,
        "planned": int(log.credits_planned or 0),
        "error": error,
        "title": "",
        "model": "" if log.kind in ("voice", "music", "sfx") else ctx.model_name(log.model),
        "text": ctx.log_text(log),
    }
    if area == "studio":
        scene = ctx.scenes.get(log.scene_id)
        if kind == "tryon":
            item["title"] = ctx.preset_title(params.get("preset"))
            item["text"] = ctx.character_name(params.get("character"))
        elif kind == "character":
            item["text"] = _clip(log.prompt)
        else:
            item["title"] = ctx.scene_title(scene) or ctx.preset_title(params.get("preset"))
    elif area in ("chat", "bot"):
        item["title"] = ctx.session_title(log.session_id)
    elif area == "creative":
        item["tool"] = str(params.get("tool") or "")
    if admin:
        item["admin"] = {"genlog_id": log.pk, "status": log.status, "model": log.model,
                         "provider": log.provider, "provider_id": log.provider_id,
                         "error": log.error, "scene_id": log.scene_id, "params": params,
                         "cost_usd": str(log.provider_cost_usd) if log.provider_cost_usd is not None else None}
    return item


def _group_daily_bonus(items: list) -> list:
    """Ежедневные бонусы подряд — одной строкой: иначе за месяц они вытесняют всё остальное."""
    out = []
    for item in items:
        prev = out[-1] if out else None
        if (prev is not None and item["kind"] == "daily_bonus" and prev["kind"] == "daily_bonus"
                and "admin" not in item):
            prev["count"] = prev.get("count", 1) + 1
            prev["credits"] += item["credits"]
            prev["since"] = item["at"]
            continue
        out.append(item)
    return out


# ------------------------------------------------------------------- лента ---

def build(user, *, cursor: str | None = None, flt: str = FILTER_ALL, limit: int = PAGE_DEFAULT,
          lang: str = "ru", admin: bool = False) -> dict:
    """Страница истории: {"items": [...], "next": курсор или None, "summary": {...} на первой}."""
    flt = flt if flt in FILTERS else FILTER_ALL
    try:
        limit = max(1, min(PAGE_MAX, int(limit)))
    except (TypeError, ValueError):
        limit = PAGE_DEFAULT
    parsed = parse_cursor(cursor)
    now = timezone.now()
    rows = _tx_rows(user, parsed, flt, limit + 1, admin) + _gen_rows(user, parsed, flt, limit + 1, now)
    rows.sort(key=lambda r: (r[0], r[1], r[2]), reverse=True)
    more = len(rows) > limit
    rows = rows[:limit]
    ctx = _Context(rows, lang, user)
    items = [(_tx_item(r[3], ctx, admin) if r[1] == SRC_TX else _gen_item(r[3], ctx, admin, now)) for r in rows]
    if not admin:
        items = _group_daily_bonus(items)
    last = rows[-1] if rows else None
    page = {"items": items, "next": make_cursor(last[0], last[1], last[2]) if (more and last) else None}
    if parsed is None:
        page["summary"] = summary(user, now=now)
    return page


def summary(user, days: int = SUMMARY_DAYS, *, now=None) -> dict:
    """Итог за последние дни: сколько списано, сколько пришло, сколько попыток не получилось."""
    from .models import TokenTransaction

    now = now or timezone.now()
    since = max(now - timedelta(days=days), LEGACY_BEFORE)
    tx = TokenTransaction.objects.filter(user=user, created_at__gte=since)
    spent = tx.filter(delta__lt=0).aggregate(s=Sum("delta"))["s"] or 0
    received = tx.filter(delta__gt=0).aggregate(s=Sum("delta"))["s"] or 0
    failed = uncharged_logs(user).filter(_failed_q(now), created_at__gte=since).count()
    return {"days": days, "spent": int(-spent), "received": int(received), "failed": failed}
