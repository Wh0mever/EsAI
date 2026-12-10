# -*- coding: utf-8 -*-
"""Причины неудач для «Истории действий»: живые тексты ошибок с прода (10.12.2026).

Номера запросов сокращены. Главное — фото реального человека (спор с клиенткой
10.12) и наш собственный счёт у провайдера: «Insufficient credits» OpenRouter не
должен читаться человеком как «у вас не хватило кредитов».
"""
from django.test import SimpleTestCase

from plans import history_errors as he

SAMPLES = [
    ('video submit http 400: {"error":{"message":"HTTP 400: The request failed because the input image '
     "'content[1]' may contain real person. To use a face, generate it with bytedance-seed/seedream-5-5",
     he.REAL_PERSON),
    ('{"error":{"message":"HTTP 400: {\\"error\\":{\\"code\\":\\"InputImageSensitiveContentDetected.'
     'PrivacyInformation\\",\\"message\\":\\"The request failed because the input image', he.REAL_PERSON),
    ("Модель не принимает фото реальных людей. Используйте рисунок, аватар, мультяшного героя", he.REAL_PERSON),
    ("Запрос содержит имена реальных людей, что не допускается.", he.REAL_PERSON),
    ("The request failed because the output video may be related to copyright restrictions. Request id: 0217",
     he.COPYRIGHT),
    ('/v1/music: http 400: {"detail":{"type":"invalid_request","code":"bad_request","message":"Your prompt '
     'appears to have violated our Terms of Service.","data":{"reason":"copyrighted_material_detected"',
     he.COPYRIGHT),
    ('http 400: {"error":{"message":"HTTP 400: {\\"error\\":{\\"code\\":\\"InputTextSensitiveContentDetected'
     '\\",\\"message\\":\\"The request failed because the input text may contain sensitive information',
     he.SENSITIVE),
    ("Запрос содержит насилие и травмы.", he.SENSITIVE),
    ("отклонено модерацией", he.MODERATION),
    ("Запрос слишком короткий, не содержит описания сцены.", he.BAD_PROMPT),
    # Своя сцена (cartoon.tasks/views): отказ модели по описанию и наш сбой — с пометками.
    ("описание отклонено: Такую сцену снять нельзя", he.SENSITIVE),
    ("описание отклонено: Нельзя снимать реальных публичных людей", he.REAL_PERSON),
    ('сбой сервиса при разборе описания: сцена по описанию: http 402: {"error":{"message":"Insufficient '
     'credits. Add more using https://openrouter.ai/settings/credits","code":402}}', he.SERVICE),
    ("сбой сервиса при разборе описания: сцена по описанию: модель ответила не JSON", he.SERVICE),
    ("сбой сервиса при разборе описания: сцена по описанию: http 429: rate limit", he.BUSY),
    ("сцена по описанию: модель ответила не JSON", he.SERVICE),
    ("task failed with status: FAIL, message: create gen_video task, failed. ret:1201,msg:prompt: size must "
     "be between 0 and 2500", he.PROMPT_TOO_LONG),
    ("One or more parameters specified in the request are not valid: captions are not enough or empty.",
     he.BAD_PARAMS),
    ('{"error":{"message":"No provider for black-forest-labs/flux.2-max supports the requested parameter(s): '
     'aspect_ratio \\"4:5\\"', he.BAD_PARAMS),
    ('/v1/music: http 429: {"detail":{"type":"rate_limit_error","code":"system_busy","message":"The system is '
     'experiencing heavy traffic.', he.BUSY),
    ("не хватило кредитов к моменту готовности", he.NO_CREDITS),
    ('chat/video: http 402: {"error":{"message":"Insufficient credits. Add more using '
     'https://openrouter.ai/settings/credits","code":402', he.SERVICE),
    ('video submit http 402: {"error":{"message":"This request would exceed your available credits given your '
     'current in-flight requests.', he.SERVICE),
    ('/v1/text-to-speech/x: http 401: {"detail":{"type":"payment_required","code":"payment_issue"', he.SERVICE),
    ("HTTPSConnectionPool(host='api.elevenlabs.io', port=443): Max retries exceeded with url: /v1/text-to-speech",
     he.SERVICE),
    ("Сервис генерации временно недоступен — мы уже знаем и чиним. Кредиты не списаны", he.SERVICE),
    ("Видео не получилось — попробуйте ещё раз", he.PROVIDER_FAILED),
    ("провайдер вернул failed", he.PROVIDER_FAILED),
    ("отменено пользователем (провайдер мог успеть взять деньги)", he.CANCELLED),
    ("отменено человеком в очереди поставщика", he.CANCELLED),
    ("отменено у поставщика", he.PROVIDER_FAILED),
    # Кадр и герой мультстудии (cartoon.journal) — сырой ответ Gemini и наши тексты.
    ("Gemini blocked this request through content moderation (block_reason: PROHIBITED_CONTENT)",
     he.MODERATION),
    ('keyframe http 200: {"block_reason": "SAFETY"}', he.SENSITIVE),
    ("insufficient_tokens", he.NO_CREDITS),
    ("Не хватило кредитов на кадр — пополните баланс и снимите сцену снова", he.NO_CREDITS),
    ("цена недоступна: Цена этой модели сейчас недоступна", he.SERVICE),
    ("сбой сервиса: кадр нарисован, но не сохранился: disk full", he.SERVICE),
    ('сбой сервиса: кадр нарисован, но не сохранился: duplicate key value violates unique constraint "k"',
     he.SERVICE),
    ('video submit http 400: {"error":{"message":"HTTP 400: {\\"error\\":{\\"code\\":\\"InvalidParameter'
     '\\",\\"message\\":\\"The parameter `content[1].image_url` specified', he.BAD_IMAGE),
    ("У мультфильма не выбран персонаж", he.NO_CHARACTER),
    # Ревью 11.12: голые числа — не HTTP-коды, «запрещён» доступа — не «запрещённое содержание».
    ("keyframe http 403: Доступ запрещён", he.SERVICE),
    ('keyframe http 400: {"error":{"message":"prompt must be at most 500 characters"}}', he.PROMPT_TOO_LONG),
    ("task failed: id=gen-402-abc", he.PROVIDER_FAILED),
    ('{"detail":{"status":"quota_exceeded","message":"This request exceeds your quota of 10000."}}', he.SERVICE),
    ("This request requires more credits, or fewer max_tokens.", he.SERVICE),
    ("User is locked. Reason: Exhausted balance. Top up your balance at fal.ai", he.SERVICE),
    ('keyframe http 403: {"error":{"message":"Key limit exceeded (total limit)","code":403}}', he.SERVICE),
    ("генерация не удалась у поставщика", he.PROVIDER_FAILED),
    ("keyframe: в ответе нет изображения", he.PROVIDER_FAILED),
    ("Gemini could not generate an image (STOP)", he.PROVIDER_FAILED),
    # Ревью 11.12: то, что ai.provider_errors уже узнаёт, а лента не узнавала.
    ("The image may contain real people", he.REAL_PERSON),
    ("No faces allowed in input image", he.REAL_PERSON),
    ("prohibited content detected", he.SENSITIVE),
    ("failed to download image url", he.BAD_IMAGE),
    ("ZodError: duration must be 5 or 10", he.BAD_PARAMS),
    # …и не путает лишнего.
    ("interface error on surface", he.OTHER),
    ("The request took too long to process", he.OTHER),
    ("Неизвестная ошибка сервера", he.OTHER),
    ("", he.OTHER),
    ("что-то совсем новое", he.OTHER),
]


