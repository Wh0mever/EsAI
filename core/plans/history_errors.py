"""Понятная причина неудачной генерации для «Истории действий» (Fara, 10.12.2026).

Сырые ошибки провайдеров человеку не показываем: они на английском, с номерами
запросов, а часть — про наш собственный счёт у провайдера («Insufficient credits»
OpenRouter, «payment_issue» ElevenLabs), и человек прочёл бы это как «у меня не
хватило кредитов». Здесь грубая, но устойчивая сортировка по признакам в тексте:
на сайт уходит только код причины, сам текст берётся из словарей сайта на языке
человека. Полный текст ошибки видит только администратор.

Порядок правил важен: «нарушение условий… copyrighted_material» — это авторские
права, а не запрещённое содержание; «не хватило кредитов» у человека — раньше
общего «402 Insufficient credits» нашего счёта.

Ревью 11.12: HTTP-код — только рядом с «http/status/code» (как в
ai.provider_errors): голое «500» ловилось в «не длиннее 500 символов», «402» —
внутри id. «violat»/«запрещ» — только про содержание: «violates unique
constraint» базы и «Доступ запрещён» — не «запрещённое содержание». Сбой нашей
стороны мультстудия пишет с пометкой «сбой сервиса», отказ модели по описанию —
«описание отклонено» (cartoon.tasks, cartoon.views).
"""
from __future__ import annotations

import re

REAL_PERSON = "real_person"          # модель не принимает фото/упоминание реальных людей
COPYRIGHT = "copyright"              # результат похож на чужого персонажа, музыку, бренд
SENSITIVE = "sensitive"              # запрещённое содержание фото или текста
MODERATION = "moderation"            # отклонено модерацией (без подробностей)
BAD_PROMPT = "bad_prompt"            # описание не годится: пустое, короткое, не про сцену
PROMPT_TOO_LONG = "prompt_too_long"  # текст длиннее, чем принимает модель
BAD_IMAGE = "bad_image"              # картинка не подошла: формат, размер, не скачалась
BAD_PARAMS = "bad_params"            # модель не приняла формат, длину, пропорции
NO_CHARACTER = "no_character"        # у мультфильма не выбран герой
BUSY = "busy"                        # сервис перегружен, стоит повторить
NO_CREDITS = "no_credits"            # у человека не хватило кредитов к моменту готовности
SERVICE = "service"                  # сбой на нашей стороне или у провайдера
PROVIDER_FAILED = "provider_failed"  # модель не смогла сделать результат
NOT_DELIVERED = "not_delivered"      # результат до человека не дошёл (сцену удалили, обрыв)
CANCELLED = "cancelled"              # человек сам остановил генерацию
OTHER = "other"

CODES = (REAL_PERSON, COPYRIGHT, SENSITIVE, MODERATION, BAD_PROMPT, PROMPT_TOO_LONG, BAD_IMAGE, BAD_PARAMS,
         NO_CHARACTER, BUSY, NO_CREDITS, SERVICE, PROVIDER_FAILED, NOT_DELIVERED, CANCELLED, OTHER)

# Общее «не получилось» без подробностей: у потерянной генерации это «не дошло».
_GENERIC_FAILED = "_generic_failed"

# HTTP-код — только в контексте «http/status/code»: «http 402», "code":402, status=429.
_HTTP = r"(?<![a-z])(?:http|status|code)[\s\"':=_]*"

_RULES = (
    # «отменено у поставщика» — не человеком: это ниже, сбой провайдера.
    (CANCELLED, r"отменено (пользователем|человеком)|cancell?ed by (the )?user"),
    (REAL_PERSON, r"PrivacyInformation|real (person|people)|\bfaces?\b"
                  r"|реальн\w* (\w+ )?(человек|люд|ребён|ребен|личност|персон)|имена реальных"
                  r"|\bизвестн\w* (\w+ )?(общественн|публичн|люд|личност|персон)|публичн\w* (\w+ )?(лиц|персон|люд)"),
    (COPYRIGHT, r"copyright|авторск"),
    (NO_CREDITS, r"не хватило кредитов|недостаточно кредитов|insufficient_tokens"),
    # Модерация — раньше «запрещённого»: «blocked through content moderation (PROHIBITED_CONTENT)»
    # у Gemini — это именно модерация модели.
    (MODERATION, r"moderation|модерац"),
    (SENSITIVE, r"SensitiveContent|sensitive (information|content)|nsfw|unsafe|content.?policy|safety"
                r"|violat\w* (of )?(our |the |its |their )?(terms|polic|guideline|usage|content)|Terms of Service"
                r"|prohibited|недопустим|неприемлем|запрещ\w* (тем|содерж|контент|материал)|насили|небезопасн"
                r"|откровенн|описание отклонено"),
    (BAD_PROMPT, r"слишком коротк|не содержит (достаточного )?описани|запрос пуст"
                 r"|является инструкцией|не соответствует описанию"),
    (PROMPT_TOO_LONG, r"size must be between|(prompt|text|input|caption)[^.]{0,60}(too long|at most \d+ char|exceed)"
                      r"|too many characters|слишком длинн"),
    (BAD_IMAGE, r"invalid image|image (format|size|resolution|dimension)|unsupported image|image.?url"
                r"|failed to (download|fetch)|could not (download|fetch|load) (the )?(image|file|url)"),
    (BAD_PARAMS, r"parameters? specified in the request are not valid|supports? the requested parameter"
                 r"|not supported|invalid_request|InvalidParameter|invalid (parameter|value)|ZodError"
                 r"|captions are not enough"),
    (NO_CHARACTER, r"не выбран персонаж"),
    (BUSY, _HTTP + r"429\b|rate.?limit|too many requests|system_busy|heavy traffic|overloaded|перегруж"),
    (SERVICE, _HTTP + r"(40[123]|50[0234])\b|Insufficient credits|available credits|requires more credits"
              r"|can only afford|insufficient_quota|quota|exhausted balance|key limit|payment_required"
              r"|payment_issue|paid_plan_required|Internal Server Error|Bad Gateway|Service Unavailable"
              r"|Gateway Time-?out|timed? ?out|Max retries|connection (refused|reset|aborted|error)"
              r"|ConnectionError|ConnectionPool|closed (the )?connection|ответила не JSON|недоступ"
              r"|сбой сервиса|\bсет[ьи]\b"),
    (PROVIDER_FAILED, r"провайдер вернул|у поставщика|task failed|status: ?FAIL|could not generate"
                      r"|нет изображения|no image"),
    (_GENERIC_FAILED, r"не получил|не удал(ось|ась)|не сохранил|failed"),
)
_COMPILED = tuple((code, re.compile(pattern, re.IGNORECASE)) for code, pattern in _RULES)


def error_code(text: str | None, *, lost: bool = False) -> str:
    """Код причины по тексту ошибки. lost — провайдер сделал, а человек не получил."""
    text = str(text or "")
    for code, pattern in _COMPILED:
        if pattern.search(text):
            # «Потерянное» с обрывом сети или общим «не получилось» — «не дошло»:
            # деньги не списаны, человеку важно именно это. Явный отказ модели
            # («провайдер вернул failed») так и остаётся отказом модели.
            if lost and code in (SERVICE, _GENERIC_FAILED):
                return NOT_DELIVERED
            return PROVIDER_FAILED if code == _GENERIC_FAILED else code
    return NOT_DELIVERED if lost else OTHER
