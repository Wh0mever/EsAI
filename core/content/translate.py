"""Перевод статьи блога на английский и кыргызский служебной моделью OpenRouter.

Текст статьи (Markdown) переводится одним вызовом, заголовок и анонс — вторым,
в JSON. Ответ проверяется: тот же объём, те же ссылки и заголовки, язык тот,
что просили (по тому же правилу, по которому сайт решает, есть ли перевод, —
content/i18n.py). Не прошёл проверку — статья не меняется, причина пишется в
translations["errors"], а в лог уходит ошибка.

Перевод идёт минутами, а статью в это время могут править в админке: результат
записывается под блокировкой строки и только в поля, которые никто не трогал,
пока шёл перевод.
"""
from __future__ import annotations

import json
import logging
import re
import threading

import requests
from django.db import transaction
from django.utils import timezone

from . import i18n

logger = logging.getLogger(__name__)

SETTING = "BLOG_TRANSLATE_MODEL"
TIMEOUT = (10, 300)
MAX_TOKENS = 24000
TITLE_MAX = 200

LANG_NAMES = {"en": "English", "kg": "Kyrgyz (кыргыз тили, Cyrillic script)"}
LANG_RULES = {
    "en": "Write in English. The currency «сом» becomes «som»; «₽» and «$» stay as they are.",
    "kg": ("Write in Kyrgyz with Cyrillic letters (ң, ө, ү). Use the established Kyrgyz terms: "
           "жасалма интеллект (ЖИ), нейротармак. The currency «сом» stays «сом»."),
}

CONTENT_SYSTEM = """You translate articles of EsAI (esai.kg), an AI platform from Kyrgyzstan, from Russian into {lang}.
Rules:
- Return ONLY the translated article in Markdown: no comments, no preface, no code fences around it.
- Keep the Markdown structure exactly: the same headings with the same levels, lists, tables, bold and italic, quotes, links, images and code blocks, in the same order. Do not add or drop sections or sentences.
- Never change URLs, link targets, image paths, e-mail addresses, @handles, hashtags or code.
- Keep brand, product and AI model names as they are (EsAI, ChatGPT, Claude, Gemini, DeepSeek, Grok, Seedance, Nano Banana, FLUX, Veo, Kling, Sora and others). Keep numbers, dates and prices.
- Translate the interface labels quoted in the text too, keeping the quotes.
- {rules}
- Write naturally, as a native editor would, for readers in Kyrgyzstan and Central Asia."""

META_SYSTEM = """You translate fields of an EsAI (esai.kg) blog article from Russian into {lang}.
Return a JSON object with exactly the keys you were given, each value translated. A title stays a title: no trailing period, under 200 characters. Keep brand and AI model names, numbers and prices as they are.
{rules}"""


class TranslateError(Exception):
    """Перевод не получился или не прошёл проверку — статью не трогаем."""


# Сколько потрачено на перевод в этом процессе (OpenRouter отдаёт цену вызова в usage.cost):
# команда translate_blog_posts печатает итог.
_spent_lock = threading.Lock()
_spent = {"usd": 0.0, "calls": 0}


def _add_spent(usage) -> None:
    try:
        cost = float((usage or {}).get("cost") or 0)
    except (TypeError, ValueError):
        cost = 0.0
    with _spent_lock:
        _spent["usd"] += cost
        _spent["calls"] += 1


def spent() -> dict:
    with _spent_lock:
        return dict(_spent)


# ---------------------------------------------------------------- вызов модели

def _message_text(message) -> str:
    content = (message or {}).get("content")
    if isinstance(content, list):  # части ответа (у некоторых моделей)
        return "".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    return str(content or "")


