"""Сборка сцены мультфильма: персонаж → кадр → видео, и склейка в ролик.

Порядок шагов — не прихоть, а способ удержать одного и того же героя во всех
сценах (главное требование клиента). Замер 25.08.2026:

  * если просто дать видео-модели текстовый промпт, она рисует персонажа
    заново в каждой сцене — получается нарезка из разных мультиков;
  * если сначала сделать КАДР сцены моделью с референсом (Nano Banana), герой
    переносится почти без изменений — та же морда, тот же костюм. Этот кадр и
    уходит в видео как first_frame, поэтому ролик стартует с нужного героя.

Отсюда два шага на сцену: кадр (секунды) и видео (минуты). Оба идут в Celery,
чтобы не держать веб-запрос.

Списание — строго по факту. Кадр и видео оплачиваются каждый в свой момент
успеха; если видео не получилось, деньги за кадр не возвращаются (он сделан и
остаётся у пользователя), а за видео не берутся вовсе.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import uuid

import requests
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction

from ai.handlers import _openrouter_config, _video_model_params
from plans.wallet import charge_tokens

from .pricing import LIBRARY_FRAME_MODEL, frame_model, hero_frame_credits

logger = logging.getLogger(__name__)

# Кадр рисуется секунды, видео — минуты. Потолки с запасом, но не бесконечные:
# зависший запрос не должен занимать воркер навсегда.
IMAGE_TIMEOUT = (10, 180)
VIDEO_SUBMIT_TIMEOUT = (10, 60)
VIDEO_POLL_TIMEOUT = (10, 30)
# Ожидание ролика — по часам, а не по числу попыток: сто двадцать попыток с
# тридцатисекундным таймаутом каждая могли растянуться на час и пережить лимит
# задачи. Бюджет заметно меньше мягкого лимита render_scene (tasks.py).
VIDEO_POLL_SECONDS = 12 * 60
VIDEO_POLL_INTERVAL = 5


def _site_url(path: str) -> str:
    """Абсолютная ссылка на наш медиафайл — моделям нужен публичный URL."""
    from django.conf import settings

    base = (getattr(settings, "SITE_BASE_URL", "") or "https://esai.kg").rstrip("/")
    return path if path.startswith("http") else base + path


def supported_aspect(model_id: str, cfg: dict, want: str) -> str:
    """Формат, который эта видеомодель действительно принимает.

    Неверное значение отвергается целиком (400), поэтому если модель вертикаль
    не умеет, лучше снять горизонтально, чем не снять вовсе.
    """
    from ai.aspect import resolve as _resolve_aspect

    try:
        from ai.handlers import _openrouter_video_catalog

        spec = _openrouter_video_catalog(model_id) or {}
        return _resolve_aspect(want, "", spec.get("supported_aspect_ratios") or []) or want
    except Exception:
        logger.exception("формат: каталог модели %s недоступен", model_id)
        return want


def human_error(exc, what: str = "video") -> str:
    """Отказ провайдера — словами, понятными человеку в студии.

    «Кадр не получился: keyframe http 400: {...PrivacyInformation...}» никому
    ничего не говорит; «модель не принимает фото реальных людей» — говорит.
    """
    from ai.provider_errors import explain_image_error, explain_video_error

    text = str(exc or "")
    if what != "video":
        refused = image_refusal(text, hero=what == "hero")
        if refused:
            return refused
    shown, code = (explain_video_error if what == "video" else explain_image_error)(text)
    if code == "provider_error":
        return ("Видео не получилось — попробуйте ещё раз" if what == "video"
                else "Кадр не получился — попробуйте ещё раз")
    return shown


# Отказы Nano Banana (Gemini) по модерации. Из логов за пять дней: около двадцати
# пяти «нарисовать героя» упали с «Gemini blocked this request through content
# moderation» (block_reason SAFETY / PROHIBITED_CONTENT), и человек видел 502 и
# общее «попробуйте ещё раз» — то есть пробовал то же самое описание снова.
_IMAGE_BLOCKED_RE = re.compile(
    r"content moderation|block_reason|PROHIBITED_CONTENT|IMAGE_SAFETY|\"SAFETY\"", re.IGNORECASE)
# «Gemini could not generate an image (STOP)» и ответ без картинки: не запрет, а осечка.
_IMAGE_EMPTY_RE = re.compile(
    r"could not generate an image|в ответе нет изображения|no images? (?:was |were )?(?:generated|returned)",
    re.IGNORECASE)

IMAGE_BLOCKED_HERO = ("Модель отказалась рисовать это описание: похоже на реального человека, "
                      "ребёнка в откровенном виде или запрещённую тему. Опишите героя по-другому — "
                      "например, как мультяшного персонажа.")
IMAGE_BLOCKED_FRAME = ("Модель отказалась рисовать этот кадр: похоже на реального человека, "
                       "ребёнка в откровенном виде или запрещённую тему. Возьмите другого героя "
                       "или опишите сцену по-другому.")
IMAGE_EMPTY = "Картинка не получилась — попробуйте ещё раз или чуть измените описание."


def image_refusal(text: str, hero: bool = False) -> str:
    """Понятный текст, если модель картинок отказала по модерации или вернула пусто."""
    text = str(text or "")
    if _IMAGE_BLOCKED_RE.search(text):
        return IMAGE_BLOCKED_HERO if hero else IMAGE_BLOCKED_FRAME
    if _IMAGE_EMPTY_RE.search(text):
        return IMAGE_EMPTY
    return ""


def image_blocked(exc) -> bool:
    """Отказ модерации — это не сбой сервиса, а «так рисовать нельзя» (ответ 422)."""
    return bool(_IMAGE_BLOCKED_RE.search(str(exc or "")))


def _save_bytes(raw: bytes, folder: str, ext: str) -> str:
    return default_storage.save(f"{folder}/{uuid.uuid4().hex}.{ext}", ContentFile(raw))


_DESCRIBE_SYSTEM = (
    "You look at a picture of a cartoon hero and describe WHO it is, for an image generator "
    "that will draw this same hero in other scenes.\n"
    'Answer JSON only: {"description": "...", "name": "..."}.\n'
    "description: one short English noun phrase — species first, then colours, body and clothing, "
    'e.g. "a fluffy grey kitten with green eyes in a red scarf" or "a bearded man in a blue hoodie". '
    "At most 120 characters, no sentences, no scene, no background.\n"
    "name: a short friendly name in Russian, one or two words, no quotes."
)

# Имя из имени файла («13209910», «IMG_2024», «photo 3») именем героя не является:
# такое заменяем на человеческое, придуманное по картинке. Телефоны и мессенджеры
# называют файлы по-своему, поэтому правил три.
#  1. Приложение само назвало файл — дальше может стоять что угодно.
_FILE_BY_APP_RE = re.compile(
    r"^(?:screen[\s_\-]?shot|скриншот|снимок[\s_]экрана|whatsapp|viber|telegram|fb_img|received_"
    r"|snapchat-|picsart|inshot|chatgpt image|gemini_generated|fullsizerender|mvimg|pxl_|dsc[nf]?_?\d"
    r"|file_[0-9a-f]{8}"
    r"|unnamed|untitled|download|blob$|без[\s_]?(?:имени|названия))", re.IGNORECASE)
#  2. Общее слово и номер: «IMG-20261222-WA0012», «photo_2026-12-22_10-10-10», «image (3)».
#     «Фото Айбека» — имя, которое дал человек, его не трогаем.
_FILE_NAME_RE = re.compile(
    r"^(?:img_e(?=\d)|img|images?|photo|pic|picture|file|original|снимок|фото|изображение|сүрөт)?"
    r"(?:[\s_\-.,()№#]|\d|(?<![^\W\d_])wa(?=\d))*(?:_[a-z]{1,2})?$", re.IGNORECASE)
#  3. Случайный набор: «7f3e2c1a-9b0d-…», «a1b2c3d4e5f6a7b8».
_FILE_HASH_RE = re.compile(r"^(?=.*\d)[0-9a-f][0-9a-f\-_]{15,}$", re.IGNORECASE)


def looks_like_file_name(name) -> bool:
    """Имя дал телефон или программа, а не человек."""
    text = str(name or "").strip()
    return not text or any(rule.match(text) for rule in (_FILE_BY_APP_RE, _FILE_NAME_RE, _FILE_HASH_RE))


def describe_character(character) -> dict:
    """Кто на картинке: {description, name}. Пустой словарь — если не вышло.

    Дешёвая модель со зрением, один раз на персонажа: доли цента.
    """
    ref = getattr(character, "image", None)
    if not ref:
        return {}
    from ai.service_llm import post_chat

    cfg = _openrouter_config()
    body = {
        "messages": [
            {"role": "system", "content": _DESCRIBE_SYSTEM},
            {"role": "user", "content": [
                {"type": "text", "text": "Кто на этой картинке?"},
                {"type": "image_url", "image_url": {"url": _site_url(ref.url)}},
            ]},
        ],
        "temperature": 0.2,
        "max_tokens": 200,
        "response_format": {"type": "json_object"},
    }
    r = post_chat(body, setting="STUDIO_SCENE_MODEL", timeout=(10, 60), cfg=cfg)
    if not (200 <= r.status_code < 300):
        raise RuntimeError(f"описание героя: http {r.status_code}: {r.text[:200]}")
    content = (((r.json() or {}).get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    match = re.search(r"\{.*\}", content, flags=re.S)
    data = json.loads(match.group(0) if match else content)
    if not isinstance(data, dict):
        return {}
    return {"description": " ".join(str(data.get("description") or "").split())[:200],
            "name": " ".join(str(data.get("name") or "").split())[:60]}


def ensure_description(character) -> None:
    """Дописать описание герою, если его нет.

    Без описания в промпт сцены уходит «the main character», и модель рисует
    человека вообще: загруженный кот превращался в выпускника-мужчину. Описание
    пишем один раз по самой картинке и сохраняем.
    """
    if not character or character.description or not getattr(character, "image", None):
        return
    try:
        data = describe_character(character)
    except Exception:
        logger.exception("описание героя %s не составилось", getattr(character, "pk", "?"))
        return
    description = data.get("description") or ""
    if not description:
        return
    from .models import CartoonCharacter, CartoonKeyframe

    fields = {"description": description}
    # Имя из имени файла меняем на человеческое — «13209910» героем не выглядит.
    if data.get("name") and looks_like_file_name(character.name):
        fields["name"] = data["name"]
    # Пишем, только если описания всё ещё нет. Героя гостя описывает первая примерка, и вторая
    # (другая вкладка, повтор после обрыва связи) ждёт здесь её конца: иначе она стёрла бы ниже
    # кадр, который первая только что нарисовала и за который списаны кредиты.
    if not CartoonCharacter.objects.filter(pk=character.pk, description="").update(**fields):
        ready = CartoonCharacter.objects.filter(pk=character.pk).values("description", "name").first()
        character.description = (ready or {}).get("description") or description
        character.name = (ready or {}).get("name") or character.name
        return
    for field, value in fields.items():
        setattr(character, field, value)
    # Кадры, нарисованные без описания, теперь неправильные: уберём из общего
    # кэша, чтобы примерка нарисовала героя заново, а не отдала старую ошибку.
    try:
        CartoonKeyframe.objects.filter(character=character).delete()
    except Exception:
        logger.exception("кадры героя %s не почистились", character.pk)


def build_scene_prompt(preset, character, *, cartoon: bool = False, stylized: bool = False) -> str:
    """Склеить промпт сцены: описание героя + что происходит + стиль.

    Слово «character» в промпте пресета заменяется описанием конкретного
    персонажа — так один пресет работает с любым героем.

    cartoon — нарисовать героя явно мультяшным (real_person.py): модель видео уже
    приняла его за живого человека.
    stylized — для FLUX Klein: без напоминания он рисует нарисованных людей почти
    фотографией, а такой кадр модель видео может отвергнуть.
    """
    from .real_person import CARTOON_RULE, STYLIZED_RULE, cartoon_style
    who = (getattr(character, "description", "") or "the character from the reference image").strip()
    scene = (preset.scene_prompt or "").strip()
    if "character" in scene.lower():
        # Заменяем аккуратно, сохраняя остальной текст пресета.
        import re

        # Артикль перед словом съедаем вместе с ним: «A character is…» при описании
        # «a ginger cat» иначе превращалось в «A a ginger cat is…».
        scene = re.sub(r"\b(?:the|a|an)\s+character\b|\bcharacter\b", who, scene, flags=re.IGNORECASE)
    else:
        scene = f"{who}. {scene}"
    if cartoon:
        return " ".join(p for p in (scene, cartoon_style(preset.style_prompt), CARTOON_RULE) if p)
    parts = [scene, cartoon_style(preset.style_prompt) if stylized else (preset.style_prompt or "").strip(),
             # Без этой строчки модель уводило в «обычного человека»: на сцене
             # выпускного загруженный кот превращался в парня в мантии.
             "The reference image shows exactly who the character is: keep the same species, "
             "body, face, colours and outfit, only change the pose and the surroundings. "
             "Never replace the character with a human or with anyone else.",
             STYLIZED_RULE if stylized else ""]
    return " ".join(p for p in parts if p)


def last_frame_of(video_path: str) -> str:
    """Последний кадр ролика картинкой. Пустая строка — если не вышло.

    С него начинается следующая сцена: так герой, одежда и комната не меняются
    от сцены к сцене (жалоба клиента: «персонажи не сохраняют внешность»).
    """
    import subprocess
    import tempfile
    from pathlib import Path

    try:
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "scene.mp4", Path(tmp) / "last.jpg"
            with default_storage.open(video_path, "rb") as fh:
                src.write_bytes(fh.read())
            res = subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-sseof", "-0.5",
                 "-i", str(src), "-vframes", "1", "-q:v", "3", str(dst)],
                capture_output=True, timeout=120)
            if res.returncode != 0 or not dst.exists() or not dst.stat().st_size:
                logger.warning("последний кадр: ffmpeg rc=%s", res.returncode)
                return ""
            return _save_bytes(dst.read_bytes(), "cartoon/keyframes/last", "jpg")
    except Exception:
        logger.exception("последний кадр сцены не достался")
        return ""


def generate_keyframe(preset, character, refs: list | None = None, aspect: str = "", model=None) -> str:
    """Кадр сцены с нужным персонажем. Возвращает путь в хранилище.

    Референсом идёт изображение персонажа — именно оно удерживает героя
    одинаковым от сцены к сцене, а описание не даёт модели подменить его.

    model — чем рисовать; пусто — по герою (pricing.frame_model). Превью витрины передают
    модель сцены: их видят все, экономить на них нечего.
    """
    from .real_person import hero_was_refused

    model = model or frame_model(preset, character)

    ensure_description(character)
    cfg = _openrouter_config()
    body = {
        "model": model.openrouter_id,
        "prompt": build_scene_prompt(preset, character, cartoon=hero_was_refused(character),
                                     stylized=model.openrouter_id == LIBRARY_FRAME_MODEL),
        "aspect_ratio": aspect or preset.aspect_ratio or "16:9",
    }
    references = []
    ref = getattr(character, "image", None)
    if ref:
        references.append({"type": "image_url",
                           "image_url": {"url": _site_url(ref.url)}})
    # Последний кадр предыдущей сцены: по нему модель держит ту же комнату,
    # ту же одежду и то же освещение — иначе мультфильм рассыпается.
    for extra in (refs or []):
        if extra:
            references.append({"type": "image_url",
                               "image_url": {"url": _site_url(default_storage.url(extra))}})
    if references:
        body["input_references"] = references

    r = requests.post(
        f"{cfg['base_url'].rstrip('/')}/images",
        json=body,
        headers={"Authorization": f"Bearer {cfg['api_key']}", "Content-Type": "application/json"},
        timeout=IMAGE_TIMEOUT,
    )
    if not (200 <= r.status_code < 300):
        raise RuntimeError(f"keyframe http {r.status_code}: {r.text[:600]}")
    item = ((r.json() or {}).get("data") or [{}])[0]
    b64 = item.get("b64_json") or ""
    if not b64:
        raise RuntimeError("keyframe: в ответе нет изображения")
    ext = "png" if "png" in (item.get("media_type") or "") else "jpg"
    return _save_bytes(base64.b64decode(b64), "cartoon/keyframes", ext)


def generate_scene_video(preset, keyframe_path: str, prompt: str = "",
                         negative: str = "", character=None, aspect: str = "",
                         entry=None, heartbeat=None, *, model=None, duration: int | None = None,
                         resolution: str = "") -> str:
    """Оживить кадр. Возвращает путь к mp4 в хранилище.

    Кадр уходит как first_frame — ролик начинается ровно с того, что человек
    уже увидел, поэтому персонаж и композиция не «прыгают».

    Промпт приходит готовым (его собирает режиссёр в director.py): раньше сюда
    уходила одна строка движения из пресета, и модель не знала ни героя, ни
    реплики — отсюда «персонажи не отрабатывают действия».

    model (строка «Моделей» или openrouter id), duration и resolution — снимок
    сцены, сделанный при «Снять» (pricing.shot_config): снимаем ровно то, что
    человек выбрал в доке и оплатил. Пусто — как в пресете (превью библиотеки).
    """
    cfg = _openrouter_config()
    model_id = (str(getattr(model, "openrouter_id", model) or "").strip()
                or preset.video_model.openrouter_id)
    params = _video_model_params(model_id, cfg, int(duration or preset.duration or 5),
                                 resolution or preset.resolution or "720p")

    body = {
        "model": model_id,
        "prompt": (prompt or preset.motion_prompt or preset.scene_prompt or "").strip(),
        "duration": params["duration"],
        "resolution": params["resolution"],
        "frame_images": [{
            "type": "image_url",
            "image_url": {"url": _site_url(default_storage.url(keyframe_path))},
            "frame_type": "first_frame",
        }],
    }
    # Формат мультфильма важнее формата пресета: человек выбрал его под то
    # место, куда выложит ролик. Сверяем с тем, что умеет модель.
    want_aspect = aspect or preset.aspect_ratio
    if want_aspect:
        body["aspect_ratio"] = supported_aspect(model_id, cfg, want_aspect)
    if negative:
        body["negative_prompt"] = negative
    # Герой уходит референсом и в саму видеомодель: первый кадр задаёт позу, а
    # референс держит внешность всю сцену — иначе лицо «плывёт» к концу.
    ref = getattr(character, "image", None)
    if ref:
        body["input_references"] = [{"type": "image_url",
                                     "image_url": {"url": _site_url(ref.url)}}]

    headers = {"Authorization": f"Bearer {cfg['api_key']}"}
    url = f"{cfg['base_url'].rstrip('/')}/videos"
    r = requests.post(url, json=body, headers=headers, timeout=VIDEO_SUBMIT_TIMEOUT)
    # Не все модели принимают референсы и запреты. Отказ по схеме — не повод
    # терять сцену: снимаем тем же промптом и с тем же первым кадром, но без
    # необязательных полей.
    if r.status_code == 400 and ("input_references" in body or "negative_prompt" in body):
        dropped = [name for key, name in (("input_references", "фото героя"),
                                          ("negative_prompt", "запретов")) if key in body]
        # Фото героя проверено только на Seedance 2.0 (vstudio/caps.py): на Mini,
        # Fast и 2.5 без него героя держит один первый кадр, и он может «поплыть».
        # Поэтому каждый такой случай — с моделью в лог и в журнал генераций.
        logger.warning("съёмка: модель %s не приняла %s (http 400: %s), снимаю без них",
                       model_id, " и ".join(dropped), r.text[:200])
        if entry is not None:
            entry.stage("refs_dropped", f"{model_id}: снято без {' и '.join(dropped)} — модель ответила 400")
        body.pop("input_references", None)
        body.pop("negative_prompt", None)
        r = requests.post(url, json=body, headers=headers, timeout=VIDEO_SUBMIT_TIMEOUT)
    if not (200 <= r.status_code < 300):
        raise RuntimeError(f"video submit http {r.status_code}: {r.text[:600]}")
    job = r.json() or {}
    polling_url = str(job.get("polling_url") or "").strip()
    job_id = str(job.get("id") or job.get("generation_id") or "").strip()
    if not polling_url and job_id:
        # Задача принята и будет оплачена — адрес опроса строим сами.
        polling_url = f"{cfg['base_url'].rstrip('/')}/videos/{job_id}"
    if not polling_url:
        raise RuntimeError("video submit: не пришёл polling_url")
    if entry is not None:
        entry.submitted(job_id, polling_url)

    import time

    poll: dict = {}
    deadline = time.monotonic() + VIDEO_POLL_SECONDS
    while True:
        if time.monotonic() >= deadline:
            raise RuntimeError("не дождались готовности видео")
        time.sleep(VIDEO_POLL_INTERVAL)
        # Съёмка жива: по этой отметке фоновая уборка отличает идущую съёмку
        # от оборвавшейся (tasks.fail_stale_work).
        if heartbeat is not None:
            heartbeat()
        try:
            p = requests.get(polling_url, headers=headers, timeout=VIDEO_POLL_TIMEOUT)
            data = p.json() or {}
            if isinstance(data, dict):
                poll = data
        except (requests.RequestException, ValueError):
            # Разрыв или битый ответ на одной итерации — не повод бросать всё,
            # ждём следующую. Только сетевые ошибки: широкий except глотал
            # SoftTimeLimitExceeded, и задачу потом молча убивал жёсткий лимит,
            # оставляя сцену «в работе» навсегда.
            continue
        st = str(poll.get("status") or "").lower()
        if st == "completed":
            break
        from ai.media_provider import VIDEO_FAILED_STATES

        if st in VIDEO_FAILED_STATES:  # + cancelled/expired (аудит 22.12)
            raise RuntimeError(f"провайдер вернул {st}")

    # Ссылка лежит в unsigned_urls и требует Bearer — без заголовка отдаёт 401.
    urls = poll.get("unsigned_urls") or []
    if not urls:
        raise RuntimeError("видео готово, но ссылки на файл нет")
    blob = requests.get(str(urls[0]), headers=headers, timeout=(10, 300))
    if not (200 <= blob.status_code < 300):
        raise RuntimeError(f"скачивание видео: http {blob.status_code}")
    return _save_bytes(blob.content, "cartoon/scenes", "mp4")


def _target_size(aspect: str) -> tuple[int, int]:
    """Размер кадра мультфильма под выбранный формат."""
    return {"9:16": (720, 1280), "1:1": (1080, 1080)}.get(aspect or "16:9", (1280, 720))


def _size_of(raw: bytes) -> tuple[int, int]:
    """Размер кадра ролика. (0, 0) — если прочитать не вышло."""
    import json as _json
    import subprocess
    import tempfile
    from pathlib import Path

    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "part.mp4"
            path.write_bytes(raw)
            out = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-print_format", "json",
                 "-show_streams", str(path)], capture_output=True, timeout=60).stdout
            stream = ((_json.loads(out or b"{}") or {}).get("streams") or [{}])[0]
            return int(stream.get("width") or 0), int(stream.get("height") or 0)
    except Exception:
        return 0, 0


def fit_to_format(raw: bytes, width: int, height: int) -> bytes:
    """Привести ролик к общему размеру: вписать целиком и добить полями.

    Сцены могли сниматься в разное время и в разном формате (человек поменял
    формат мультфильма на полпути). Склейка требует одинаковых кадров, а
    растягивать героя нельзя — поэтому вписываем и добиваем чёрным.
    """
    import subprocess
    import tempfile
    from pathlib import Path

    try:
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "in.mp4", Path(tmp) / "out.mp4"
            src.write_bytes(raw)
            vf = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                  f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1")
            res = subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
                 "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                 "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(dst)],
                capture_output=True, timeout=300)
            if res.returncode != 0 or not dst.exists() or not dst.stat().st_size:
                logger.warning("формат: ролик не привёлся к %sx%s (rc=%s)", width, height,
                               res.returncode)
                return raw
            return dst.read_bytes()
    except Exception:
        logger.exception("формат: приведение ролика не удалось")
        return raw


def assemble_project(project) -> str:
    """Склеить сцены проекта по порядку в один ролик. Путь в хранилище.

    Используем тот же concat_videos, что и «Продлить» в чате: он
    перекодирует, поэтому сцены с разными параметрами потока склеиваются без
    битого результата.
    """
    from ai.video_edit import concat_videos

    parts = []
    for scene in project.scenes.filter(status="ready").exclude(video="").order_by("order"):
        # Подстраховка: если человек добавил звук и ушёл, не дождавшись сведения,
        # мультфильм всё равно должен заговорить.
        if not scene.mixed_video and scene.audio_tracks.exists():
            try:
                from .audio import remix_scene

                remix_scene(scene)
            except Exception:
                logger.exception("склейка: сцена %s не свелась со звуком", scene.pk)
        try:
            # Сцена со звуком идёт в мультфильм сведённой.
            with default_storage.open(scene.mixed_video or scene.video, "rb") as fh:
                parts.append(fh.read())
        except Exception:
            logger.warning("склейка: сцена %s не читается, пропускаю", scene.pk)
    if not parts:
        raise RuntimeError("нет готовых сцен для склейки")
    # Все части — одного размера: иначе concat либо откажется, либо растянет
    # кадр. Формат берём у мультфильма, его выбрал человек.
    width, height = _target_size(project.aspect_ratio)
    try:
        parts = [p if _size_of(p) == (width, height) else fit_to_format(p, width, height)
                 for p in parts]
    except Exception:
        logger.exception("склейка: размеры частей не выровнялись")

    # Склейка берёт звук только если он есть во всех частях, поэтому немым
    # сценам дописываем тишину — иначе одна такая глушит весь мультфильм.
    try:
        from .audio import align_audio

        parts = align_audio(parts)
    except Exception:
        logger.exception("склейка: не удалось уравнять звук частей")
    joined = parts[0] if len(parts) == 1 else concat_videos(parts)
    if not joined:
        raise RuntimeError("склейка не удалась")

    # Заставка EsAI в конце (2,5 с «EsAI · Cartoon Studio · esai.kg/studio») — ВЫКЛЮЧЕНА
    # по просьбе клиента 25.10.2026: «убери, чтоб в готовых видео была надпись — сделано в EsAI».
    # Вернуть можно без выкладки: runtime-ключ cartoon_outro = on. Осечка заставки не должна
    # стоить оплаченного ролика, поэтому append_outro при любой ошибке отдаёт исходник.
    if outro_enabled():
        from .outro import append_outro

        joined = append_outro(joined)
    return _save_bytes(joined, "cartoon/movies", "mp4")


def outro_enabled() -> bool:
    """Ставить ли заставку EsAI в конец готового мультфильма (runtime cartoon_outro, по умолчанию нет)."""
    try:
        from adminapi.runtime import get_runtime

        return str(get_runtime("cartoon_outro", "off") or "off").strip().lower() in ("on", "1", "true", "yes")
    except Exception:  # noqa: BLE001 — настройки не должны ронять сборку мультфильма
        return False


def charge(user, amount: int, reason: str, meta: dict | None = None, *,
           respect_reserves: bool = False) -> None:
    """Списать кредиты. Ноль и меньше — молча ничего не делаем.

    respect_reserves=True — мгновенные траты (персонаж, примерка, кадр своей
    сцены, звук): только из свободного остатка, резервы идущих генераций
    (сцены, видео чата, дубли видеостудии) не трогаем. Съёмка сцены платит из
    своего резерва и зовёт без флага.
    """
    if amount and amount > 0:
        charge_tokens(user, int(amount), reason, meta=meta or {}, respect_reserves=respect_reserves)


# --- своя сцена --------------------------------------------------------------

CUSTOM_PRESET_SLUG = "custom-text-scene"
CUSTOM_TEXT_MIN = 3
# Fara 11.12 «промпт берёт только половину»: было 300, и сайт молча отрезал хвост —
# в потолок упиралось каждое четвёртое описание. Сцена — один кадр на 4–15 с:
# 2000 знаков хватает на подробную сцену, длиннее — уже история на несколько сцен.
CUSTOM_TEXT_MAX = 2000
CUSTOM_SCENE_MAX = 1500     # промпт первого кадра (англ.)
CUSTOM_MOTION_MAX = 2000    # что происходит за кадр (англ.)
# Описание героя («Нарисовать героя»): в карточку героя и так идёт до 1000 знаков.
HERO_PROMPT_MAX = 1000


class CustomSceneRejected(Exception):
    """Описание не годится для сцены (недопустимое содержание). Текст — для человека."""


def custom_base_preset():
    """Служебный пресет своих сцен: модели, стиль и цена — как у библиотеки.

    Заводится сам при первой своей сцене по образцу первой готовой сцены
    библиотеки. В витрину не попадает: у него нет превью, а витрина показывает
    только сцены с превью. Модели и стиль потом правятся в админке, как у
    любого пресета.
    """
    from .models import CartoonPreset

    base = CartoonPreset.objects.filter(slug=CUSTOM_PRESET_SLUG).select_related(
        "image_model", "video_model").first()
    if base:
        return base
    donor = (CartoonPreset.objects.filter(is_active=True, archived_at__isnull=True).exclude(preview_video="")
             .select_related("image_model", "video_model").order_by("id").first())
    if not donor:
        raise RuntimeError("В библиотеке нет ни одной готовой сцены — своей не на что опереться")
    base, _ = CartoonPreset.objects.get_or_create(slug=CUSTOM_PRESET_SLUG, defaults={
        "title": "Своя сцена", "title_en": "Custom scene", "title_kg": "Өз көрүнүшүм",
        "scene_prompt": "the character", "motion_prompt": "", "style_prompt": donor.style_prompt,
        "image_model": donor.image_model, "video_model": donor.video_model,
        "duration": donor.duration, "aspect_ratio": donor.aspect_ratio,
        "resolution": donor.resolution, "audience": donor.audience,
        "is_active": True, "sort_order": 10000,
    })
    return base


# Длительность здесь не называем: человек выбирает её в доке (и может сменить
# потом), а описание формируется один раз. Разложить движение по секундам
# снимаемой длины — работа режиссёра (director.py).
# Fara 11.12: «видео не делает как в промпте». Раньше описание ужималось до 1-2
# фраз кадра и одной фразы движения — подробности человека терялись по дороге.
_FORM_SYSTEM = (
    "You turn a user's description of ONE cartoon shot (any language) into prompts "
    "for an image model (first frame) and an image-to-video model (one continuous shot). "
    "Refer to the hero ONLY as 'the character' and never describe their appearance: "
    "it comes from a reference image. "
    "Keep EVERY concrete detail the user gave: other characters, creatures and objects and how they "
    "look, the place, weather and light, each action and event in the user's order, emotions, the mood "
    "and genre (for example a scary or a funny scene), sounds and camera wishes. Do not drop, merge "
    "away, generalize or soften details, and do not invent events the user did not write. "
    "Return ONLY a JSON object with keys: "
    "ok (boolean), reason (string, Russian, only when ok is false), "
    "title (string, at most 40 characters, in the user's language), "
    "scene (English, up to 4 sentences: the first frame - setting, who and what is in it, what the "
    "character is doing at that first moment, composition, lighting and mood), "
    "motion (English, up to 6 sentences: everything that happens during the shot in the user's "
    "order - every event and action, how things move, what is heard, and how the camera moves). "
    "Spooky or scary scenes (ghosts, monsters, dark places, sudden frights) are fine. "
    "Set ok=false for sexual content or nudity, graphic violence or gore, hate, self-harm, "
    "real public figures, or anything unsafe involving children."
)


def form_custom_scene(text: str) -> dict:
    """Описание от человека → {title, scene, motion}. Отказ — CustomSceneRejected.

    Дешёвая модель: вызов стоит доли цента и делается один раз на сцену.
    """
    import json as _json
    import re as _re

    from django.conf import settings

    from ai.service_llm import post_chat

    cfg = _openrouter_config()
    body = {
        "messages": [{"role": "system", "content": _FORM_SYSTEM},
                     {"role": "user", "content": text.strip()[:CUSTOM_TEXT_MAX]}],
        "temperature": 0.4,
        "max_tokens": 1500,
        "response_format": {"type": "json_object"},
    }
    r = post_chat(body, setting="STUDIO_SCENE_MODEL", timeout=(10, 60), cfg=cfg)
    if not (200 <= r.status_code < 300):
        raise RuntimeError(f"сцена по описанию: http {r.status_code}: {r.text[:200]}")
    content = (((r.json() or {}).get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    match = _re.search(r"\{.*\}", content, flags=_re.S)
    try:
        data = _json.loads(match.group(0) if match else content)
    except ValueError:
        raise RuntimeError("сцена по описанию: модель ответила не JSON")
    if not data.get("ok", True):
        raise CustomSceneRejected(str(data.get("reason") or "Такую сцену снять нельзя")[:200])
    scene = str(data.get("scene") or "").strip()
    if not scene:
        raise RuntimeError("сцена по описанию: пустой промпт")
    if "character" not in scene.lower():
        scene = f"The character. {scene}"
    from .director import clip_text

    return {"title": str(data.get("title") or "").strip()[:80],
            "scene": clip_text(scene, CUSTOM_SCENE_MAX),
            "motion": clip_text(data.get("motion") or "", CUSTOM_MOTION_MAX)}


def ensure_custom_prompt(scene) -> None:
    """Сформировать промпт своей сцены, если ещё не сформирован (один раз)."""
    if not scene.custom_text or scene.custom_prompt:
        return
    formed = form_custom_scene(scene.custom_text)
    scene.custom_prompt = formed["scene"]
    scene.custom_motion = formed["motion"]
    if formed["title"]:
        scene.custom_title = formed["title"]
    scene.save(update_fields=["custom_prompt", "custom_motion", "custom_title", "updated_at"])


def preset_for_scene(scene):
    """Пресет, по которому снимается сцена. У своей — служебный с её промптом.

    Копия, а не правка: служебный пресет общий для всех своих сцен.
    """
    import copy

    if not scene.custom_text:
        return scene.preset
    preset = copy.copy(scene.preset)
    preset.scene_prompt = scene.custom_prompt or scene.custom_text
    preset.motion_prompt = scene.custom_motion
    return preset


def draw_custom_keyframe(scene, character, user, aspect: str = "") -> tuple[str, int]:
    """Кадр своей сцены. Мимо общего запаса: пресет у всех своих сцен один,
    и кадр одного человека показался бы другому.

    user=None — не списывать: съёмка списывает сама, вместе с сохранением кадра.
    """
    ensure_custom_prompt(scene)
    preset = preset_for_scene(scene)
    path = generate_keyframe(preset, character, aspect=aspect)
    price = hero_frame_credits(preset, character)
    if user is not None:
        charge(user, price, "cartoon_keyframe",
               meta={"scene": scene.pk, "custom": True, "character": character.pk},
               respect_reserves=True)
    return path, price


def remember_pair_video(scene) -> bool:
    """Положить удачную съёмку в общий запас роликов пар.

    Только библиотечный герой: ролик со своим персонажем пользователя — его
    личное, и другим он не показывается. Лёгкая копия для автозапуска
    делается сразу; если ffmpeg не справился, витрина покажет оригинал.
    Возвращает True, если пара появилась в запасе впервые.

    Только съёмка с собственными моделью, качеством и длительностью пресета
    (снимок сцены, pricing.shot_config): ролик пары видят все, и дешёвый Mini
    480p или чужая длина не должны стать «этой сценой с этим героем» для
    каждого. Ключ — ещё и формат съёмки: вертикальный ролик в горизонтальном
    мультфильме показывал бы не то, что человек получит.
    """
    from django.core.files.base import ContentFile
    from django.core.files.storage import default_storage

    from .clips import make_clip
    from .models import CartoonKeyframe, CartoonPairVideo
    from .pricing import model_caps, shot_config

    character = scene.character or scene.project.character
    if not scene.video or not character or character.user_id is not None:
        return False
    # Своя сцена — не пара «герой + сцена библиотеки»: пресет у всех своих
    # сцен общий, и чужой ролик показался бы под чужим описанием.
    if getattr(scene, "custom_text", ""):
        return False
    # Реплика — слова самого человека, и модель их произносит в ролике.
    if (getattr(scene, "dialogue", "") or "").strip():
        return False
    shot = shot_config(scene)
    if not shot.preset_default:
        return False
    aspect = shot.aspect or "16:9"
    # Формат, которого модель не умеет, она подменяет своим — такой ролик не
    # годится в превью этого формата.
    caps = model_caps(shot.model)
    if caps is not None and caps.aspects and aspect not in caps.aspects:
        return False
    # Ролик «как у всех» — только с кадром из общего запаса в том же формате.
    # Кадр, нарисованный с оглядкой на прошлую сцену человека, несёт его комнату
    # и его героев (вплоть до загруженных фото) — показывать такое чужим нельзя.
    if not (scene.keyframe and CartoonKeyframe.objects.filter(
            preset_id=scene.preset_id, character=character, aspect_ratio=aspect,
            image=scene.keyframe).exists()):
        return False
    if CartoonPairVideo.objects.filter(preset_id=scene.preset_id, character=character,
                                       aspect_ratio=aspect).exists():
        return False

    clip_path = ""
    try:
        with default_storage.open(scene.video, "rb") as fh:
            clip = make_clip(fh.read())
        if clip:
            clip_path = default_storage.save(
                f"cartoon/pairs/{scene.preset_id}-{character.pk}-{aspect.replace(':', 'x')}.mp4",
                ContentFile(clip))
    except Exception:
        logger.exception("ролик пары: лёгкая копия не сделалась (сцена %s)", scene.pk)

    _, created = CartoonPairVideo.objects.get_or_create(
        preset_id=scene.preset_id, character=character, aspect_ratio=aspect,
        defaults={"video": scene.video, "clip": clip_path, "source_scene": scene})
    return created


def previous_anchor(scene) -> str:
    """Последний кадр предыдущей снятой сцены мультфильма (или пусто).

    Клиент: «если пользователь выбрал персонажа, он должен оставаться тем же
    персонажем во всём мультфильме». Опора на конец предыдущей сцены держит и
    героя, и одежду, и обстановку.
    """
    prev = (scene.project.scenes
            .filter(order__lt=scene.order).exclude(last_frame="")
            .order_by("-order", "-id").first())
    return prev.last_frame if prev else ""


def draw_linked_keyframe(scene, character, user, anchor: str,
                         aspect: str = "") -> tuple[str, int]:
    """Кадр сцены с оглядкой на конец предыдущей. Мимо общего запаса.

    В общий запас такой кадр не кладём: он привязан к конкретной истории, а не
    к паре «герой + сцена», и чужому человеку не подойдёт.

    user=None — не списывать: съёмка списывает сама, вместе с сохранением кадра.
    """
    preset = preset_for_scene(scene) if scene.custom_text else scene.preset
    path = generate_keyframe(preset, character, refs=[anchor], aspect=aspect)
    price = hero_frame_credits(preset, character)
    if user is not None:
        charge(user, price, "cartoon_keyframe",
               meta={"scene": scene.pk, "linked": True, "character": character.pk},
               respect_reserves=True)
    return path, price


def pooled_keyframe(preset_id, character, aspect: str = "16:9") -> str:
    """Уже нарисованный общий кадр пары «сцена + герой» в этом формате (или пусто)."""
    from .models import CartoonKeyframe

    row = (CartoonKeyframe.objects.filter(preset_id=preset_id, character=character,
                                          aspect_ratio=aspect or "16:9")
           .exclude(image="").first())
    return row.image if row else ""


def get_or_create_keyframe(preset, character, user=None, aspect: str = "16:9"):
    """Кадр «герой в сцене»: из общего запаса или нарисовать.

    Возвращает (путь, списано_кредитов). Уже нарисованный кадр отдаётся
    бесплатно — тем же кадром потом снимается и сама сцена, поэтому дважды за
    одно и то же человек не платит.
    """
    from .models import CartoonKeyframe

    ready = pooled_keyframe(preset.pk, character, aspect)
    if not ready and not character.description:
        # Первая примерка героя сначала описывает его и держит его строку до конца рисования.
        # Человек не дождался, обновил страницу и нажал снова — вторая ждала здесь, пока первая
        # рисовала этот же кадр: берём его.
        ensure_description(character)
        ready = pooled_keyframe(preset.pk, character, aspect)
    if ready:
        return ready, 0

    path = generate_keyframe(preset, character, aspect=aspect)
    price = hero_frame_credits(preset, character)
    with transaction.atomic():
        # Сначала кадр в запас, потом списание: если эту же пару дорисовал соседний запрос (второе
        # нажатие, обрыв связи), его кадр и берём — за одно и то же второй раз не платят. Не хватило
        # кредитов — вместе со списанием отменяется и запись.
        frame, created = CartoonKeyframe.objects.get_or_create(
            preset=preset, character=character, aspect_ratio=aspect, defaults={"image": path})
        if not created and frame.image:
            return frame.image, 0
        if not created:
            CartoonKeyframe.objects.filter(pk=frame.pk).update(image=path)
        if user is not None:
            charge(user, price, "cartoon_keyframe",
                   meta={"preset": preset.pk, "character": character.pk},
                   respect_reserves=True)
    return path, price
