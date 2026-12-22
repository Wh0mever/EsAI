# -*- coding: utf-8 -*-
"""Герой гостя (ТЗ Fara 22.12.2026): загрузка без регистрации и тот же герой после входа.

- гость загружает фото, видит его в своём списке и ни в чьём больше;
- любой вход (код, Google/Telegram, Mini App) отдаёт героя в аккаунт тем же номером;
- за гостя моделям не платим, лимиты возвращают прежнее окно входа;
- фото гостя не попадает в общую библиотеку и не лежит вечно.
"""
import hashlib
import io
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import OperationalError, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient, APIRequestFactory

from ai.models import GPTModels
from cartoon import guest_heroes, voiceover
from cartoon.models import CartoonCharacter, CartoonKeyframe, CartoonPreset, CartoonProject
from cartoon.services import ensure_description, looks_like_file_name

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                      "LOCATION": "studio-guest-hero-tests"}}
PHONE = "3b9f0c1e-7a52-4d3e-9a40-1f2e3d4c5b6a"
OTHER = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
HEROES = "/api/cartoon/characters/"


def picture(size=(640, 800), fmt="JPEG", mode="RGB", color=(200, 120, 40)):
    out = io.BytesIO()
    Image.new(mode, size, color).save(out, fmt)
    return out.getvalue()


class _Base(TestCase):
    """Свой каталог файлов и свой кэш: проект и соседние тесты не задеваем."""

    def setUp(self):
        cache.clear()
        media = tempfile.mkdtemp(prefix="esai-guest-hero-")
        self.addCleanup(shutil.rmtree, media, True)
        settings_ = override_settings(MEDIA_ROOT=media)
        settings_.enable()
        self.addCleanup(settings_.disable)
        # Сколько места на диске у того, кто гоняет тесты, — не их дело. Порог проверяет отдельный тест.
        disk = patch("cartoon.guest_heroes.shutil.disk_usage")
        disk.start().return_value.free = 100 * 1024 ** 3
        self.addCleanup(disk.stop)
        # Любой запрос к модели в этих тестах — ошибка, если тест не разрешил его сам.
        paid = patch("cartoon.services.describe_character", side_effect=AssertionError("платный запрос"))
        self.describe = paid.start()
        self.addCleanup(paid.stop)
        self.library = CartoonCharacter.objects.create(
            name="Кот", name_en="Cat", image="cartoon/characters/cat.jpg", is_public=True)

    def browser(self, key=PHONE, user=None, ip="10.0.0.1"):
        client = APIClient(HTTP_X_DEVICE_KEY=key, REMOTE_ADDR=ip) if key else APIClient(REMOTE_ADDR=ip)
        if user:
            client.force_authenticate(user)
        return client

    def person(self, email="mother@example.com", balance=0):
        user = get_user_model().objects.create_user(email=email, password="x-12345678")
        user.token_balance = balance
        user.save(update_fields=["token_balance"])
        return user

    def upload(self, client=None, blob=None, name="Айбек", filename="a.jpg", lang="ru"):
        file = SimpleUploadedFile(filename, blob if blob is not None else picture(), content_type="image/jpeg")
        return (client or self.browser()).post(f"{HEROES}?lang={lang}", {"image": file, "name": name},
                                               format="multipart")

    def mine(self, client):
        r = client.get(HEROES)
        self.assertEqual(r.status_code, 200)
        return [c["id"] for c in r.data if c["is_mine"]]

    def presets(self, n=1):
        model = GPTModels.objects.create(name="m", openrouter_id="test/m", max_tokens=10, markup_coefficient=4)
        return [CartoonPreset.objects.create(slug=f"s{i}", title=f"С{i}", is_active=True, scene_prompt="x",
                                             image_model=model, video_model=model) for i in range(n)]