def _chat(system: str, user: str, *, json_mode: bool = False) -> tuple[str, str]:
    """(текст ответа, модель). Сетевые исключения пробрасываются — задача повторит позже."""
    from ai.service_llm import post_chat

    body = {
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0.2,
        "max_tokens": MAX_TOKENS,
        "usage": {"include": True},
        # У gemini-3.5-flash «размышления» не выключаются (OpenRouter: mandatory) и
        # оплачиваются как ответ — для перевода берём самые короткие и не возвращаем их.
        "reasoning": {"effort": "minimal", "exclude": True},
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    response = post_chat(body, setting=SETTING, timeout=TIMEOUT)
    status = int(getattr(response, "status_code", 0) or 0)
    if status == 429 or status >= 500:
        # Перегрузка или сбой OpenRouter — не ошибка статьи: задача повторит позже.
        raise requests.HTTPError(f"OpenRouter ответил {status}", response=response)
    if not (200 <= status < 300):
        raise TranslateError(f"OpenRouter ответил {status}: {(getattr(response, 'text', '') or '')[:300]}")
    try:
        data = response.json()
        choice = data["choices"][0]
    except (ValueError, KeyError, IndexError, TypeError):
        raise TranslateError("в ответе модели нет текста") from None
    if choice.get("finish_reason") == "length":
        raise TranslateError("ответ модели оборван по длине")
    usage = data.get("usage") or {}
    _add_spent(usage)
    logger.info("блог: перевод моделью %s — токенов %s→%s, $%s", data.get("model"),
                usage.get("prompt_tokens"), usage.get("completion_tokens"), usage.get("cost"))
    return _message_text(choice.get("message")), str(data.get("model") or "")


# ---------------------------------------------------------------- проверки

_URL = re.compile(r"https?://[^\s)\]>\"'«»]+")
_LINK_TARGET = re.compile(r"\]\(([^)\s]+)")
_HEADING = re.compile(r"^#{1,6}\s", re.M)
_FENCE = re.compile(r"^```(?:markdown|md)?[ \t]*\n(.*)\n```$", re.S)

LANGUAGE_WHY = {
    ("en", i18n.COPY): "в английском переводе осталась кириллица",
    ("en", i18n.WRONG): "вместо английского — кыргызский текст",
    ("kg", i18n.COPY): "похоже на русский, а не на кыргызский текст (русские слова, мало букв ң, ө, ү)",
    ("kg", i18n.WRONG): "вместо кыргызского — текст латиницей",
}


def strip_fence(text: str) -> str:
    """Модель иногда заворачивает ответ в ```markdown … ``` — снимаем обёртку."""
    raw = str(text or "").strip()
    match = _FENCE.match(raw)
    return match.group(1).strip() if match else raw


def _links(text: str) -> set[str]:
    found = {u.rstrip(".,;:!?") for u in _URL.findall(text)}
    found.update(t for t in _LINK_TARGET.findall(text) if t)
    return found


def check_content(source: str, out: str, lang: str) -> str | None:
    """Почему перевод текста не годится (None — годится)."""
    if not out.strip():
        return "пустой ответ"
    if out.strip() == source.strip():
        return "вернулся русский текст"
    if len(source) >= i18n.MIN_COMPARE_CHARS:
        ratio = len(out) / max(1, len(source))
        # Та же граница, что у сайта: перевод короче — сайт счёл бы его обрывком и не показал.
        if ratio < i18n.PARTIAL_RATIO:
            return f"перевод короче русского в {1 / ratio:.1f} раза"
        if ratio > 2.2:
            return "перевод длиннее русского больше чем вдвое"
    lost = sorted(link for link in _links(source) if link not in out)
    if lost:
        return "пропали ссылки: " + ", ".join(lost[:3])
    want, got = len(_HEADING.findall(source)), len(_HEADING.findall(out))
    if abs(want - got) > max(1, want // 10):
        return f"заголовков {got} вместо {want}"
    return check_language(out, lang, source)


def check_language(text: str, lang: str, source: str = "") -> str | None:
    """Тот ли язык — по правилу сайта (i18n.language_problem)."""
    problem = i18n.language_problem(text, lang, source)
    if problem:
        return LANGUAGE_WHY.get((lang, problem), "не тот язык")
    return None


def _fit_title(title: str) -> str:
    title = " ".join(str(title or "").split()).rstrip(".")
    if len(title) <= TITLE_MAX:
        return title
    cut = title[: TITLE_MAX - 1]
    if " " in cut:
        cut = cut[: cut.rfind(" ")]
    return cut.rstrip(" ,:;—-") + "…"


# ---------------------------------------------------------------- перевод

def translate_markdown(source: str, lang: str) -> tuple[str, str]:
    system = CONTENT_SYSTEM.format(lang=LANG_NAMES[lang], rules=LANG_RULES[lang])
    text, model = _chat(system, source)
    # Обёртку ```markdown … ``` снимаем, только если сама статья не начинается с блока кода:
    # иначе это её собственный блок, и снятие сломало бы разметку.
    out = str(text or "").strip() if source.lstrip().startswith("```") else strip_fence(text)
    why = check_content(source, out, lang)
    if why:
        raise TranslateError(why)
    return out, model


def translate_fields(fields: dict, lang: str) -> tuple[dict, str]:
    """{"title": …, "excerpt": …} → те же ключи на lang."""
    system = META_SYSTEM.format(lang=LANG_NAMES[lang], rules=LANG_RULES[lang])
    text, model = _chat(system, json.dumps(fields, ensure_ascii=False), json_mode=True)
    try:
        data = json.loads(strip_fence(text))
    except ValueError:
        raise TranslateError("заголовок и анонс пришли не в JSON") from None
    if not isinstance(data, dict):
        raise TranslateError("заголовок и анонс пришли не в JSON")
    out = {}
    for key, value in fields.items():
        got = str(data.get(key) or "").strip()
        if not got:
            raise TranslateError(f"нет перевода поля {key}")
        why = check_language(got, lang, str(value or ""))
        if not why and key == "title" and i18n.title_problem(got, lang, str(value or "")):
            why = LANGUAGE_WHY[(lang, i18n.COPY)]
        if why:
            raise TranslateError(f"{key}: {why}")
        out[key] = _fit_title(got) if key == "title" else got
    return out, model


def _error_entry(previous, why: str, src: str) -> dict:
    """Запись об ошибке: сколько раз подряд перевод этого русского текста не прошёл проверку."""
    count = 1
    if isinstance(previous, dict) and previous.get("src") == src:
        try:
            count = int(previous.get("count") or 0) + 1
        except (TypeError, ValueError):
            count = 1
    return {"at": timezone.now().isoformat(timespec="seconds"), "why": str(why)[:300], "src": src, "count": count}


def record_error(post, lang: str, why: str) -> None:
    """Записать причину неудачи в translations["errors"][lang] — под блокировкой строки и
    поверх свежих данных: правки, сделанные в админке за время перевода, не затираются."""
    src = i18n.source_hash(post)
    model = type(post)
    with transaction.atomic():
        fresh = model.objects.select_for_update().filter(pk=post.pk).first()
        if fresh is None:
            return
        data = dict(fresh.translations or {}) if isinstance(fresh.translations, dict) else {}
        errors = dict(data.get("errors") or {})
        errors[lang] = _error_entry(errors.get(lang), why, src)
        data["errors"] = errors
        model.objects.filter(pk=post.pk).update(translations=data)
    post.translations = data


_record_error = record_error  # прежнее имя


def _snapshot(post, lang: str) -> dict:
    return {"content": i18n._norm(getattr(post, f"content_{lang}", "")),
            "title": i18n._norm(getattr(post, f"title_{lang}", "")),
            "excerpt": i18n._norm(getattr(post, f"excerpt_{lang}", "")),
            "meta": dict(i18n._meta(post, lang))}


def _without_field_flags(meta: dict) -> dict:
    return {key: value for key, value in (meta or {}).items() if not key.endswith("_manual")}


def translate_lang(post, lang: str, *, force: bool = False) -> str:
    """Перевести статью на lang и сохранить. Возвращает "done" / "skipped…" / "error: …".

    Сетевые ошибки (requests) пробрасываются — задача повторит позже; если текст к этому
    времени уже переведён, он сохраняется до того, как ошибка уйдёт выше.
    """
    current = i18n.state(post, lang)
    # Без русского текста переводить нечего (статья из одного заголовка).
    whole = i18n.needs_translation(post, lang, force=force) and bool(i18n._norm(post.content_ru))
    snap = _snapshot(post, lang)
    old_meta = snap["meta"]
    # Заголовок и анонс, поправленные руками, машина оставляет (кроме «Перевести заново»).
    keep_title = bool(old_meta.get("title_manual")) and not force
    keep_excerpt = bool(old_meta.get("excerpt_manual")) and not force
    # Вместо текста лежал русский или чужой язык — заголовок, скорее всего, тоже не перевод.
    retitle = whole and (force or current in (i18n.STALE, i18n.COPY, i18n.WRONG))
    title_ru, excerpt_ru = i18n._norm(post.title_ru), i18n._norm(post.excerpt)
    fields: dict = {}
    if title_ru and (not snap["title"] or snap["title"] == title_ru
                     or (not keep_title and (retitle or i18n.title_needs(post, lang)))):
        fields["title"] = title_ru
    if excerpt_ru and (not snap["excerpt"] or snap["excerpt"] == excerpt_ru
                       or (not keep_excerpt and (whole or i18n.excerpt_needs(post, lang)))):
        fields["excerpt"] = excerpt_ru
    if not whole and not fields:
        return "skipped"

    src = i18n.source_hash(post)
    content, model_name = "", ""
    if whole:
        try:
            content, model_name = translate_markdown(post.content_ru or "", lang)
        except TranslateError as exc:
            logger.error("блог: статья %s (%s) не переведена на %s — %s", post.pk, post.slug, lang, exc)
            record_error(post, lang, str(exc))
            return f"error: {exc}"
    translated, meta_model = {}, ""
    fields_error = None
    network_error = None
    if fields:
        try:
            translated, meta_model = translate_fields(fields, lang)
        except TranslateError as exc:
            fields_error = f"заголовок и анонс: {exc}"
        except requests.RequestException as exc:
            if not whole:
                raise
            # Текст уже переведён и оплачен — сохраняем его, заголовок и анонс доделает повтор.
            network_error = exc
    if fields_error and not whole:
        logger.error("блог: статья %s (%s) не переведена на %s — %s", post.pk, post.slug, lang, fields_error)
        record_error(post, lang, fields_error)
        return f"error: {fields_error}"

    model = type(post)
    written: list[str] = []
    with transaction.atomic():
        fresh = model.objects.select_for_update().filter(pk=post.pk).first()
        if fresh is None:
            return "skipped"
        now = _snapshot(fresh, lang)
        fresh_meta = now["meta"]
        # Пока шёл перевод (минуты), статью могли поправить в админке — чужую правку не затираем.
        body_ok = (whole and now["content"] == snap["content"]
                   and _without_field_flags(fresh_meta) == _without_field_flags(old_meta))
        update = []
        if body_ok:
            setattr(fresh, f"content_{lang}", content)
            update.append(f"content_{lang}")
        for kind in ("title", "excerpt"):
            if kind not in translated:
                continue
            touched = now[kind] != snap[kind] or (fresh_meta.get(f"{kind}_manual") and not old_meta.get(f"{kind}_manual"))
            if touched:
                continue
            setattr(fresh, f"{kind}_{lang}", translated[kind])
            update.append(f"{kind}_{lang}")
            written.append(kind)
        data = dict(fresh.translations or {}) if isinstance(fresh.translations, dict) else {}
        if body_ok:
            meta = {"src": src, "at": timezone.now().isoformat(timespec="seconds"),
                    "model": model_name or meta_model, "auto": True}
            # Ручные заголовок/анонс, которые машина не тронула, остаются ручными.
            for kind in ("title", "excerpt"):
                if fresh_meta.get(f"{kind}_manual") and kind not in written:
                    meta[f"{kind}_manual"] = True
            data[lang] = meta
        elif written and any(fresh_meta.get(f"{kind}_manual") for kind in written):
            meta = {key: value for key, value in fresh_meta.items()
                    if key not in {f"{kind}_manual" for kind in written}}
            if meta:
                data[lang] = meta
            else:
                data.pop(lang, None)
        errors = dict(data.get("errors") or {})
        if fields_error:
            errors[lang] = _error_entry(errors.get(lang), fields_error, src)
        elif body_ok or (written and not whole):
            errors.pop(lang, None)
        if errors:
            data["errors"] = errors
        else:
            data.pop("errors", None)
        if update or data != (fresh.translations or {}):
            fresh.translations = data
            update.append("translations")
            # updated_at не трогаем: русская страница не менялась, для поисковиков дата та же.
            fresh.save(update_fields=update)
    for name in update:
        setattr(post, name, getattr(fresh, name))
    if network_error is not None:
        raise network_error
    if whole and not body_ok:
        logger.warning("блог: статья %s (%s), %s — перевод правили, пока он шёл: текст не записан",
                       post.pk, post.slug, lang)
        return "skipped: перевод правили, пока он шёл"
    if fields_error:
        logger.error("блог: статья %s (%s), %s — %s", post.pk, post.slug, lang, fields_error)
        return f"error: {fields_error}"
    logger.info("блог: статья %s (%s) переведена на %s: %s", post.pk, post.slug, lang, ", ".join(update))
    return "done"


def translate_post(post, langs=i18n.LANGS, *, force: bool = False) -> dict:
    """Перевести статью на langs; {lang: результат}."""
    return {lang: translate_lang(post, lang, force=force) if lang in i18n.LANGS else "unknown"
            for lang in langs}
