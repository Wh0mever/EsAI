from django.db import models
from django.contrib.auth import get_user_model
from django.core.validators import validate_email

User = get_user_model()


# ===== Simplified mailer =====

class MailContext(models.Model):
    name = models.CharField(max_length=200)
    data = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "JSON-контекст. Правила рендера: каждый ключ — новая строка.\n"
            "Если в ключе есть 'title' — строка становится заголовком.\n"
            "Если в ключе есть 'link' — значение объект {href, text}.\n"
            "Если в ключе есть 'list' — значение список или объект элементов.\n"
            "Порядок вывода соответствует порядку ключей."
        ),
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "id"]
        verbose_name = "Почтовый контекст"
        verbose_name_plural = "Почтовые контексты"

    def __str__(self):
        return self.name


class SimpleMail(models.Model):
    name = models.CharField(max_length=200, help_text="Внутреннее имя рассылки")
    subject = models.CharField(max_length=255)
    context = models.ForeignKey(MailContext, null=True, blank=True, on_delete=models.SET_NULL, related_name="mails")

    # Режим рассылки
    send_to_all = models.BooleanField(default=False, help_text="Отправить всем активным пользователям")
    recipients = models.ManyToManyField(
        User,
        blank=True,
        related_name="simple_mail_recipients",
        help_text="Выберите конкретных пользователей для отправки (используется, если не включено 'Отправить всем').",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    last_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "id"]
        verbose_name = "Простое письмо"
        verbose_name_plural = "Простые письма"

    def __str__(self):
        return self.name

    def build_recipients(self) -> list[str]:
        if self.send_to_all:
            qs = User.objects.filter(is_active=True).exclude(email__isnull=True).exclude(email="")
            users = [u.email.lower() for u in qs]
            return sorted(set(users))
        # иначе — выбранные пользователи из M2M
        qs = (self.recipients.all() if self.pk else User.objects.none())
        emails = [u.email.lower() for u in qs if u.email]
        return sorted(set(emails))


# ===== Рассылки из новой админки (admin-new → «Рассылки») =====
#
# Одна рассылка = письмо на почту, уведомление на сайте (users.Notification) и пуш —
# в любом сочетании. Получатели «замораживаются» при запуске строками BroadcastRecipient:
# отправка идёт порциями (лимиты почты хостинга), а после перезапуска воркера
# продолжается с того же места и никому не уходит дважды. Логика — mails/broadcast.py.


class Broadcast(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Черновик"
        SENDING = "sending", "Идёт отправка"
        PAUSED = "paused", "Пауза"
        DONE = "done", "Завершена"
        CANCELLED = "cancelled", "Отменена"

    name = models.CharField(max_length=200, blank=True, default="", verbose_name="Название (для себя)")
    channels = models.JSONField(default=list, blank=True, verbose_name="Каналы")  # ["email", "site", "push"]
    subject = models.CharField(max_length=200, blank=True, default="", verbose_name="Тема / заголовок")
    body = models.TextField(blank=True, default="", verbose_name="Текст")
    button_text = models.CharField(max_length=60, blank=True, default="", verbose_name="Текст кнопки")
    button_url = models.CharField(max_length=500, blank=True, default="", verbose_name="Ссылка кнопки")
    audience = models.JSONField(default=dict, blank=True, verbose_name="Кому")

    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT, db_index=True,
                              verbose_name="Статус")
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="mail_broadcasts", verbose_name="Автор")
    started_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="mail_broadcasts_started", verbose_name="Кто запустил")
    notification = models.ForeignKey("users.Notification", null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="broadcasts", verbose_name="Уведомление на сайте")
    site_total = models.PositiveIntegerField(default=0, verbose_name="Уведомлений на сайте")
    # Запуск автоматической рассылки (AutoMailing): в общем списке рассылок такие не
    # показываются, сводка по ним — в карточке автонапоминания.
    automation = models.ForeignKey("mails.AutoMailing", null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="broadcasts", verbose_name="Автоматическая рассылка")
    last_error = models.TextField(blank=True, default="", verbose_name="Последняя ошибка")
    fail_streak = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    last_tick_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "Рассылка"
        verbose_name_plural = "Рассылки"

    def __str__(self):
        return self.name or self.subject or f"Рассылка #{self.pk}"