class ErrorCodeTests(SimpleTestCase):
    def test_live_errors(self):
        for text, want in SAMPLES:
            with self.subTest(text=text[:60]):
                self.assertEqual(he.error_code(text), want)

    def test_lost_is_not_delivered_unless_the_reason_is_clear(self):
        # Явный отказ модели остаётся отказом модели (ревью 11.12: 68 строк мультстудии за 60 дней).
        self.assertEqual(he.error_code("провайдер вернул failed", lost=True), he.PROVIDER_FAILED)
        self.assertEqual(he.error_code("ролик снят, но не выдан: boom", lost=True), he.NOT_DELIVERED)
        self.assertEqual(he.error_code("сцену удалили или прервали до выдачи ролика: x.mp4", lost=True),
                         he.NOT_DELIVERED)
        self.assertEqual(he.error_code('{"error":{"message":"Internal Server Error","code":500}}', lost=True),
                         he.NOT_DELIVERED)
        self.assertEqual(he.error_code("", lost=True), he.NOT_DELIVERED)
        self.assertEqual(he.error_code("не хватило кредитов к моменту готовности", lost=True), he.NO_CREDITS)
        self.assertEqual(he.error_code("may contain real person", lost=True), he.REAL_PERSON)

    def test_every_code_is_known(self):
        for text, want in SAMPLES:
            self.assertIn(he.error_code(text), he.CODES)