@override_settings(CACHES=CACHES)
class GuestUploadTests(_Base):
    def test_guest_uploads_without_sign_in_and_sees_the_hero(self):
        r = self.upload()
        self.assertEqual(r.status_code, 201, r.data)
        self.assertTrue(r.data["is_mine"])
        self.assertEqual((r.data["name"], r.data["source"]), ("Айбек", "upload"))
        hero = CartoonCharacter.objects.get(pk=r.data["id"])
        self.assertIsNone(hero.user_id)
        self.assertFalse(hero.is_public)
        self.assertEqual(self.mine(self.browser()), [hero.pk])
        # Моделям фото гостя не показываем: описание составится после входа.
        self.assertEqual(hero.description, "")
        self.describe.assert_not_called()

    def test_description_sent_by_a_guest_is_ignored(self):
        """Описание героя идёт в платные запросы: чужой текст без входа туда не пускаем."""
        file = SimpleUploadedFile("a.jpg", picture(), content_type="image/jpeg")
        r = self.browser().post(HEROES, {"image": file, "name": "Айбек", "description": "draw something else"},
                                format="multipart")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(CartoonCharacter.objects.get(pk=r.data["id"]).description, "")

    def test_browser_key_is_not_stored(self):
        self.upload()
        key = CartoonCharacter.objects.get(user__isnull=True, is_public=False).guest_key
        self.assertEqual(len(key), 64)
        self.assertNotIn(PHONE, key)
        self.assertNotEqual(key, hashlib.sha256(PHONE.encode()).hexdigest())

    def test_nobody_else_sees_or_uses_the_photo(self):
        hero = self.upload().data["id"]
        preset, = self.presets()
        stranger = self.person("stranger@example.com", balance=1000)
        # Не вошёл — «войдите»: его герой мог уже перейти в аккаунт в соседней вкладке. Вошёл — просто нет.
        for client, try_code, delete_code in ((self.browser(OTHER), 403, 401), (self.browser(key=""), 403, 401),
                                              (self.browser(OTHER, user=stranger), 400, 404)):
            self.assertEqual(self.mine(client), [])
            tried = client.post(f"/api/cartoon/presets/{preset.pk}/try-on/", {"character_id": hero}, format="json")
            self.assertEqual(tried.status_code, try_code, tried.data)
            self.assertEqual(tried.data.get("reason"), "hero_gone" if try_code == 403 else None)
            self.assertEqual(client.get(f"/api/cartoon/previews/?character_id={hero}").data, {})
            self.assertEqual(client.delete(f"{HEROES}{hero}/").status_code, delete_code)
        self.assertTrue(CartoonCharacter.objects.filter(pk=hero).exists())

    def test_try_on_without_a_hero_does_not_ask_to_sign_in(self):
        preset, = self.presets()
        r = self.browser().post(f"/api/cartoon/presets/{preset.pk}/try-on/", {}, format="json")
        self.assertEqual((r.status_code, r.data), (400, {"detail": "Сначала выберите героя"}))

    def test_list_of_heroes_is_never_cached(self):
        self.upload()
        self.assertEqual(self.browser().get(HEROES)["Cache-Control"], "private, no-store")

    def test_guest_still_needs_sign_in_to_try_the_hero_on(self):
        """Примерка гостя на проде выключена — работает прежнее окно входа (п. 5 задачи)."""
        hero = self.upload().data["id"]
        preset, = self.presets()
        with override_settings(STUDIO_GUEST_TRYON_DAILY_CAP=0):
            r = self.browser().post(f"/api/cartoon/presets/{preset.pk}/try-on/", {"character_id": hero},
                                    format="json")
        self.assertEqual(r.status_code, 403)
        self.assertTrue(r.data["need_auth"])

    def test_drawing_a_hero_still_needs_sign_in(self):
        r = self.browser().post(f"{HEROES}generate/", {"prompt": "кот"}, format="json")
        self.assertEqual(r.status_code, 401)

    def test_guest_removes_own_hero_with_its_photo(self):
        hero = CartoonCharacter.objects.get(pk=self.upload().data["id"])
        files = [hero.image.name, hero.image_thumb.name]
        self.assertTrue(all(default_storage.exists(f) for f in files), files)
        self.assertEqual(self.browser().delete(f"{HEROES}{self.library.pk}/").status_code, 401)
        self.assertTrue(CartoonCharacter.objects.filter(pk=self.library.pk).exists())
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.browser().delete(f"{HEROES}{hero.pk}/").status_code, 204)
        self.assertFalse(CartoonCharacter.objects.filter(pk=hero.pk).exists())
        self.assertFalse(any(default_storage.exists(f) for f in files), files)

    def test_signed_in_upload_works_as_before(self):
        user = self.person()
        self.describe.side_effect = None
        self.describe.return_value = {"description": "a boy", "name": "Мальчик"}
        r = self.upload(self.browser(user=user), name="IMG_2024")
        self.assertEqual(r.status_code, 201, r.data)
        hero = CartoonCharacter.objects.get(pk=r.data["id"])
        self.assertEqual((hero.user_id, hero.guest_key, hero.name, hero.description),
                         (user.pk, "", "Мальчик", "a boy"))


@override_settings(CACHES=CACHES)
class ExpiredSessionTests(_Base):
    """Вошедший с истёкшим токеном для сервера — гость, но cookie с ключом браузера у него есть."""

    def tab(self):
        client = APIClient(REMOTE_ADDR="10.0.0.1")
        client.cookies["esai_device_key"] = PHONE
        return client

    def test_upload_asks_to_renew_the_session(self):
        r = self.upload(self.tab())
        self.assertEqual((r.status_code, r.data["need_auth"]), (401, True))
        self.assertFalse(CartoonCharacter.objects.filter(is_public=False).exists())

    def test_delete_asks_to_renew_the_session(self):
        hero = CartoonCharacter.objects.create(name="Свой", image="x.jpg", user=self.person())
        self.assertEqual(self.tab().delete(f"{HEROES}{hero.pk}/").status_code, 401)
        self.assertTrue(CartoonCharacter.objects.filter(pk=hero.pk).exists())


