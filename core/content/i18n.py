"""Есть ли у статьи блога настоящий перевод на английский и кыргызский.

Fara 09.12.2026: «статьи блога не переводит ни на английский, ни на кыргызский».
Сайт показывал только русский, а у 89 из 165 статей вместо перевода лежала
заглушка «This article is currently available in Russian…», копия русского
текста (так админка заполняла пустые языки) или обрывок. Здесь — единое правило,
что считать переводом: по нему сайт решает, какой текст показать, админка — что
написать в статусе, а перевод — что переводить. Ответ модели проверяется тем же
правилом (translate.check_language): что прошло проверку, здесь считается переводом.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime

LANGS = ("en", "kg")

# Состояния перевода одного языка.
OK = "ok"              # перевод есть
STALE = "stale"        # автоперевод сделан с прежнего русского текста — русский потом правили
MISSING = "missing"    # пусто
COPY = "copy"          # русский текст вместо перевода (точная копия или старая версия русского)
STUB = "stub"          # заглушка «статья пока на русском»
PARTIAL = "partial"    # перевод заметно короче русского — оборван
WRONG = "wrong"        # текст на другом языке: английский в кыргызском поле, кыргызский в английском

# Показывать на сайте: устаревший перевод всё ещё перевод, лучше русского.
SHOWABLE = frozenset({OK, STALE})
# Переводить автоматически (STALE — только если перевод был автоматическим).
NEEDS = frozenset({MISSING, COPY, STUB, PARTIAL, WRONG})

# Короче этого русский текст сравниваем только на совпадение: доля длины ничего не значит.
MIN_COMPARE_CHARS = 400
STUB_RATIO = 0.3
PARTIAL_RATIO = 0.6

# Язык текста: судим, только когда букв достаточно.
LANG_MIN_LETTERS = 40
# Английский: кириллицы не больше этой доли букв (названия интерфейса в кавычках — можно).
EN_MAX_CYRILLIC = 0.15
# Кыргызский: буквы ң, ө, ү — в живом тексте их 3–6 % букв, в русском нет вовсе.
# В длинном тексте (от KG_MARKS_MIN_CYRILLIC кириллических букв) нужна хотя бы одна на
# KG_LETTERS_PER_MARK кириллических букв: латиница (названия, промпты) их не содержит.
KG_MIN_LETTERS = 80
KG_LETTERS_PER_MARK = 250
# Короткий текст (анонс, заголовок) может обойтись без ң, ө, ү: «Кантип баштоо керек, кандай
# моделдер бар» — 10.12.2026 так был забракован верный анонс. Его судим по словам (_looks_russian).
KG_MARKS_MIN_CYRILLIC = 250
# Слова русского оригинала: короткий текст, в котором их не меньше этой доли (среди слов от 4 букв),
# — русский, если в нём нет ни одного кыргызского признака.
KG_SOURCE_OVERLAP = 0.75

_CYRILLIC = re.compile(r"[А-Яа-яЁёҢңӨөҮү]")
_LETTER = re.compile(r"[^\W\d_]")
_KYRGYZ = re.compile(r"[ңөүҢӨҮ]")
# Слово с приклеенным апострофом или дефисом: «Claude'до», «VPN-сиз», «2026-жылы», «что-то».
_TOKEN = re.compile(r"[\w'’ʼ`-]+")
_NOT_CYRILLIC = re.compile(r"[^А-Яа-яЁёҢңӨөҮү'’ʼ`-]")
_JOINER = re.compile(r"[-'’ʼ`]+")
# Частые служебные слова: в русском тексте они есть почти в каждой фразе, в кыргызском их нет.
# Слова, которые есть и в кыргызском («же» — «или», «он» — «десять», «от» — «огонь», «из» — «след»,
# «да», «а», «бы»), сюда не входят.
_RU_WORDS = frozenset((
    "и", "в", "во", "на", "не", "что", "как", "для", "это", "по", "с", "со", "без", "или", "до",
    "за", "к", "ко", "о", "об", "у", "так", "все", "всё", "вы", "мы", "она", "они", "оно", "его",
    "её", "ее", "их", "есть", "будет", "можно", "нужно", "только", "уже", "ещё", "еще", "если",
    "чтобы", "когда", "где", "который", "которая", "которое", "которые", "какой", "какая", "какие",
    "также", "тоже", "при", "через", "после", "чем", "вам", "вас", "ваш", "ваши", "свой", "свои",
    "один", "одна", "одно", "одном", "одной", "этот", "эта", "эти", "этого", "более", "очень",
    "даже", "но", "ли", "под", "над", "про", "между", "перед",
))
_KG_WORDS = frozenset((
    "жана", "менен", "үчүн", "бул", "деп", "эмес", "болот", "керек", "кантип", "кандай", "эмне",
    "бир", "дагы", "бар", "жок", "сиз", "сизге", "сизди", "сиздин", "биз", "биздин", "алар", "анын",
    "аны", "кайсы", "бардык", "аркылуу", "боюнча", "болуп", "эле", "гана", "ошол", "бирок", "болсо",
    "экен", "ал", "мен", "мында", "андан", "бирге", "тууралуу", "эми", "башка", "ар",
))


def _norm(value) -> str:
    """Текст для сравнения: переводы строк \\r\\n → \\n, пробелы по краям — не правка."""
    return str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def source_hash(post) -> str:
    """Отпечаток русского текста, с которого делается перевод (без учёта \\r\\n и пробелов по краям:
    админка при первом сохранении их убирает — это не новая версия текста)."""
    raw = "\n\x1f".join(_norm(getattr(post, name, "")) for name in ("title_ru", "excerpt", "content_ru"))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _meta(post, lang: str) -> dict:
    data = getattr(post, "translations", None)
    item = data.get(lang) if isinstance(data, dict) else None
    return item if isinstance(item, dict) else {}


def is_manual(post, lang: str) -> bool:
    """Текст перевода правили руками в админке — машина его сама не перезаписывает."""
    return _meta(post, lang).get("auto") is False


def _cyrillic_share(text: str) -> float | None:
    letters = len(_LETTER.findall(text))
    if not letters:
        return None
    return len(_CYRILLIC.findall(text)) / letters


def language_problem(text, lang: str, source: str = "") -> str | None:
    """Не тот язык: COPY (русский вместо перевода), WRONG (другой язык) или None.

    source — русский оригинал: если в нём самом много латиницы (английские промпты),
    перевод на кыргызский не считаем «английским» только из-за неё.
    """
    text = str(text or "")
    letters = len(_LETTER.findall(text))
    if letters < LANG_MIN_LETTERS:
        return None
    cyrillic = len(_CYRILLIC.findall(text))
    kyrgyz = len(_KYRGYZ.findall(text))
    if lang == "en":
        if cyrillic <= letters * EN_MAX_CYRILLIC:
            return None
        return WRONG if kyrgyz >= 3 and kyrgyz * KG_LETTERS_PER_MARK >= letters else COPY
    if lang == "kg":
        share = cyrillic / letters
        source_share = _cyrillic_share(str(source or ""))
        if share < 0.5 and (source_share is None or share < source_share * 0.5):
            return WRONG
        if cyrillic >= KG_MARKS_MIN_CYRILLIC:
            if kyrgyz * KG_LETTERS_PER_MARK < cyrillic:
                return COPY
        elif _looks_russian(text, source):
            return COPY
    return None


def _cyrillic_words(text) -> list:
    """Кириллические слова текста в нижнем регистре. Окончание, приклеенное к латинскому названию
    или числу («Claude'до», «VPN-сиз», «2026-жылы»), — не слово: «до» там не русский предлог.
    У слова с дефисом или апострофом берётся первая часть («что-то» → «что»)."""
    words = []
    for token in _TOKEN.findall(str(text or "")):
        if _NOT_CYRILLIC.search(token):
            continue
        head = _JOINER.split(token.strip("-'’ʼ`"), 1)[0]
        if head:
            words.append(head.lower())
    return words


def _looks_russian(text, source: str = "") -> bool:
    """Короткий текст на месте кыргызского — русский ли он.

    В коротком кыргызском тексте букв ң, ө, ү может не оказаться вовсе, поэтому судим по словам:
    русский — когда русских служебных слов хотя бы два и больше, чем кыргызских слов и слов
    с ң, ө, ү; или когда кыргызских признаков нет совсем, а слова почти все из русского
    оригинала (source).
    """
    words = _cyrillic_words(text)
    if not words:
        return False
    kyrgyz = sum(1 for word in words if word in _KG_WORDS or _KYRGYZ.search(word))
    russian = sum(1 for word in words if word in _RU_WORDS)
    if russian >= 2 and russian > kyrgyz:
        return True
    if kyrgyz or not source:
        return False
    source_words = set(_cyrillic_words(source))
    long_words = [word for word in words if len(word) >= 4]
    if len(long_words) < 2:
        return False
    return sum(1 for word in long_words if word in source_words) >= len(long_words) * KG_SOURCE_OVERLAP


def state(post, lang: str) -> str:
    """Состояние перевода статьи на lang (en / kg)."""
    ru = _norm(getattr(post, "content_ru", ""))
    text = _norm(getattr(post, f"content_{lang}", ""))
    if not text:
        return MISSING
    if ru and text == ru:
        return COPY
    # Ручной перевод не меряем по длине: человек мог сознательно написать короче.
    measure = len(ru) >= MIN_COMPARE_CHARS and not is_manual(post, lang)
    if measure and len(text) < len(ru) * STUB_RATIO:
        return STUB  # заглушка «статья пока на русском» — на любом языке
    # Старая версия русского текста (админка копировала русский в пустые языки, русский потом
    # правили) с нынешним не совпадает, но это всё равно не перевод.
    problem = language_problem(text, lang, ru)
    if problem:
        return problem
    if measure and len(text) < len(ru) * PARTIAL_RATIO:
        return PARTIAL
    meta = _meta(post, lang)
    if meta.get("auto") and meta.get("src") and meta.get("src") != source_hash(post):
        return STALE
    return OK


def states(post) -> dict:
    return {lang: state(post, lang) for lang in LANGS}


def showable(post) -> dict:
    """{en: bool, kg: bool} — есть ли что показать на этом языке вместо русского."""
    return {lang: state(post, lang) in SHOWABLE for lang in LANGS}


def outdated(post) -> dict:
    """{en: bool, kg: bool} — перевод (и ручной) сделан с прежнего русского текста."""
    current = source_hash(post)
    out = {}
    for lang in LANGS:
        src = _meta(post, lang).get("src")
        out[lang] = bool(src) and src != current
    return out


TRANSLATION_FIELDS = tuple(f"{kind}_{lang}" for lang in LANGS for kind in ("title", "excerpt", "content"))


def note_manual_edits(post, changed_fields) -> list:
    """Админ поправил перевод руками: запомнить, чтобы автоперевод это не затёр.

    Правка текста делает язык ручным (auto=False) — машина его больше сама не трогает,
    «Перевести заново» в админке переводит принудительно. Правка только заголовка или
    анонса помечает это поле: при переводе текста машина его оставит. Отметки полей
    переживают и последующую правку текста.
    Меняет post.translations в памяти; сохраняет вызывающий. Возвращает языки.
    """
    from django.utils import timezone

    data = dict(post.translations or {}) if isinstance(getattr(post, "translations", None), dict) else {}
    errors = dict(data.get("errors") or {})
    touched = []
    for lang in LANGS:
        kinds = {field.rsplit("_", 1)[0] for field in changed_fields if field.endswith(f"_{lang}")}
        if not kinds:
            continue
        touched.append(lang)
        meta = dict(data.get(lang) or {}) if isinstance(data.get(lang), dict) else {}
        if "content" in kinds:
            flags = {key: value for key, value in meta.items() if key.endswith("_manual")}
            meta = {"src": source_hash(post), "at": timezone.now().isoformat(timespec="seconds"),
                    "auto": False, **flags}
        for kind in ("title", "excerpt"):
            if kind in kinds:
                meta[f"{kind}_manual"] = True
        data[lang] = meta
        errors.pop(lang, None)
    if errors:
        data["errors"] = errors
    else:
        data.pop("errors", None)
    post.translations = data
    return touched


def needs_translation(post, lang: str, *, force: bool = False) -> bool:
    """Переводить ли текст статьи на lang. Ручной перевод (без отметки автоперевода) сам не
    перезаписываем."""
    if force:
        return True
    current = state(post, lang)
    if current in NEEDS:
        return True
    return current == STALE  # STALE бывает только у автоперевода


def _field_needs(post, lang: str, kind: str, ru_field: str) -> bool:
    ru = _norm(getattr(post, ru_field, ""))
    if not ru:
        return False
    now = _norm(getattr(post, f"{kind}_{lang}", ""))
    if not now or now == ru:
        return True
    if _meta(post, lang).get(f"{kind}_manual"):
        return False
    if kind == "title":
        return title_problem(now, lang, ru)
    return language_problem(now, lang, ru) is not None


def title_problem(title, lang: str, source: str = "") -> bool:
    """Заголовок короткий — общее правило о языке его не меряет. Английский заголовок, в котором
    кириллица — больше половины букв, это русский заголовок. Кыргызский — русский по словам
    (_looks_russian): русские служебные слова или слова русского заголовка source без единого
    кыргызского признака. Точное совпадение с русским ловится и без этого."""
    text = str(title or "")
    letters = len(_LETTER.findall(text))
    if letters < 8:
        return False
    if lang == "en":
        return len(_CYRILLIC.findall(text)) * 2 > letters
    if lang == "kg":
        return _looks_russian(text, source)
    return False


def title_needs(post, lang: str) -> bool:
    """Заголовок на lang пуст или это русский заголовок — его надо перевести."""
    return _field_needs(post, lang, "title", "title_ru")


def excerpt_needs(post, lang: str) -> bool:
    """Анонс на lang пуст (при русском анонсе) или это русский анонс."""
    return _field_needs(post, lang, "excerpt", "excerpt")


def wants(post, lang: str, *, force: bool = False) -> bool:
    """Есть ли что переводить на lang: текст, заголовок или анонс."""
    return needs_translation(post, lang, force=force) or title_needs(post, lang) or excerpt_needs(post, lang)


# Автоперевод, дважды не прошедший проверку на нынешнем русском тексте, сам больше не
# запускается (каждая попытка оплачена) — только кнопкой в админке или с --force.
MAX_AUTO_FAILURES = 2


def failing(post, lang: str) -> bool:
    data = getattr(post, "translations", None)
    errors = data.get("errors") if isinstance(data, dict) else None
    error = errors.get(lang) if isinstance(errors, dict) else None
    if not isinstance(error, dict) or error.get("src") != source_hash(post):
        return False
    try:
        return int(error.get("count") or 0) >= MAX_AUTO_FAILURES
    except (TypeError, ValueError):
        return False


def translated_since(post, lang: str, timestamp: float) -> bool:
    """Язык переведён автоматически не раньше timestamp (секунды Unix)."""
    meta = _meta(post, lang)
    if not meta.get("auto") or not meta.get("at"):
        return False
    try:
        return datetime.fromisoformat(str(meta["at"])).timestamp() >= float(timestamp) - 1
    except (TypeError, ValueError):
        return False
