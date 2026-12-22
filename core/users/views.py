import logging
import random
import re
import secrets
import json
import time
from django.conf import settings
from django.core.cache import cache
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework import status
from rest_framework.permissions import AllowAny
from .serializers import (
    SignUpSerializer,
    SignInSerializer,
    ProfileSerializer,
    NotificationDeliverySerializer,
    UserQuestionSerializer,
    UserFeedbackSerializer,
    CurrencyPreferenceSerializer,
)
from core.format import format_errors
from mails.sender import send_template_email
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.authentication import JWTAuthentication
from plans.models import UserSubscription
from plans.serializers import UserSubscriptionSerializer
from .models import User, UserQuestions, Notification, NotificationDelivery, UserMemory, WebPushSubscription
from .services import activate_free_plan_for_user, process_free_plan_triggers
from . import memory as memory_helpers
from . import signin_code
from rest_framework import generics, permissions
from rest_framework.exceptions import NotFound
from django.db.utils import DataError as DBDataError
from django.db import connection, transaction

logger = logging.getLogger(__name__)


class TelegramConfigApiView(APIView):
    """Public config for the Telegram Login widget on the frontend."""
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({
            "bot_username": getattr(settings, "TELEGRAM_BOT_USERNAME", ""),
            "bot_id": getattr(settings, "TELEGRAM_BOT_ID", ""),
        }, status=status.HTTP_200_OK)


# Неверных кодов на пару «email + IP» за сутки. Суточный замок держим только
# на том, кто ошибается: общий на email позволял любому за пару минут
# промахов закрыть чужой (и админский) вход кодом на целые сутки.
OTP_MAX_FAILS_PER_DAY = 15
OTP_DAY_WINDOW = 24 * 3600
OTP_DAY_LIMIT_MESSAGE = ("Слишком много неверных кодов для этой почты. "
                         "Попробуйте завтра или напишите в поддержку.")
# Перебор с многих адресов сразу держит общий счётчик на email: каждые
# OTP_EMAIL_FAILS_PER_PAUSE промахов — короткая пауза проверки кода, дальше
# длиннее. Хозяин при таком налёте ждёт минуты, а не сутки.
OTP_EMAIL_FAILS_PER_PAUSE = 15
OTP_EMAIL_PAUSES = (15 * 60, 60 * 60)
OTP_PAUSE_MESSAGE = "Слишком много неверных кодов для этой почты. Попробуйте через {minutes} мин."
OTP_TOO_MANY_MESSAGE = "Слишком много попыток, запросите новый код."
# Постоянный код тестового входа платёжки перебирают сколько угодно долго:
# замки держат его только по IP, поэтому вариантов должно быть миллиарды.
TEST_LOGIN_MIN_CODE_LEN = 10


def _test_login_code(email: str) -> str:
    """Постоянный код тестового входа платёжки для этой почты или "" — вход выключен.

    Включается парой TEST_LOGIN_EMAIL / TEST_LOGIN_CODE в .env. Код короче
    TEST_LOGIN_MIN_CODE_LEN знаков выключает его целиком: шестизначный код при
    замках по IP угадывали бы за месяцы перебора с разных адресов.
    """
    test_email = (getattr(settings, "TEST_LOGIN_EMAIL", "") or "").strip().lower()
    if not test_email or email != test_email:
        return ""
    code = str(getattr(settings, "TEST_LOGIN_CODE", "") or "").strip()
    if len(code) < TEST_LOGIN_MIN_CODE_LEN:
        if code:
            logger.warning("test login: TEST_LOGIN_CODE короче %s знаков — тестовый вход выключен",
                           TEST_LOGIN_MIN_CODE_LEN)
        return ""
    return code


def _otp_ip(request) -> str:
    try:
        from .antifraud import get_client_ip

        return get_client_ip(request) or "unknown"
    except Exception:
        return "unknown"


def _otp_day_key(email: str, ip: str) -> str:
    return f"otp_fails_day:{email}:{ip}"


def _otp_email_fails_key(email: str) -> str:
    return f"otp_fails_email:{email}"


def _otp_pause_key(email: str) -> str:
    return f"otp_pause:{email}"


def _cache_incr(key: str, timeout: int) -> int:
    cache.add(key, 0, timeout=timeout)
    try:
        value = int(cache.incr(key))
    except ValueError:
        cache.set(key, 1, timeout=timeout)
        return 1
    if value == 1:
        # Redis-клиент Django делает EXISTS, потом INCR: если ключ истёк между
        # ними, INCR заводит его заново без срока — и замок остался бы навсегда.
        cache.touch(key, timeout)
    return value