@override_settings(CACHES=CACHES)
class RefusedBodyTests(_Base):
    """Отказ до чтения файла дочитывает тело: иначе вместо него nginx отдаёт 502."""

    def raw(self, **headers):
        file = SimpleUploadedFile("a.jpg", b"x" * (3 * 1024 * 1024), content_type="image/jpeg")
        return APIRequestFactory().post(HEROES, {"image": file}, format="multipart", REMOTE_ADDR="10.0.0.1",
                                        **headers)

    def view(self, request):
        from cartoon.views import CharactersView

        with transaction.atomic():
            return CharactersView.as_view()(request)

    @override_settings(STUDIO_GUEST_HERO_DAILY_CAP=0)
    def test_every_refusal_reads_the_body(self):
        for headers, code in (({}, 401), ({"HTTP_X_DEVICE_KEY": PHONE}, 403)):
            request = self.raw(**headers)
            self.assertEqual(self.view(request).status_code, code)
            self.assertEqual(request.read(), b"")
        # Проверка не пустая: без дочитывания файл так и остался бы в сокете.
        with patch("merge.views.drain_body"):
            request = self.raw()
            self.assertEqual(self.view(request).status_code, 401)
        self.assertGreater(len(request.read()), 3 * 1024 * 1024)


@override_settings(CACHES=CACHES)
class PictureTests(_Base):
    def test_not_a_picture_is_refused_with_a_code(self):
        for blob in (b"<script>alert(1)</script>", b"", picture()[:300]):
            r = self.upload(blob=blob, filename="a.svg")
            self.assertEqual(r.status_code, 400)
        r = self.upload(blob=b"<svg onload=alert(1)>")
        self.assertEqual(r.data["error_code"], "bad_image")
        self.assertIn("HEIC", r.data["detail"])
        self.assertFalse(CartoonCharacter.objects.filter(is_public=False).exists())

    def test_heavy_and_huge_pictures_are_refused(self):
        with patch("cartoon.views.CHARACTER_UPLOAD_MAX_BYTES", 1000):
            r = self.upload()
        self.assertEqual((r.status_code, r.data["error_code"]), (400, "file_too_large"))
        with patch.dict("cartoon.views.CHARACTER_PIXELS", {"JPEG": 1000}):
            r = self.upload()
        self.assertEqual((r.status_code, r.data["error_code"]), (400, "too_many_pixels"))

    def test_big_pictures_accepted_before_are_still_accepted(self):
        """Снимок телефона на 50 Мп и картинка нейросети 4096×4096 больше общих потолков загрузки."""
        for size, fmt in (((8192, 6144), "JPEG"), ((4096, 4096), "PNG")):
            r = self.upload(blob=picture(size, fmt), filename=f"a.{fmt.lower()}")
            self.assertEqual(r.status_code, 201, (size, fmt, r.data))
            with CartoonCharacter.objects.get(pk=r.data["id"]).image.open("rb") as fh:
                self.assertEqual(max(Image.open(fh).size), 2048)

    def test_big_progressive_photo_is_refused(self):
        """Такой JPEG декодер держит в памяти целиком — до 300 МБ на снимок в 50 Мп."""
        out = io.BytesIO()
        Image.new("RGB", (6000, 5000)).save(out, "JPEG", progressive=True)
        r = self.upload(blob=out.getvalue())
        self.assertEqual((r.status_code, r.data["error_code"]), (400, "too_many_pixels"))

    def test_iphone_photo_opens(self):
        import pillow_heif

        out = io.BytesIO()
        pillow_heif.from_pillow(Image.new("RGB", (400, 300), (10, 200, 30))).save(out)
        r = self.upload(blob=out.getvalue(), filename="IMG_1.HEIC")
        self.assertEqual(r.status_code, 201, r.data)
        with CartoonCharacter.objects.get(pk=r.data["id"]).image.open("rb") as fh:
            self.assertEqual(Image.open(fh).format, "JPEG")

    def test_transparent_background_becomes_white(self):
        r = self.upload(blob=picture(fmt="PNG", mode="RGBA", color=(0, 0, 0, 0)), filename="a.png")
        self.assertEqual(r.status_code, 201, r.data)
        hero = CartoonCharacter.objects.get(pk=r.data["id"])
        self.assertTrue(hero.image.name.endswith(".jpg"))
        with hero.image.open("rb") as fh:
            img = Image.open(fh)
            self.assertEqual((img.format, img.mode, img.size), ("JPEG", "RGB", (640, 800)))
            self.assertEqual(img.getpixel((5, 5)), (255, 255, 255))

    def test_file_addresses_cannot_be_guessed(self):
        """Файлы открыты по прямой ссылке: номер героя в имени выдал бы все фото подряд."""
        hero = CartoonCharacter.objects.get(pk=self.upload().data["id"])
        for name in (hero.image.name, hero.image_thumb.name):
            self.assertRegex(name.rsplit("/", 1)[1], r"^[0-9a-f]{32}\.jpg$")

    def test_file_name_is_shown_as_my_character(self):
        for lang, title in (("ru", "Мой персонаж"), ("en", "My character"), ("kg", "Менин каарманым")):
            r = self.upload(name="Screenshot_2026-12-22-10-10-10-123_com.instagram.android", lang=lang)
            self.assertEqual(r.data["name"], title)
        # В базе имя прежнее: по нему видно, что героя надо назвать по картинке.
        self.assertTrue(CartoonCharacter.objects.get(pk=r.data["id"]).name.startswith("Screenshot"))
        self.assertEqual(self.upload(name="Фото Айбека").data["name"], "Фото Айбека")

    def test_odd_names_do_not_break_the_upload(self):
        self.assertEqual(self.upload(name="Ай\x00бек\n").data["name"], "Ай бек")
        self.assertEqual(self.upload(name="   ").data["name"], "Мой персонаж")
        self.assertEqual(len(self.upload(name="я" * 500).data["name"]), 120)