class BroadcastRecipient(models.Model):
    class Channel(models.TextChoices):
        EMAIL = "email", "Почта"
        PUSH = "push", "Пуш"

    class Status(models.TextChoices):
        PENDING = "pending", "Ждёт"
        SENT = "sent", "Отправлено"
        FAILED = "failed", "Не ушло"
        SKIPPED = "skipped", "Пропущено"

    broadcast = models.ForeignKey(Broadcast, on_delete=models.CASCADE, related_name="recipients")
    channel = models.CharField(max_length=8, choices=Channel.choices)
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    email = models.CharField(max_length=254, blank=True, default="")
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    error = models.CharField(max_length=300, blank=True, default="")
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Получатель рассылки"
        verbose_name_plural = "Получатели рассылки"
        indexes = [
            models.Index(fields=["broadcast", "channel", "status"], name="mails_bcr_progress"),
            models.Index(fields=["channel", "status", "sent_at"], name="mails_bcr_daily"),
        ]


class MailUnsubscribe(models.Model):
    """Адрес отписался от рассылок. Письма с кодом входа и о покупках это не трогает."""

    email = models.CharField(max_length=254, unique=True)
    source = models.CharField(max_length=16, blank=True, default="")  # link / one-click / admin
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Отписка от рассылок"
        verbose_name_plural = "Отписки от рассылок"

    def __str__(self):
        return self.email


# ===== Автоматические рассылки (admin-new → «Рассылки» → «Автонапоминание новичкам») =====
#
# Пока одна: человек зарегистрировался, прошло N часов, а он ещё ничего не создал
# (просьба Fara 05.12.2026 — уведомления, которые вовлекают). Задача раз в час
# собирает таких людей и запускает обычную Broadcast с automation=…: те же лимиты
# почты, отписка и пуши. Кому ушло — AutoMailingSent, каждому один раз.
# Логика — mails/auto.py. По умолчанию выключено: включает главный администратор.

class AutoMailing(models.Model):
    KIND_IDLE_NEWCOMER = "idle_newcomer"
    KIND_CHOICES = ((KIND_IDLE_NEWCOMER, "Новичок ещё ничего не создал"),)

    kind = models.CharField(max_length=32, unique=True, choices=KIND_CHOICES, verbose_name="Что за рассылка")
    is_enabled = models.BooleanField(default=False, verbose_name="Включена")
    delay_hours = models.PositiveSmallIntegerField(default=24, verbose_name="Через сколько часов после регистрации")
    channels = models.JSONField(default=list, blank=True, verbose_name="Каналы")
    subject = models.CharField(max_length=200, blank=True, default="", verbose_name="Тема / заголовок")
    body = models.TextField(blank=True, default="", verbose_name="Текст")
    button_text = models.CharField(max_length=60, blank=True, default="", verbose_name="Текст кнопки")
    button_url = models.CharField(max_length=500, blank=True, default="", verbose_name="Ссылка кнопки")
    last_run_at = models.DateTimeField(null=True, blank=True, verbose_name="Последний запуск с получателями")
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                   verbose_name="Кто менял")

    class Meta:
        verbose_name = "Автоматическая рассылка"
        verbose_name_plural = "Автоматические рассылки"

    def __str__(self):
        return self.get_kind_display()


class AutoMailingSent(models.Model):
    """Человеку ушла автоматическая рассылка — второй раз та же не придёт."""

    automation = models.ForeignKey(AutoMailing, on_delete=models.CASCADE, related_name="sent")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="+")
    broadcast = models.ForeignKey(Broadcast, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    sent_at = models.DateTimeField(db_index=True)

    class Meta:
        verbose_name = "Получатель автоматической рассылки"
        verbose_name_plural = "Получатели автоматических рассылок"
        constraints = [
            models.UniqueConstraint(fields=["automation", "user"], name="mails_autosent_once"),
        ]


class MailSendLog(models.Model):
    """Одна попытка отправить письмо — любое, не только рассылку (см. mails/budget.py).

    По этим строкам считается часовой остаток: хостинг считает письма так же —
    скользящим окном в 60 минут. Адресов и текста здесь нет намеренно.
    """

    class Outcome(models.TextChoices):
        SENT = "sent", "Принято"
        QUOTA = "quota", "Отказ: лимит писем"
        ERROR = "error", "Отказ: другое"
        REJECTED = "rejected", "Неверный адрес"

    # Письмо не ушло по вине почты, а не из-за опечатки в адресе.
    LOST = ("quota", "error")

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    kind = models.CharField(max_length=8, verbose_name="Вид письма")
    outcome = models.CharField(max_length=8, choices=Outcome.choices, verbose_name="Итог")
    error = models.CharField(max_length=300, blank=True, default="", verbose_name="Ответ почтового сервера")

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "Отправка письма"
        verbose_name_plural = "Отправки писем"

    def __str__(self):
        return f"{self.kind} · {self.outcome}"