def _otp_register_miss(email: str, ip: str) -> None:
    """Промах по живому коду: +1 к счётчику этого IP и к общему по email."""
    _cache_incr(_otp_day_key(email, ip), OTP_DAY_WINDOW)
    total = _cache_incr(_otp_email_fails_key(email), OTP_DAY_WINDOW)
    if total % OTP_EMAIL_FAILS_PER_PAUSE == 0:
        step = min(total // OTP_EMAIL_FAILS_PER_PAUSE, len(OTP_EMAIL_PAUSES)) - 1
        seconds = OTP_EMAIL_PAUSES[step]
        cache.set(_otp_pause_key(email), int(time.time()) + seconds, timeout=seconds)
        logger.warning("otp: пауза проверки кода email=%s на %s c после %s промахов",
                       email, seconds, total)


def _otp_pause_left(email: str) -> int:
    until = cache.get(_otp_pause_key(email))
    try:
        return max(0, int(until) - int(time.time())) if until else 0
    except (TypeError, ValueError):
        return 0


def _email_unproven(user, email: str) -> bool:
    """Почту этого аккаунта никто не подтверждал, а войти в него можно и без неё.

    Так выглядит захват через форму allauth (accounts/email/): вошедший через
    Telegram вписывал чужой адрес с verified=False и оставался при своём входе
    через Telegram. Аккаунты, заведённые кодом с почты, записей allauth не
    имеют вовсе, Google отдаёт подтверждённую почту, — их это не касается.
    Аккаунт без соцвхода сюда не попадает: вход по паролю закрыт, и кроме
    хозяина почты в него больше никто не войдёт.
    """
    try:
        from allauth.account.models import EmailAddress
        from allauth.socialaccount.models import SocialAccount

        flags = list(EmailAddress.objects.filter(user=user, email__iexact=email)
                     .values_list("verified", flat=True))
        if not flags or any(flags):
            return False
        return SocialAccount.objects.filter(user=user).exists()
    except Exception:
        logger.exception("otp: не удалось проверить подтверждение почты user=%s", user.pk)
        return False


def _detach_unproven_email(user, email: str) -> None:
    """Снять неподтверждённую почту с чужого аккаунта.

    Код с почты доказал, что адрес принадлежит тому, кто его ввёл. Аккаунт,
    который когда-то вписал этот адрес без проверки, возвращается на
    почту-заглушку (вход через Telegram/Google у него остаётся), а хозяин почты
    получает свой аккаунт. Иначе он входил бы прямо в чужой — и пополнял его.
    """
    from allauth.account.models import EmailAddress
    from allauth.socialaccount.models import SocialAccount
    from django.db import transaction

    with transaction.atomic():
        social = SocialAccount.objects.filter(user=user).order_by("id").first()
        stub = (f"{social.provider}_{social.uid}@social.esai.local" if social
                else f"detached_{user.pk}@social.esai.local")
        if User.objects.filter(email__iexact=stub).exclude(pk=user.pk).exists():
            stub = f"detached_{user.pk}@social.esai.local"
        old_email = user.email
        user.email = stub
        fields = ["email"]
        if (getattr(user, "username", None) or "").lower() == (old_email or "").lower():
            user.username = stub[:150]
            fields.append("username")
        user.save(update_fields=fields)
        EmailAddress.objects.filter(user=user, email__iexact=email).delete()
        EmailAddress.objects.filter(user=user, email__iexact=stub).update(primary=True)
    logger.warning("otp: неподтверждённая почта %s снята с аккаунта user=%s (теперь %s)",
                   email, user.pk, stub)
    try:
        from audit.services import log_event

        log_event("login", message=f"unproven_email_detached: {email} -> {stub}", user=user,
                  meta={"email": email, "stub": stub}, level="warning")
    except Exception:
        pass


# Один адрес без пробелов, скобок и кавычек. «a<x@домен>» почта доставляла на x@домен, а чёрный
# список видел домен «домен>» и пропускал его.
_EMAIL_RE = re.compile(r'[^@\s,;:<>()\[\]"\\]+@[^@\s,;:<>()\[\]"\\]+\.[^@\s.,;:<>()\[\]"\\]{2,}')
# Отказ именно на адрес получателя: нет такого ящика или домена (RFC 3463). Серые списки, сбой
# или нехватка места на том же шаге к опечатке отношения не имеют.
_NO_SUCH_ADDRESS_RE = re.compile(r"\b[45]\.1\.(?:1|2|3|10)\b")


def _no_such_address(ex) -> bool:
    from smtplib import SMTPRecipientsRefused

    if not isinstance(ex, SMTPRecipientsRefused):
        return False
    replies = [text for _, text in ex.recipients.values()]
    return any(_NO_SUCH_ADDRESS_RE.search(t.decode("utf-8", "replace") if isinstance(t, bytes) else str(t))
               for t in replies)


class SigninApiView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        # Единый passwordless-вход по email (OTP). Пароль не требуется:
        # на любой корректный email отправляем код; аккаунт создаётся при
        # подтверждении кода (см. VerifyCodeApiView). Отдельной регистрации нет.
        email = str(request.data.get("email") or "").strip().lower()
        if not _EMAIL_RE.fullmatch(email):
            return Response(
                {"status": "error", "error_code": "bad_email", "message": "Введите корректный email"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Чёрный список (домен почты / IP). Проверяем до отправки письма: нет
        # смысла слать код туда, где вход всё равно закроется на следующем шаге.
        # Существующему аккаунту вход рубим, только если у правила стоит
        # «Закрыть и вход»; для нового аккаунта запрет действует всегда.
        try:
            from .blocklist import BLOCK_MESSAGE, find_block
            from .antifraud import get_client_ip, get_fingerprint

            known = User.objects.filter(email=email).exists()
            if find_block(
                email=email,
                ip=get_client_ip(request) or "",
                device=get_fingerprint(request),
                for_login=known,
            ):
                return Response(
                    {"status": "error", "error_code": "blocked", "message": BLOCK_MESSAGE},
                    status=status.HTTP_403_FORBIDDEN,
                )
        except Exception:
            logger.exception("blocklist: проверка при запросе кода упала")

        # Что увидит страница: сам текст, через сколько можно просить письмо снова
        # и сколько живёт код (по этим числам она ведёт отсчёт).
        done = {"status": "success", "message": "Код отправлен на email",
                "retry_after": signin_code.RESEND_AFTER, "expires_in": signin_code.CODE_TTL}

        # === Спец-случай: тестовый аккаунт платёжной системы ===
        # У тестировщиков платёжки нет почтового ящика для этого адреса,
        # поэтому письмо не отправляем (SMTP-ошибка сломала бы флоу), а сразу
        # возвращаем обычный success-ответ. Код входа у них фиксированный и
        # проверяется в VerifyCodeApiView. Счётчик попыток здесь не сбрасываем:
        # иначе каждый «новый код» давал бы перебору свежие пять попыток.
        # Отключается через settings: TEST_LOGIN_EMAIL = "".
        if _test_login_code(email):
            return Response(done, status=status.HTTP_200_OK)

        # Анти-спам: между письмами на один адрес — пауза. Это не ошибка человека: код у
        # него уже есть, поэтому отказ с кодом "cooldown" — по нему страница
        # открывает поле для кода, а не оставляет на вводе почты.
        if not signin_code.hold(email):
            return Response(
                {"status": "error", "error_code": "cooldown", "retry_after": signin_code.hold_left(email),
                 "expires_in": signin_code.code_left(email),
                 "message": "Код уже отправлен, подождите немного"},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        # Отправку кода не запираем даже после чужих промахов: хозяин почты
        # должен войти всегда. Перебор держат замки на проверке кода.
        # Новый код запоминаем только когда письмо ушло: если повторная отправка
        # сорвалась, код из прошлого письма должен продолжать работать.
        code, same = signin_code.pick(email)
        try:
            send_template_email(
                recipient_list=[email],
                kind="code",
                **signin_code.letter(code, request.data.get("lang")),
            )
        except Exception as ex:
            from mails.broadcast import is_quota_error, mark_quota_hit
            from mails.budget import _ADDRESS_RE

            signin_code.release(email)
            # Прошлое письмо дошло, а новое — нет: старый код всё ещё открывает вход.
            code_alive = bool(signin_code.live_code(email))
            if is_quota_error(ex):
                # Лимит писем у хостинга (22.12.2026: 16 таких отказов за 10 дней).
                # Глушим рассылки, чтобы остаток лимита достался кодам входа, и
                # подсказываем вход, которому почта не нужна.
                mark_quota_hit()
                logger.warning("signin: лимит исходящих писем, код не отправлен")
                return Response(
                    {"status": "error", "error_code": "mail_limit", "code_alive": code_alive,
                     "message": "Почта сейчас перегружена, и код не ушёл. Войдите через Google "
                                "или Telegram — кнопки ниже, или попробуйте почту через 10–15 минут."},
                    status=status.HTTP_502_BAD_GATEWAY,
                )
            logger.warning("signin: код не отправлен: %s", _ADDRESS_RE.sub("…", str(ex)))
            if _no_such_address(ex) and not code_alive:
                # Почтовый сервер не знает такого адреса — скорее всего, опечатка.
                return Response(
                    {"status": "error", "error_code": "bad_email",
                     "message": "Почта не принимает этот адрес. Проверьте, нет ли опечатки."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            return Response(
                {"status": "error", "error_code": "mail_failed", "code_alive": code_alive,
                 "message": "Не удалось отправить код. Попробуйте ещё раз "
                            "или войдите через Google или Telegram."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        # Письмо ушло: новый код вступает в силу и начинает проверку «с чистого
        # листа», тот же самый — просто живёт дальше со своими попытками.
        done["retry_after"] = signin_code.sent(email, code, same)
        return Response(done, status=status.HTTP_200_OK)


class VerifyCodeApiView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        email = (request.data.get("email") or "").strip()
        # normalize code: strip spaces and ensure string compare
        raw_code = request.data.get("code")
        code = str(raw_code).strip().replace(" ", "") if raw_code is not None else ""

        if not email or not code:
            return Response({"error": "Введите код из письма.", "error_code": "empty_code"}, status=400)

        email = email.lower()

        # Анти-брутфорс: лимит неудачных попыток на один код. После N=5 неудач
        # инвалидируем сам код, чтобы перебор не имел смысла.
        MAX_OTP_ATTEMPTS = 5
        attempts_key = f"otp_attempts:{email}"

        # === Спец-случай: тестовый аккаунт платёжной системы ===
        # У тестировщиков платёжки нет почтового ящика, код с почты они получить
        # не могут, поэтому для этого email действует фиксированный код входа.
        # Раньше верный код шёл мимо счётчиков, и его перебирали без конца.
        # Теперь он проходит те же замки, но только по своему IP: общий счётчик
        # и паузы по email позволили бы любому запереть тестировщиков. Перебор
        # с многих адресов держит длина кода (_test_login_code).
        test_code = _test_login_code(email)
        ip = _otp_ip(request)
        if test_code:
            attempts_key = f"otp_attempts:{email}:{ip}"
        else:
            # Потолки неверных кодов сверх пяти на один код. Раньше счётчик жил
            # вместе с кодом и обнулялся при каждом новом письме: 5 попыток в
            # минуту без конца — за месяц перебора код к чужому (и админскому)
            # email угадывался примерно в каждом пятом случае. Суточный замок —
            # на паре «email + IP», общий по email — только короткие паузы.
            pause_left = _otp_pause_left(email)
            if pause_left:
                return Response(
                    {"error": OTP_PAUSE_MESSAGE.format(minutes=max(1, (pause_left + 59) // 60)),
                     "error_code": "pause", "retry_after": pause_left},
                    status=429,
                )
        if int(cache.get(_otp_day_key(email, ip)) or 0) >= OTP_MAX_FAILS_PER_DAY:
            return Response({"error": OTP_DAY_LIMIT_MESSAGE, "error_code": "day_limit"}, status=429)
        # Попытку считаем ДО сравнения: параллельные запросы иначе успевали
        # проверить больше пяти вариантов одного кода.
        attempts = _cache_incr(attempts_key, 600)
        if attempts > MAX_OTP_ATTEMPTS:
            cache.delete(f"email_code:{email}")
            return Response({"error": OTP_TOO_MANY_MESSAGE, "error_code": "too_many",
                             "retry_after": signin_code.burnt(email)}, status=429)
        cached_code = test_code or cache.get(f"email_code:{email}")
        if isinstance(cached_code, (bytes, bytearray)):
            cached_code = cached_code.decode()
        if not cached_code or not secrets.compare_digest(str(cached_code).encode(), code.encode()):
            # Промах считаем, только когда код есть: догадки по просроченному
            # или не запрошенному коду ничего не угадывают и не должны
            # приближать хозяина почты к паузе.
            if test_code:
                _cache_incr(_otp_day_key(email, ip), OTP_DAY_WINDOW)
            elif cached_code:
                _otp_register_miss(email, ip)
            if attempts >= MAX_OTP_ATTEMPTS:
                # Последняя попытка на этот код ушла: код больше не годится.
                cache.delete(f"email_code:{email}")
                return Response({"error": OTP_TOO_MANY_MESSAGE, "error_code": "too_many",
                                 "retry_after": signin_code.burnt(email)}, status=429)
            if not cached_code:
                # Кода уже нет: сколько ни вводи верный, вход не откроется — нужно новое письмо.
                return Response({"error": "Срок кода вышел. Запросите новый.",
                                 "error_code": "code_expired",
                                 "retry_after": signin_code.hold_left(email)}, status=400)
            # Без «Код не подошёл»: бот сам ставит эти слова перед причиной.
            return Response({"error": "Проверьте цифры и берите код из последнего письма.",
                             "error_code": "wrong_code",
                             "attempts_left": MAX_OTP_ATTEMPTS - attempts}, status=400)

        # Успех: удаляем код, паузу между письмами и счётчики попыток.
        signin_code.used(email)
        cache.delete(attempts_key)
        cache.delete(_otp_day_key(email, ip))
        cache.delete(_otp_email_fails_key(email))

        # Авто-создание аккаунта при первом входе (отдельной регистрации нет).
        user = User.objects.filter(email=email).first()
        # Адрес на найденном аккаунте мог появиться без проверки (форма allauth
        # была открыта). Тогда это не аккаунт хозяина почты: он получит свой.
        unproven = bool(user) and _email_unproven(user, email)

        # Чёрный список — вторая проверка, уже на самом создании аккаунта.
        # Дублирует проверку в SigninApiView намеренно: код мог быть запрошен
        # до появления правила, а этот шаг — последний перед выдачей токенов.
        try:
            from .blocklist import BLOCK_MESSAGE, find_block
            from .antifraud import get_client_ip, get_fingerprint

            if find_block(
                email=email,
                ip=get_client_ip(request) or "",
                device=get_fingerprint(request),
                for_login=bool(user) and not unproven,
            ):
                return Response({"error": BLOCK_MESSAGE, "error_code": "blocked"}, status=403)
        except Exception:
            logger.exception("blocklist: проверка при подтверждении кода упала")

        if unproven:
            try:
                _detach_unproven_email(user, email)
                user = None
            except Exception:
                logger.exception("otp: не удалось снять неподтверждённую почту user=%s", user.pk)
                return Response({"error": "Не удалось войти. Напишите в поддержку."}, status=409)

        created = False
        if not user:
            created = True
            user = User(email=email)
            try:
                user.set_unusable_password()
            except Exception:
                pass
            for field, value in (("is_confirmed", True), ("is_active", True), ("tel", "")):
                if hasattr(user, field):
                    try:
                        setattr(user, field, value)
                    except Exception:
                        pass
            user.save()

        # Отключённый аккаунт (снят is_active вручную или действием «Отключить
        # аккаунты, попадающие под правило») не должен получать токены: иначе
        # блокировка была бы только на бумаге.
        if user and not getattr(user, "is_active", True):
            from .blocklist import BLOCK_MESSAGE

            return Response({"error": BLOCK_MESSAGE, "error_code": "blocked"}, status=403)

        if not getattr(user, "is_confirmed", True):
            user.is_confirmed = True
            user.save(update_fields=["is_confirmed"])

        if created:
            try:
                activate_free_plan_for_user(user)
            except Exception:
                pass
            try:
                # Антифрод v1: approve → начислить сразу, delay → в очередь на 24ч.
                from .antifraud import maybe_grant_welcome_bonus
                maybe_grant_welcome_bonus(user, request)  # welcome-бонус новому пользователю
            except Exception:
                pass
            try:
                # Привязка реферера (код в cookie esai_ref). Кредиты НЕ начисляются
                # тут — реферер получает % при каждом пополнении приглашённого.
                from .services import maybe_link_referrer
                maybe_link_referrer(request, user)
            except Exception:
                pass
            try:
                # Промокод при регистрации (cookie esai_promo или поле promo) — тихо.
                from .services import maybe_activate_promo_on_signup
                maybe_activate_promo_on_signup(request, user)
            except Exception:
                pass

        # Герой мультстудии, загруженный до входа, теперь в аккаунте (ТЗ Fara 22.12.2026).
        from cartoon.guest_heroes import claim
        claim(user, request)

        refresh = RefreshToken.for_user(user)

        return Response({
            "status": "authenticated",
            "data": {
                "access": str(refresh.access_token),
                "refresh": str(refresh),
                # is_new — для приветственного окна на фронте (показать один раз).
                "is_new": bool(created),
                "user": {
                    "id": user.id,
                    "email": user.email,
                    "tel": getattr(user, "tel", ""),
                }
            }
        }, status=200)


class SignUpApiView(APIView):
    authentication_classes = []
    permission_classes = []

    def get_client_ip(self, request):
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0].strip()
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip

    def post(self, request):
        ip = self.get_client_ip(request)
        serializer = SignUpSerializer(data={**request.data, 'ip': ip})
        if serializer.is_valid():
            user = serializer.save()
            return Response({
                "status": "success",
            }, status=status.HTTP_201_CREATED)
        else:
            return Response({
                "status": "error",
                "errors": format_errors(serializer.errors),
            }, status=status.HTTP_400_BAD_REQUEST)


class PasswordResetRequestView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        email = (request.data.get("email") or "").strip().lower()
        if not email:
            return Response({"message": "Email is required."}, status=400)

        # Generic-ответ при отсутствии аккаунта: не раскрываем существование email
        # (защита от user enumeration). Один и тот же ответ для «есть»/«нет».
        generic_response = Response(
            {"status": "success",
             "message": "Если аккаунт существует, код отправлен."},
            status=200,
        )

        # Анти-спам/анти-брутфорс: per-email cooldown (~60с). Если код уже слался
        # недавно — не шлём повторно, отдаём мягкую ошибку 429.
        if cache.get(f"reset_cooldown:{email}"):
            return Response(
                {"status": "error", "message": "Код уже отправлен, подождите немного"},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        try:
            user = User.objects.get(email=email)
        except User.DoesNotExist:
            # Аккаунта нет — отдаём тот же generic 200, ничего не отправляя.
            return generic_response

        code = str(random.randint(100000, 999999))
        cache.set(f"reset_code:{email}", code, timeout=600)  # 10 минут

        send_template_email(
            subject="Password Reset Code",
            template_name="verify_email.html",
            context={
                "code": code, "message": "To reset your password, please use the 6-digit code below:"},
            recipient_list=[email],
        )

        # Код отправлен: ставим cooldown ~60с и сбрасываем счётчик неудачных попыток,
        # чтобы новый код начинал проверку «с чистого листа».
        cache.set(f"reset_cooldown:{email}", "1", timeout=60)
        cache.delete(f"reset_attempts:{email}")

        return generic_response


class PasswordResetVerifyView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        email = (request.data.get("email") or "").strip().lower()
        raw_code = request.data.get("code")
        code = str(raw_code).strip().replace(" ", "") if raw_code is not None else ""

        if not email or not code:
            return Response({"message": "Email and code are required."}, status=400)

        # Анти-брутфорс: лимит неудачных попыток на один код. После N=5 неудач
        # инвалидируем сам код, чтобы перебор не имел смысла (по образцу OTP).
        MAX_RESET_ATTEMPTS = 5
        attempts_key = f"reset_attempts:{email}"

        cached_code = cache.get(f"reset_code:{email}")
        if isinstance(cached_code, (bytes, bytearray)):
            cached_code = cached_code.decode()
        if not cached_code or cached_code != code:
            # Инкремент счётчика неудач (живёт столько же, сколько код — 10 минут).
            try:
                attempts = cache.incr(attempts_key)
            except ValueError:
                # Ключа ещё нет — создаём с TTL кода.
                cache.set(attempts_key, 1, timeout=600)
                attempts = 1
            if attempts >= MAX_RESET_ATTEMPTS:
                # Слишком много неудач: убиваем код и счётчик.
                cache.delete(f"reset_code:{email}")
                cache.delete(attempts_key)
                return Response(
                    {"message": "Слишком много попыток, запросите новый код."},
                    status=status.HTTP_429_TOO_MANY_REQUESTS,
                )
            return Response({"message": "Invalid or expired code."}, status=400)

        return Response({"status": "success", "message": "Code verified."}, status=200)


class PasswordResetCompleteView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        email = (request.data.get("email") or "").strip().lower()
        raw_code = request.data.get("code")
        code = str(raw_code).strip().replace(" ", "") if raw_code is not None else ""
        password = request.data.get("password")

        if not email or not code or not password:
            return Response({"message": "Email, code, and new password are required."}, status=400)

        # Анти-брутфорс: лимит неудачных попыток на один код. После N=5 неудач
        # инвалидируем сам код, чтобы перебор не имел смысла (по образцу OTP).
        MAX_RESET_ATTEMPTS = 5
        attempts_key = f"reset_attempts:{email}"

        cached_code = cache.get(f"reset_code:{email}")
        if isinstance(cached_code, (bytes, bytearray)):
            cached_code = cached_code.decode()
        if not cached_code or cached_code != code:
            try:
                attempts = cache.incr(attempts_key)
            except ValueError:
                cache.set(attempts_key, 1, timeout=600)
                attempts = 1
            if attempts >= MAX_RESET_ATTEMPTS:
                cache.delete(f"reset_code:{email}")
                cache.delete(attempts_key)
                return Response(
                    {"message": "Слишком много попыток, запросите новый код."},
                    status=status.HTTP_429_TOO_MANY_REQUESTS,
                )
            return Response({"message": "Invalid or expired code."}, status=400)

        try:
            user = User.objects.get(email=email)
        except User.DoesNotExist:
            return Response({"message": "User not found."}, status=404)

        # Проверка политики паролей (длина/частые/числовые и т.п.) до установки.
        try:
            validate_password(password, user)
        except DjangoValidationError as ex:
            return Response({"message": " ".join(ex.messages)}, status=400)

        user.password = make_password(password)
        user.save()
        cache.delete(f"reset_code:{email}")
        # Успех: сбрасываем счётчик неудачных попыток.
        cache.delete(attempts_key)

        return Response({"status": "success", "message": "Password changed successfully."}, status=200)


class UserProfileView(APIView):
    def get(self, request):
        user_obj = request.user
        user_data = ProfileSerializer(user_obj).data
        subscription = (
            UserSubscription.objects
            .select_related("plan", "usage", "user")
            .filter(user=user_obj)
            .order_by("-start_date")
            .first()
        )

        if not subscription and not getattr(user_obj, "free_plan_activated", False):
            activated, _ = activate_free_plan_for_user(user_obj)
            if activated:
                subscription = (
                    UserSubscription.objects
                    .select_related("plan", "usage", "user")
                    .filter(user=user_obj)
                    .order_by("-start_date")
                    .first()
                )

        subscription_data = UserSubscriptionSerializer(subscription).data if subscription else None
        if subscription and getattr(subscription, "plan", None) and subscription.plan.is_free:
            try:
                process_free_plan_triggers(subscription)
            except Exception:
                pass
        response_data = {
            "user": user_data,
            "subscription": subscription_data,
        }
        return Response(response_data, status=200)

    def put(self, request):

        changed = False
        tel = request.data.get('tel', None)
        first_name = request.data.get('first_name', None)
        _2fa = request.data.get('_2fa', None)

        if tel:
            request.user.tel = tel
            changed = True
        if first_name:
            request.user.first_name = first_name
            changed = True
        if _2fa == False or _2fa == True:
            request.user._2fa = _2fa
            changed = True

        if changed:
            request.user.save()

        if not getattr(request.user, "free_plan_activated", False):
            activate_free_plan_for_user(request.user)

        return Response({}, status=200)


class CurrencyPreferenceView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = CurrencyPreferenceSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        request.user.selected_currency = serializer.validated_data["currency"]
        request.user.save(update_fields=["selected_currency"])
        return Response({"currency": request.user.selected_currency}, status=200)


class OptionalJWTAuthentication(JWTAuthentication):
    """JWT, который не отбивает запрос из-за плохого токена.

    Нужен на эндпоинтах, открытых для анонимов, но где авторизованного человека
    полезно узнать в лицо: DRF считает частоту по `anon`-лимиту (по IP), и все
    запросы из одного контейнера бота складываются в один счётчик на всех людей
    сразу. С распознанным пользователем работает `user`-лимит — свой у каждого.

    Ошибку разбора глушим сознательно: протухший токен в давно открытой вкладке
    не должен превращать форму обратной связи в 401 — такой запрос просто
    продолжает жить как анонимный, с прежней анонимной защитой.
    """

    def authenticate(self, request):
        try:
            return super().authenticate(request)
        except Exception:  # noqa: BLE001 — любой сбой токена = «просто аноним»
            return None


class QuestionAPIView(APIView):
    # Аноним с сайта проходит как раньше (токена нет — остаётся анонимным и
    # упирается в анонимный лимит); бот присылает токен человека и получает
    # собственный счётчик вместо общего по IP контейнера.
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    def post(self, request):
        # accept alias "message" for "question"
        data = request.data.copy()
        if "question" not in data and "message" in data:
            data["question"] = data["message"]

        serializer = UserQuestionSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save()

        # Уведомление админу на почту — задачей с повторами (users.tasks.notify_question):
        # форма отвечает сразу, а при лимите писем обращение дойдёт позже, а не пропадёт.
        try:
            from .tasks import notify_question

            transaction.on_commit(lambda pk=obj.pk: notify_question.delay(pk))
        except Exception:
            logger.exception("contact_us notification was not queued, question id=%s", obj.id)

        return Response({"id": obj.id}, status=status.HTTP_201_CREATED)
    

class NotificationListView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = NotificationDeliverySerializer

    def get_queryset(self):
        user = self.request.user
        qs = (
            NotificationDelivery.objects
            .filter(recipient=user, notification__created_at__gte=user.date_joined)
            .select_related("notification")
        )
        if self.request.query_params.get("unread") == "1":
            qs = qs.filter(is_read=False)
        return qs.order_by("-assigned_at")


class NotificationMarkReadView(generics.UpdateAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = NotificationDeliverySerializer
    lookup_url_kwarg = "pk"

    def get_queryset(self):
        user = self.request.user
        return (
            NotificationDelivery.objects
            .filter(recipient=user, notification__created_at__gte=user.date_joined)
            .select_related("notification")
        )

    def get_object(self):
        qs = self.get_queryset()
        pk = self.kwargs.get(self.lookup_url_kwarg)
        # Accept either delivery id or notification id for convenience
        try:
            return qs.get(pk=pk)
        except NotificationDelivery.DoesNotExist:
            obj = qs.filter(notification_id=pk).order_by('-assigned_at').first()
            if not obj:
                raise NotFound("Notification not found for this user")
            return obj

    def _mark(self, request, *args, **kwargs):
        delivery = self.get_object()
        delivery.mark_read()
        serializer = self.get_serializer(delivery)
        return Response(serializer.data, status=200)

    def patch(self, request, *args, **kwargs):
        return self._mark(request, *args, **kwargs)


class FeedbackView(APIView):
    """POST to submit feedback by authenticated users; GET list for admins."""

    def get_permissions(self):
        if self.request.method == "GET":
            return [permissions.IsAdminUser()]
        return [permissions.IsAuthenticated()]

    def post(self, request):
        serializer = UserFeedbackSerializer(data=request.data, context={"request": request})
        if serializer.is_valid():
            obj = serializer.save()
            return Response({"status": "success", "id": obj.id}, status=201)
        return Response({"status": "error", "errors": serializer.errors}, status=400)

    def get(self, request):
        # Admin-only list
        from .models import UserFeedback
        qs = UserFeedback.objects.all()
        return Response(UserFeedbackSerializer(qs, many=True).data, status=200)


# === Память пользователя (как у ChatGPT/Anthropic) ===

def _serialize_memory(obj: UserMemory) -> dict:
    """Компактная сериализация факта памяти для API."""
    return {
        "id": obj.id,
        "content": obj.content,
        "category": obj.category,
        "source": obj.source,
        "importance": obj.importance,
        "updated_at": obj.updated_at,
    }


class UserMemoryListView(APIView):
    """GET — список фактов пользователя + флаг memory_enabled."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        qs = UserMemory.objects.filter(user=request.user)
        return Response({
            "memory_enabled": bool(getattr(request.user, "memory_enabled", True)),
            "items": [_serialize_memory(m) for m in qs],
        }, status=200)


class UserMemoryDeleteView(APIView):
    """DELETE /<pk>/ — удалить один свой факт."""
    permission_classes = [permissions.IsAuthenticated]

    def delete(self, request, pk: int):
        obj = UserMemory.objects.filter(user=request.user, pk=pk).first()
        if not obj:
            return Response({"status": "error", "message": "Факт не найден"}, status=404)
        obj.delete()
        return Response({"status": "success"}, status=200)


class UserMemoryClearView(APIView):
    """POST /clear/ — удалить все свои факты."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        deleted = memory_helpers.clear(request.user)
        return Response({"status": "success", "deleted": deleted}, status=200)


class UserMemoryToggleView(APIView):
    """PATCH /toggle/ body {enabled: bool} — переключить память пользователя."""
    permission_classes = [permissions.IsAuthenticated]

    def patch(self, request):
        enabled = request.data.get("enabled")
        if not isinstance(enabled, bool):
            return Response(
                {"status": "error", "message": "Поле 'enabled' должно быть boolean"},
                status=400,
            )
        request.user.memory_enabled = enabled
        request.user.save(update_fields=["memory_enabled"])
        return Response({"status": "success", "memory_enabled": enabled}, status=200)


# === Web Push подписки (Push API / VAPID) ===

class WebPushSubscribeView(APIView):
    """Управление web-push подпиской текущего пользователя.

    POST — upsert подписки по endpoint (привязка к request.user).
      Тело: {endpoint, keys:{p256dh, auth}} ИЛИ {subscription:{endpoint, keys}}.
    DELETE — удалить свою подписку по endpoint. Тело: {endpoint}.
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        data = request.data or {}
        # Поддерживаем оба формата: «плоский» и обёрнутый в subscription.
        payload = data.get("subscription") if isinstance(data.get("subscription"), dict) else data
        endpoint = (payload.get("endpoint") or "").strip()
        keys = payload.get("keys") or {}
        p256dh = (keys.get("p256dh") or "").strip()
        auth = (keys.get("auth") or "").strip()

        if not endpoint or not p256dh or not auth:
            return Response(
                {"status": "error", "message": "endpoint и keys(p256dh, auth) обязательны"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user_agent = (request.META.get("HTTP_USER_AGENT") or "")[:300]

        WebPushSubscription.objects.update_or_create(
            endpoint=endpoint,
            defaults={
                "user": request.user,
                "p256dh": p256dh,
                "auth": auth,
                "user_agent": user_agent,
            },
        )
        return Response({"ok": True}, status=status.HTTP_200_OK)

    def delete(self, request):
        endpoint = (request.data.get("endpoint") or "").strip() if request.data else ""
        if not endpoint:
            return Response(
                {"status": "error", "message": "endpoint обязателен"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        WebPushSubscription.objects.filter(user=request.user, endpoint=endpoint).delete()
        return Response({"ok": True}, status=status.HTTP_200_OK)


class WebPushVapidKeyView(APIView):
    """GET — публичный VAPID-ключ для подписки в браузере."""
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({"public_key": settings.VAPID_PUBLIC_KEY}, status=status.HTTP_200_OK)


# === Реферальная программа / переводы кредитов / промокоды ===

def _mask_user_label(user) -> str:
    """Публичная маска пользователя для истории: @username или маска email."""
    if not user:
        return "—"
    uname = (getattr(user, "username", "") or "").strip()
    email = (getattr(user, "email", "") or "").strip()
    # username считаем «настоящим», только если он не совпадает с email
    # (в модели пустой username фолбэчится на email).
    if uname and uname.lower() != email.lower() and "@" not in uname:
        return f"@{uname}"
    if email and "@" in email:
        local, _, domain = email.partition("@")
        if len(local) <= 2:
            masked_local = local[:1] + "*"
        else:
            masked_local = local[0] + "*" * (len(local) - 2) + local[-1]
        return f"{masked_local}@{domain}"
    return "—"


class ReferralStatsView(APIView):
    """GET — статистика реферальной программы текущего пользователя."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from django.db.models import Sum
        from plans.models import TokenTransaction

        user = request.user
        uid = getattr(user, "referral_uid", "") or ""
        link = f"https://esai.kg/auth/signup?ref={uid}" if uid else ""

        invited_count = user.referrals.count()

        earned_qs = TokenTransaction.objects.filter(user=user, reason="referral")
        total_earned = int(earned_qs.aggregate(s=Sum("delta")).get("s") or 0)

        history = []
        for tx in earned_qs.order_by("-created_at")[:50]:
            meta = tx.meta if isinstance(tx.meta, dict) else {}
            from_user = None
            ruid = meta.get("referred_user_id") or meta.get("from_user_id")
            if ruid:
                from_user = User.objects.filter(pk=ruid).first()
            history.append({
                "date": tx.created_at,
                "amount": int(tx.delta or 0),
                "from_user": _mask_user_label(from_user) if from_user else (meta.get("from_label") or "—"),
            })

        bot = (getattr(settings, "TELEGRAM_PRODUCT_BOT_USERNAME", "") or "").lstrip("@")
        return Response({
            "referral_uid": uid,
            "link": link,
            # Та же программа в боте: ссылка ведёт в чат, а не на форму регистрации.
            "telegram_link": f"https://t.me/{bot}?start=ref_{uid}" if (bot and uid) else "",
            "invited_count": invited_count,
            "total_earned": total_earned,
            "history": history,
        }, status=200)


class TransferView(APIView):
    """POST — перевод кредитов другому пользователю (без комиссии).
    GET — сколько сейчас можно перевести (подарочные кредиты не переводятся)."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from plans.wallet import transferable_tokens

        request.user.refresh_from_db(fields=["token_balance"])
        return Response({"transferable": transferable_tokens(request.user),
                         "balance": int(request.user.token_balance or 0)})

    def post(self, request):
        from django.db import transaction as _tx
        from plans.wallet import charge_tokens, credit_tokens, InsufficientTokens

        sender = request.user
        data = request.data or {}

        recipient_raw = (str(data.get("recipient") or "")).strip()
        comment = (str(data.get("comment") or "")).strip()[:200]

        # amount: целое >= 1
        amount_raw = data.get("amount")
        try:
            amount = int(amount_raw)
        except (TypeError, ValueError):
            return Response(
                {"status": "error", "message": "Некорректная сумма перевода"},
                status=400,
            )
        if amount < 1:
            return Response(
                {"status": "error", "message": "Минимальная сумма перевода — 1 кредит"},
                status=400,
            )

        if not recipient_raw:
            return Response(
                {"status": "error", "message": "Укажите получателя"},
                status=400,
            )

        # Ответ «не найден» нужен тому, кто ошибся в адресе, но им же можно перебирать,
        # какие почты зарегистрированы. Двадцати промахов в час человеку хватает.
        misses_key = f"transfer_miss:{sender.pk}"
        if int(cache.get(misses_key) or 0) >= 20:
            return Response(
                {"status": "error", "error_code": "too_many_misses",
                 "message": "Слишком много неверных получателей. Попробуйте через час."},
                status=429,
            )

        # Резолв получателя: email(iexact) | username(iexact) | pk(если digit).
        recipient = (
            User.objects.filter(email__iexact=recipient_raw).first()
            or User.objects.filter(username__iexact=recipient_raw).first()
        )
        if not recipient and recipient_raw.isdigit():
            recipient = User.objects.filter(pk=int(recipient_raw)).first()

        if not recipient:
            cache.add(misses_key, 0, timeout=3600)
            try:
                cache.incr(misses_key)
            except ValueError:
                cache.set(misses_key, 1, timeout=3600)
            return Response(
                {"status": "error", "message": "Получатель не найден"},
                status=400,
            )
        if not getattr(recipient, "is_active", True):
            return Response(
                {"status": "error", "message": "Аккаунт получателя неактивен"},
                status=400,
            )
        if recipient.pk == sender.pk:
            return Response(
                {"status": "error", "message": "Нельзя переводить кредиты самому себе"},
                status=400,
            )

        from_label = _mask_user_label(sender)
        to_label = _mask_user_label(recipient)

        from plans.wallet import transferable_tokens

        try:
            with _tx.atomic():
                # Обе строки — под замок и всегда в одном порядке: встречные
                # переводы двух людей друг другу иначе ловили взаимную блокировку.
                list(User.objects.select_for_update()
                     .filter(pk__in=[sender.pk, recipient.pk]).order_by("pk"))
                allowed = transferable_tokens(sender)
                if amount > allowed and amount <= int(
                        User.objects.filter(pk=sender.pk).values_list("token_balance", flat=True)[0] or 0):
                    message = ("Переводить можно только купленные кредиты — подарочные "
                               "(ежедневные и приветственные бонусы, промокоды) остаются у вас. "
                               f"Сейчас можно перевести до {allowed}.")
                    # Резервы идущих генераций тоже уменьшают «можно перевести» —
                    # иначе текст винил бы одни подарочные кредиты.
                    from vstudio.reserve import total_reserved

                    if total_reserved(sender) > 0:
                        message = ("Часть кредитов ждёт оплаты за генерации, которые ещё идут, "
                                   "а подарочные переводить нельзя. "
                                   f"Сейчас можно перевести до {allowed}.")
                    return Response(
                        {"status": "error", "message": message, "transferable": allowed},
                        status=400,
                    )
                new_sender_balance = charge_tokens(
                    sender, amount, "transfer_out",
                    meta={"to_user_id": recipient.pk, "to_label": to_label, "comment": comment},
                )
                credit_tokens(
                    recipient, amount, "transfer_in",
                    meta={"from_user_id": sender.pk, "from_label": from_label, "comment": comment},
                )
        except InsufficientTokens:
            return Response(
                {"status": "error", "message": "Недостаточно кредитов"},
                status=400,
            )

        return Response({"ok": True, "balance": new_sender_balance}, status=200)


class TransferHistoryView(APIView):
    """GET — история переводов кредитов текущего пользователя (последние 100)."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from plans.models import TokenTransaction

        qs = (
            TokenTransaction.objects
            .filter(user=request.user, reason__in=["transfer_in", "transfer_out"])
            .order_by("-created_at")[:100]
        )
        items = []
        for tx in qs:
            meta = tx.meta if isinstance(tx.meta, dict) else {}
            direction = "in" if tx.reason == "transfer_in" else "out"
            counterparty = meta.get("from_label") if direction == "in" else meta.get("to_label")
            items.append({
                "date": tx.created_at,
                "direction": direction,
                "amount": abs(int(tx.delta or 0)),
                "counterparty": counterparty or "—",
                "comment": (meta.get("comment") or ""),
            })
        return Response(items, status=200)


class PromoInfoView(APIView):
    """GET ?code= — что даёт промокод из ссылки (баннер на странице входа).

    Отвечает только про действующие коды; про остальные — {"valid": false} без
    подробностей (нет «код есть, но истёк» — меньше пользы тому, кто перебирает).
    Не больше 30 запросов в минуту с адреса.
    """
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        from django.core.cache import cache
        from django.utils import timezone

        from plans.models import PromoCode

        ip = (request.META.get("HTTP_X_FORWARDED_FOR") or request.META.get("REMOTE_ADDR") or "").split(",")[0].strip()
        key = f"promo:info:{ip}"
        hits = cache.get(key, 0)
        if hits >= 30:
            return Response({"valid": False, "detail": "too_often"}, status=429)
        cache.set(key, hits + 1, 60)

        code = str(request.query_params.get("code") or "").strip().upper()[:40]
        promo = PromoCode.objects.filter(code=code, is_active=True).first() if code else None
        now = timezone.now()
        if (promo is None or (promo.expires_at and promo.expires_at <= now)
                or (promo.max_activations is not None and promo.used_count >= promo.max_activations)):
            return Response({"valid": False})
        if promo.kind == PromoCode.KIND_DISCOUNT:
            return Response({"valid": True, "kind": "discount", "code": promo.code,
                             "percent": int(promo.discount_percent or 0), "days": int(promo.discount_days or 0),
                             "new_users_only": bool(promo.new_users_only)})
        return Response({"valid": True, "kind": "credits", "code": promo.code,
                         "credits": int(promo.bonus_credits or 0), "new_users_only": bool(promo.new_users_only)})


class PromoActivateView(APIView):
    """POST — активация промокода (кредиты или скидка на покупку). Тело {code}."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from .services import activate_promo

        code = (str((request.data or {}).get("code") or "")).strip()
        if not code:
            return Response(
                {"status": "error", "message": "Введите промокод"},
                status=400,
            )
        # Код креатора (EsAI Creators) ничего не начисляет, а привязывает к
        # креатору. Интерфейсам en/kg нужен стабильный код ответа, а не русский
        # текст, поэтому помечаем такой ответ kind/code. Для обычного промокода
        # тело ошибки остаётся прежним байт в байт. Таким же остаётся и ответ
        # «не найден» на код креатора (программа выключена, креатор
        # заблокирован, превышен лимит попыток): пометка выдавала бы, что код
        # существует, тому, кто перебирает чужие коды.
        try:
            from creators.codes import creator_code_exists

            is_creator = bool(creator_code_exists(code))
        except Exception:
            is_creator = False
        ok, msg, credited = activate_promo(request.user, code)
        if not ok:
            body = {"status": "error", "message": msg}
            if is_creator:
                from .services import creator_promo_code

                client_code = creator_promo_code(msg)
                if client_code not in ("not_found", "error"):
                    body["kind"] = "creator"
                    body["code"] = client_code
            return Response(body, status=400)
        balance = int(getattr(request.user, "token_balance", 0) or 0)
        body = {"ok": True, "credited": credited, "balance": balance, "message": msg,
                "kind": "creator" if is_creator else "promo"}
        # Код со скидкой на покупку: кредитов нет — отдаём процент и срок, чтобы
        # интерфейс написал «скидка 15% до …», а не «начислено 0 кредитов».
        from plans.models import ExitDiscountOffer, PromoCode

        if PromoCode.objects.filter(code=code.strip().upper(), kind=PromoCode.KIND_DISCOUNT).exists():
            offer = ExitDiscountOffer.objects.filter(user=request.user, source="promo").first()
            if offer is not None:
                body["kind"] = "discount"
                body["discount"] = {"percent": offer.percent, "expires_at": offer.expires_at}
        return Response(body, status=200)