@override_settings(CACHES=CACHES)
class SignInKeepsTheHeroTests(_Base):
    """«Загруженный гостем персонаж обязательно должен сохраняться при авторизации»."""

    def check_moved(self, hero, user):
        row = CartoonCharacter.objects.get(pk=hero)
        self.assertEqual((row.user_id, row.guest_key, row.is_public), (user.pk, "", False))
        # Человек видит героя с любого устройства, а браузер без входа — уже нет.
        self.assertEqual(self.mine(self.browser(OTHER, user=user)), [hero])
        self.assertEqual(self.mine(self.browser()), [])

    @override_settings(TEST_LOGIN_EMAIL="", TEST_LOGIN_CODE="")
    def test_code_from_the_letter(self):
        hero = self.upload().data["id"]
        cache.set("email_code:new@example.com", "482915", 600)
        r = self.browser().post("/api/users/signin/confirm/", {"email": "new@example.com", "code": "482915"},
                                format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.check_moved(hero, get_user_model().objects.get(email="new@example.com"))

    @override_settings(TEST_LOGIN_EMAIL="", TEST_LOGIN_CODE="")
    def test_wrong_code_moves_nothing(self):
        hero = self.upload().data["id"]
        cache.set("email_code:new@example.com", "482915", 600)
        r = self.browser().post("/api/users/signin/confirm/", {"email": "new@example.com", "code": "111111"},
                                format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.mine(self.browser()), [hero])

    def test_google_and_telegram_return_with_a_cookie_only(self):
        hero = self.upload().data["id"]
        user = self.person()
        self.client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
        self.client.cookies["esai_device_key"] = PHONE
        r = self.client.get("/api/users/auth/complete/")
        self.assertEqual(r.status_code, 302)
        self.check_moved(hero, user)

    def test_mini_app(self):
        hero = self.upload().data["id"]
        user = self.person()
        with patch("botapi.views.verify_webapp_init_data", return_value={"id": 5, "_hash": "h"}), \
                patch("botapi.views.authenticate_telegram_user", return_value=(user, False)):
            r = self.browser().post("/api/users/auth/telegram/webapp/", {"init_data": "x"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.check_moved(hero, user)

    def test_studio_picks_the_hero_up_if_the_sign_in_did_not(self):
        hero = self.upload().data["id"]
        user = self.person()
        self.assertEqual(self.mine(self.browser(user=user)), [hero])
        self.check_moved(hero, user)

    def test_any_studio_action_after_sign_in_finds_the_hero(self):
        """Запрос студии может обогнать тот, что забирает героев: отказа быть не должно."""
        preset, = self.presets()
        for path, body, code in (
                ("/api/cartoon/projects/import/", {"draft_id": "d1", "scenes": [{"preset_id": preset.pk}]}, 201),
                ("/api/cartoon/projects/", {}, 201),
                (f"/api/cartoon/presets/{preset.pk}/try-on/", {}, 402)):
            hero = self.upload().data["id"]
            user = self.person(f"{len(path)}@example.com")
            r = self.browser(user=user).post(path, {**body, "character_id": hero}, format="json")
            self.assertEqual(r.status_code, code, r.data)
            self.assertEqual(CartoonCharacter.objects.get(pk=hero).user_id, user.pk)
        self.assertEqual(CartoonProject.objects.exclude(character=None).count(), 2)

    def test_hero_taken_by_a_neighbour_request_is_found(self):
        """Список героев и примерка идут рядом: героя забрал один запрос, второй обязан его увидеть."""
        hero = self.upload().data["id"]
        user = self.person()

        def neighbour_was_first(who, request):
            CartoonCharacter.objects.filter(pk=hero).update(user=user, guest_key="")
            return 0

        with patch("cartoon.guest_heroes.claim", side_effect=neighbour_was_first):
            r = self.browser(user=user).post("/api/cartoon/projects/", {"character_id": hero}, format="json")
        self.assertEqual(r.status_code, 201, r.data)

    def test_welcome_window_does_not_ask_for_the_photo_again(self):
        """Загрузил героя гостем, а зарегистрировался с главной: окно знает, что герой уже есть."""
        self.assertNotIn("own_hero", self.browser().get("/api/cartoon/start/").data)
        self.upload()
        user = self.person()
        client = self.browser(user=user)
        # Обычно героя отдаёт сам вход, а если он осёкся — этот запрос.
        self.assertIs(client.get("/api/cartoon/start/").data["own_hero"], True)
        self.assertIs(self.browser(OTHER, user=self.person("new@example.com")).get(
            "/api/cartoon/start/").data["own_hero"], False)

    def test_second_account_does_not_take_the_hero_away(self):
        hero = self.upload().data["id"]
        first, second = self.person(), self.person("second@example.com")
        self.assertEqual(self.mine(self.browser(user=first)), [hero])
        self.assertEqual(self.mine(self.browser(user=second)), [])
        self.assertEqual(self.mine(self.browser(user=first)), [hero])

    def test_claim_never_touches_the_library_or_strangers(self):
        """guest_key="" стоит у всех прочих героев: браузер без ключа не должен их забрать."""
        theirs = CartoonCharacter.objects.create(name="Чужой", image="x.jpg", user=self.person("t@example.com"))
        foreign = self.upload(self.browser(OTHER)).data["id"]
        user = self.person()
        for key in ("", "short", " " * 40):
            self.mine(self.browser(key, user=user))
        self.assertFalse(CartoonCharacter.objects.filter(user=user).exists())
        self.library.refresh_from_db()
        self.assertIsNone(self.library.user_id)
        self.assertNotEqual(CartoonCharacter.objects.get(pk=theirs.pk).user_id, user.pk)
        self.assertIsNone(CartoonCharacter.objects.get(pk=foreign).user_id)

    def test_key_of_the_bot_is_not_a_browser(self):
        """Бот подставляет вместо ключа «tg:<номер>»: он короткий и угадывается."""
        user, bot = self.person(), "tg:1234567890"
        self.assertEqual(self.mine(self.browser(bot, user=user)), [])
        self.assertEqual(self.upload(self.browser(bot)).data["reason"], "no_device")
        self.assertEqual(self.browser(bot).delete(f"{HEROES}{self.library.pk}/").status_code, 401)
        self.assertTrue(CartoonCharacter.objects.filter(pk=self.library.pk, user=None).exists())
        self.assertFalse(CartoonCharacter.objects.exclude(guest_key="").exists())

    def test_database_error_does_not_spoil_the_whole_sign_in(self):
        """Вход — одна транзакция: ошибка внутри неё без своей точки сохранения сломала бы и всё после."""
        self.upload()
        user = self.person()
        request = APIRequestFactory().get("/", HTTP_X_DEVICE_KEY=PHONE)
        with transaction.atomic():
            with patch("django.db.models.sql.compiler.SQLUpdateCompiler.execute_sql",
                       side_effect=OperationalError("lock timeout")), \
                    self.assertLogs("cartoon.guest_heroes", "ERROR"):
                self.assertEqual(guest_heroes.claim(user, request), 0)
            self.assertTrue(get_user_model().objects.filter(pk=user.pk).exists())
        self.assertEqual(guest_heroes.claim(user, request), 1)

    @override_settings(TEST_LOGIN_EMAIL="", TEST_LOGIN_CODE="")
    def test_failure_to_move_does_not_break_the_sign_in(self):
        self.upload()
        cache.set("email_code:new@example.com", "482915", 600)
        with patch("cartoon.guest_heroes.CartoonCharacter.objects.filter", side_effect=RuntimeError("база")), \
                self.assertLogs("cartoon.guest_heroes", "ERROR"):
            r = self.browser().post("/api/users/signin/confirm/",
                                    {"email": "new@example.com", "code": "482915"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        # И не теряет героя: студия заберёт его следующим запросом.
        user = get_user_model().objects.get(email="new@example.com")
        self.assertEqual(len(self.mine(self.browser(user=user))), 1)


@override_settings(CACHES=CACHES)
class FirstTryOnTests(_Base):
    """Героя гостя описывает первая примерка после входа (у вошедшего — сама загрузка)."""

    def test_parallel_try_on_keeps_the_frame_already_paid_for(self):
        hero = CartoonCharacter.objects.get(pk=self.upload().data["id"])
        preset, = self.presets()

        def first_try_on_finished(_hero):
            """Пока вторая примерка спрашивала модель, первая описала героя и нарисовала кадр."""
            CartoonCharacter.objects.filter(pk=hero.pk).update(description="a man in a blue coat", name="Азамат")
            CartoonKeyframe.objects.create(preset=preset, character=hero, image="cartoon/keyframes/paid.png")
            return {"description": "someone else", "name": "Другой"}

        self.describe.side_effect = first_try_on_finished
        ensure_description(hero)
        self.assertEqual((hero.description, hero.name), ("a man in a blue coat", "Азамат"))
        self.assertTrue(CartoonKeyframe.objects.filter(character=hero, image="cartoon/keyframes/paid.png").exists())
        hero.refresh_from_db()
        self.assertEqual((hero.description, hero.name), ("a man in a blue coat", "Азамат"))

    def try_on(self, user, preset, hero):
        return self.browser(user=user).post(f"/api/cartoon/presets/{preset.pk}/try-on/", {"character_id": hero},
                                            format="json")

    def paid_frame(self, hero, preset, **fields):
        """Соседний запрос дорисовал этот же кадр и списал за него."""
        CartoonCharacter.objects.filter(pk=hero).update(**fields)
        CartoonKeyframe.objects.create(preset=preset, character_id=hero, image="cartoon/keyframes/paid.png")

    def test_second_press_takes_the_frame_the_first_one_drew(self):
        """Не дождался первой примерки, обновил страницу и нажал ещё раз."""
        hero = self.upload().data["id"]
        user = self.person(balance=100)
        preset, = self.presets()

        def first_try_on_finished(_hero):
            self.paid_frame(hero, preset, description="a man in a blue coat")
            return {"description": "someone else"}

        self.describe.side_effect = first_try_on_finished
        with patch("cartoon.services.generate_keyframe", side_effect=AssertionError("второй платный кадр")):
            r = self.try_on(user, preset, hero)
        self.assertEqual((r.status_code, r.data["charged"]), (200, 0), r.data)
        self.assertIn("paid.png", r.data["image"])
        user.refresh_from_db()
        self.assertEqual(user.token_balance, 100)

    def test_frame_drawn_twice_is_paid_once(self):
        """У героя уже есть описание: оба запроса рисуют сразу, платит только первый."""
        hero = self.upload().data["id"]
        user = self.person(balance=100)
        preset, = self.presets()
        CartoonCharacter.objects.filter(pk=hero).update(description="a man in a blue coat")

        def neighbour_was_faster(*_args, **_kwargs):
            self.paid_frame(hero, preset)
            return "cartoon/keyframes/second.png"

        with patch("cartoon.services.generate_keyframe", side_effect=neighbour_was_faster):
            r = self.try_on(user, preset, hero)
        self.assertEqual((r.status_code, r.data["charged"]), (200, 0), r.data)
        self.assertIn("paid.png", r.data["image"])
        user.refresh_from_db()
        self.assertEqual(user.token_balance, 100)

    def test_one_failed_description_does_not_cost_a_paid_frame(self):
        """До первого платного кадра героя пробуют описать дважды — как при загрузке вошедшим."""
        hero = self.upload().data["id"]
        user = self.person(balance=100)
        first, second = self.presets(2)
        self.describe.side_effect = [RuntimeError("429"), {"description": "a man in a blue coat"}]
        reply = Mock(status_code=200, json=lambda: {"data": [{"b64_json": "aGk=", "media_type": "image/png"}]})
        with patch("cartoon.services.requests.post", return_value=reply) as draw:
            answers = [self.try_on(user, preset, hero) for preset in (first, second, first)]
        self.assertEqual([r.status_code for r in answers], [200, 200, 200])
        self.assertEqual(answers[2].data["charged"], 0, "за первый кадр взяли второй раз")
        self.assertEqual(draw.call_count, 2)
        self.assertIn("a man in a blue coat", draw.call_args_list[0].kwargs["json"]["prompt"])

    def test_credits_gone_while_drawing_no_free_frame(self):
        """Пока рисовали, кредиты ушли на другое: ни списания, ни бесплатного кадра в запасе."""
        hero = self.upload().data["id"]
        user = self.person(balance=100)
        preset, = self.presets()
        self.describe.side_effect = None
        self.describe.return_value = {"description": "a man in a blue coat"}

        def spent_elsewhere(*_args, **_kwargs):
            get_user_model().objects.filter(pk=user.pk).update(token_balance=1)
            return "cartoon/keyframes/unpaid.png"

        with patch("cartoon.services.generate_keyframe", side_effect=spent_elsewhere):
            r = self.try_on(user, preset, hero)
        self.assertNotEqual(r.status_code, 200, r.data)
        self.assertFalse(CartoonKeyframe.objects.filter(character_id=hero).exists())
        user.refresh_from_db()
        self.assertEqual(user.token_balance, 1)

    def test_empty_frame_in_the_pool_is_filled(self):
        """Пустая запись о кадре: рисуем один раз, а не при каждом нажатии."""
        hero = self.upload().data["id"]
        user = self.person(balance=100)
        preset, = self.presets()
        self.describe.side_effect = None
        self.describe.return_value = {}
        CartoonKeyframe.objects.create(preset=preset, character_id=hero, image="")
        with patch("cartoon.services.generate_keyframe", return_value="cartoon/keyframes/one.png") as draw:
            first, second = self.try_on(user, preset, hero), self.try_on(user, preset, hero)
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual(second.data["charged"], 0)
        self.assertEqual(draw.call_count, 1)

    def test_one_try_on_is_paid_once(self):
        hero = self.upload().data["id"]
        user = self.person(balance=100)
        preset, = self.presets()
        self.describe.side_effect = None
        self.describe.return_value = {"description": "a man in a blue coat"}
        with patch("cartoon.services.generate_keyframe", return_value="cartoon/keyframes/one.png") as draw:
            first, second = self.try_on(user, preset, hero), self.try_on(user, preset, hero)
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertGreater(first.data["charged"], 0)
        self.assertEqual(second.data["charged"], 0)
        self.assertEqual((draw.call_count, self.describe.call_count), (1, 1))
        user.refresh_from_db()
        self.assertEqual(user.token_balance, 100 - first.data["charged"])

    def test_voice_before_the_first_frame_knows_who_the_hero_is(self):
        """«Озвучить весь мультфильм» можно и до съёмки: голос девочке — женский при любом номере."""
        voices = [{"id": "m1", "name": "Георгий", "gender": "male"}, {"id": "f1", "name": "Лаура", "gender": "female"}]
        user = self.person()
        preset, = self.presets()
        self.describe.side_effect = None
        self.describe.return_value = {"description": "a little girl in a pink hat", "name": "Айгуль"}
        for _ in range(2):  # два героя подряд — чётный и нечётный номер
            hero = CartoonCharacter.objects.get(pk=self.upload(
                name="Screenshot_2026-12-22-14-05-11-123_com.instagram.android").data["id"])
            project = CartoonProject.objects.create(user=user, character=hero)
            project.scenes.create(preset=preset, order=0)
            project.scenes.create(preset=preset, order=1, character=hero)
            with patch("cartoon.audio.list_voices", return_value=voices), \
                    patch("cartoon.voiceover._ask_model", return_value={1: "Привет!", 2: "Пока!"}) as ask:
                plan = voiceover.build_plan(CartoonProject.objects.get(pk=project.pk))
            self.assertEqual([line["voice_id"] for line in plan["lines"]], ["f1", "f1"], hero.pk)
            # И в окне, и в просьбе к сценаристу — имя, а не имя файла.
            self.assertEqual([line["character"]["name"] for line in plan["lines"]], ["Айгуль", "Айгуль"])
            self.assertNotIn("Screenshot", str(ask.call_args))

    def test_hero_deleted_meanwhile_does_not_break_the_drawing(self):
        hero = CartoonCharacter.objects.get(pk=self.upload().data["id"])

        def deleted(_hero):
            CartoonCharacter.objects.filter(pk=hero.pk).delete()
            return {"description": "a man in a blue coat", "name": "Азамат"}

        self.describe.side_effect = deleted
        ensure_description(hero)
        self.assertEqual(hero.description, "a man in a blue coat")

    def test_odd_hero_numbers_are_not_a_server_error(self):
        preset, = self.presets()
        client = self.browser(user=self.person())
        for odd in ("1e999", "-1e999", '"abc"', "[1]", "99999999999999999999"):
            r = client.post(f"/api/cartoon/presets/{preset.pk}/try-on/", f'{{"character_id": {odd}}}',
                            content_type="application/json")
            self.assertEqual(r.status_code, 400, odd)


@override_settings(CACHES=CACHES)
class LimitsTests(_Base):
    def refused(self, r, reason):
        self.assertEqual((r.status_code, r.data.get("need_auth"), r.data.get("reason")), (403, True, reason), r.data)

    @override_settings(STUDIO_GUEST_HERO_PER_DEVICE=2)
    def test_waiting_heroes_per_browser(self):
        self.assertEqual([self.upload().status_code for _ in range(2)], [201, 201])
        self.refused(self.upload(), "device_limit")
        self.assertEqual(self.upload(self.browser(OTHER)).status_code, 201)
        # Вошёл — герои его, в лимите гостя они больше не стоят.
        self.mine(self.browser(user=self.person()))
        self.assertEqual(self.upload().status_code, 201)

    @override_settings(STUDIO_GUEST_HERO_DAILY_CAP=2)
    def test_cap_for_the_whole_site(self):
        codes = [self.upload(self.browser(f"{i}" * 20, ip=f"10.0.0.{i}")).status_code for i in range(2)]
        self.assertEqual(codes, [201, 201])
        self.refused(self.upload(), "daily_cap")
        CartoonCharacter.objects.exclude(guest_key="").update(created_at=timezone.now() - timedelta(hours=25))
        self.assertEqual(self.upload().status_code, 201)

    def test_switch_in_the_database_turns_it_off(self):
        from adminapi.runtime import set_runtime

        set_runtime("studio_guest_hero_daily_cap", 0)
        with patch("cartoon.views._clean_character_image") as clean:
            self.refused(self.upload(), "off")
        clean.assert_not_called()

    @override_settings(STUDIO_GUEST_HERO_PER_IP_DAY=3)
    def test_attempts_per_address_count_broken_files_too(self):
        codes = [self.upload(self.browser(f"{i}" * 20), blob=b"not a picture").status_code for i in range(3)]
        self.assertEqual(codes, [400, 400, 400])
        self.refused(self.upload(), "ip_limit")
        self.assertEqual(self.upload(self.browser(OTHER, ip="10.0.0.2")).status_code, 201)

    @override_settings(STUDIO_GUEST_HERO_PER_IP_DAY=1)
    def test_ipv6_is_counted_by_network(self):
        self.assertEqual(self.upload(self.browser(ip="2a02:6b8:1:2::1")).status_code, 201)
        self.refused(self.upload(self.browser(OTHER, ip="2a02:6b8:1:2::ffff")), "ip_limit")
        self.assertEqual(self.upload(self.browser(OTHER, ip="2a02:6b8:1:3::1")).status_code, 201)

    def test_browser_without_a_key(self):
        self.assertEqual(self.upload(self.browser(key="")).status_code, 401)
        self.refused(self.upload(self.browser(key="short")), "no_device")

    def test_one_upload_at_a_time_from_an_address(self):
        request = APIRequestFactory().post(HEROES, HTTP_X_DEVICE_KEY=OTHER, REMOTE_ADDR="10.0.0.1")
        turn = guest_heroes.take_turn(request)
        with patch("cartoon.views._clean_character_image") as clean:
            r = self.upload()
        self.assertEqual((r.status_code, r.data["error_code"]), (429, "throttled"))
        clean.assert_not_called()
        self.assertEqual(self.upload(self.browser(OTHER, ip="10.0.0.2")).status_code, 201)
        guest_heroes.release_turn(turn)
        # Место освобождается и после удачной загрузки, и после отказа.
        self.assertEqual([self.upload().status_code, self.upload(blob=b"junk").status_code,
                          self.upload().status_code], [201, 400, 201])

    def test_last_gigabytes_are_not_for_guests(self):
        with patch("cartoon.guest_heroes.shutil.disk_usage") as usage, \
                self.assertLogs("cartoon.guest_heroes", "ERROR"):
            usage.return_value.free = 2 * 1024 ** 3
            self.refused(self.upload(), "disk")

    def test_signed_in_people_have_no_guest_limits(self):
        self.describe.side_effect = None
        self.describe.return_value = {}
        with override_settings(STUDIO_GUEST_HERO_DAILY_CAP=0):
            self.assertEqual(self.upload(self.browser(user=self.person())).status_code, 201)


@override_settings(CACHES=CACHES)
class GuestPhotoIsPrivateTests(_Base):
    def test_photo_cannot_be_published_by_mistake(self):
        hero = CartoonCharacter.objects.get(pk=self.upload().data["id"])
        hero.is_public = True
        hero.save()
        hero.refresh_from_db()
        self.assertFalse(hero.is_public)

    def test_library_tools_skip_guest_photos(self):
        from cartoon.management.commands import render_previews

        self.upload(name="Гость")
        source = Path(render_previews.__file__).read_text(encoding="utf-8")
        self.assertEqual(source.count("user__isnull=True"), source.count("user__isnull=True, is_public=True"))

    def test_abandoned_photos_are_removed_after_a_month(self):
        old, claimed, fresh = (self.upload(self.browser(k)).data["id"] for k in (PHONE, OTHER, "f" * 20))
        user = self.person()
        self.mine(self.browser(OTHER, user=user))
        month_ago = timezone.now() - timedelta(days=31)
        CartoonCharacter.objects.filter(pk__in=[old, claimed, self.library.pk]).update(created_at=month_ago)
        files = list(CartoonCharacter.objects.filter(pk=old).values_list("image", "image_thumb").first())
        with override_settings(STUDIO_GUEST_HERO_KEEP_DAYS=0):
            self.assertEqual(guest_heroes.purge_old(), 0)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(guest_heroes.purge_old(), 1)
        self.assertEqual(set(CartoonCharacter.objects.values_list("pk", flat=True)),
                         {claimed, fresh, self.library.pk})
        self.assertFalse(any(default_storage.exists(f) for f in files), files)

    def test_purge_is_scheduled(self):
        from django.conf import settings

        from cartoon.tasks import purge_guest_heroes

        plan = settings.CELERY_BEAT_SCHEDULE["cartoon:purge_guest_heroes"]
        self.assertEqual(plan["task"], purge_guest_heroes.name)


class FileNameTests(SimpleTestCase):
    def test_names_given_by_phones_and_apps(self):
        for name in ("1000012345", "IMG_2024", "photo 3", "IMG-20261222-WA0012", "IMG_E1234", "image", "image (1)",
                     "photo_2026-12-22_10-10-10", "Screenshot_20261222_101010_Instagram", "FullSizeRender",
                     "Снимок экрана 2026-12-22 в 10.10.10", "WhatsApp Image 2026-12-22 at 10.10.10",
                     "FB_IMG_1712345678901", "476832913_1234567890_123456789_n", "PXL_20261222_101010123",
                     "7F3E2C1A-1234-4ABC-9DEF-1234567890AB", "ChatGPT Image 22 дек. 2026 г., 10_10_10", "", "  ",
                     "Screenshot_2026-12-22-14-05-11-123_com.instagram.android", "PXL_20261222_090511123",
                     "IMG-20261222-WA0007", "WhatsApp Image 2026-12-22 at 14.05.11", "FB_IMG_1734858311",
                     "IMG_4821 (1)", "file_00000000abcd1234"):
            self.assertTrue(looks_like_file_name(name), name)

    def test_names_given_by_people(self):
        for name in ("Айбек", "Фото Айбека", "Мой персонаж", "Мальчик 5 лет", "Барсик 2", "Agent 007", "Wall-E",
                     "Photo of Anna", "Снимок бабушки", "Файл дракона", "R2D2", "E2", "Abed"):
            self.assertFalse(looks_like_file_name(name), name)
