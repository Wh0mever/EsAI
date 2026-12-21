from django.conf import settings
from django.db import models


class EventType(models.TextChoices):
    ERROR_OPENROUTER = "error_openrouter", "Ошибка OpenRouter"
    ERROR_FREEDOMPAY = "error_freedompay", "Ошибка FreedomPay"
    ERROR_SERVER = "error_server", "Ошибка сервера"
    LOGIN = "login", "Вход"
    PAYMENT = "payment", "Оплата"
    MODEL_USAGE = "model_usage", "Использование модели"
    TOKEN_SPEND = "token_spend", "Списание токенов"
    OTHER = "other", "Другое"


class EventLevel(models.TextChoices):
    INFO = "info", "Info"
    WARNING = "warning", "Warning"
    ERROR = "error", "Error"


class EventLog(models.Model):
    """Централизованный журнал событий системы (ТЗ 9/18).

    Append-only: пишется через audit.services.log_event, не редактируется
    из админки. Используется и как источник метрик дашборда.
    """

    type = models.CharField(
        max_length=32,
        choices=EventType.choices,
        default=EventType.OTHER,
        db_index=True,
        verbose_name="Тип события",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="event_logs",
        verbose_name="Пользователь",
    )
    message = models.TextField(blank=True, verbose_name="Сообщение")
    meta = models.JSONField(null=True, blank=True, verbose_name="Метаданные")
    level = models.CharField(
        max_length=10,
        choices=EventLevel.choices,
        default=EventLevel.INFO,
        verbose_name="Уровень",
    )
    created_at = models.DateTimeField(
        auto_now_add=True, db_index=True, verbose_name="Создано"
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["type", "created_at"]),
            models.Index(fields=["created_at"]),
        ]
        verbose_name = "Событие (лог)"
        verbose_name_plural = "События (логи)"

    def __str__(self) -> str:
        return f"[{self.created_at:%Y-%m-%d %H:%M}] {self.type} ({self.level})"


class SignupDevice(models.Model):
    """Слепок сессии регистрации/входа (антифрод v1, ТЗ 4.3).

    Пишется при создании нового аккаунта (email-OTP/соц-вход). По набору
    записей за окно 24ч считаем многоаккаунтность с одного устройства/IP,
    чтобы притормозить выдачу welcome-бонуса фейкам.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="signup_devices",
        verbose_name="Пользователь",
    )
    ip = models.GenericIPAddressField(null=True, blank=True, verbose_name="IP-адрес")
    subnet = models.CharField(
        max_length=64,
        blank=True,
        verbose_name="Подсеть (/24)",
    )
    user_agent = models.TextField(blank=True, verbose_name="User-Agent")
    fingerprint = models.CharField(
        max_length=128,
        blank=True,
        db_index=True,
        verbose_name="Отпечаток устройства",
    )
    created_at = models.DateTimeField(
        auto_now_add=True, db_index=True, verbose_name="Создано"
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["ip"]),
            models.Index(fields=["created_at"]),
            # Антифрод-проверка (users/antifraud.py::decide_welcome_bonus) фильтрует
            # именно по этой паре на каждой регистрации — составной индекс покрывает
            # запрос целиком вместо range-scan по created_at + фильтрации без индекса.
            models.Index(fields=["fingerprint", "created_at"]),
        ]
        verbose_name = "Слепок устройства (регистрация)"
        verbose_name_plural = "Слепки устройств (регистрация)"

    def __str__(self) -> str:
        return f"[{self.created_at:%Y-%m-%d %H:%M}] {self.ip or '-'} ({self.subnet or '-'})"


class PendingBonusStatus(models.TextChoices):
    PENDING = "pending", "Ожидает"
    APPROVED = "approved", "Начислен"
    REJECTED = "rejected", "Отклонён"


class PendingBonus(models.Model):
    """Отложенный welcome-бонус (антифрод v1, ТЗ 4.3).

    Когда регистрация выглядит подозрительной (многоаккаунтность с одного
    IP/подсети/устройства), бонус не выдаётся сразу, а кладётся в очередь на
    24ч. Позже крон (users.tasks.process_pending_bonuses) начисляет его, если
    запись всё ещё в статусе pending и наступило available_at.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="pending_bonuses",
        verbose_name="Пользователь",
    )
    amount = models.BigIntegerField(verbose_name="Сумма (токены)")
    reason = models.CharField(
        max_length=32,
        default="welcome",
        verbose_name="Причина",
    )
    status = models.CharField(
        max_length=16,
        choices=PendingBonusStatus.choices,
        default=PendingBonusStatus.PENDING,
        db_index=True,
        verbose_name="Статус",
    )
    available_at = models.DateTimeField(verbose_name="Доступно с")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Создано")
    decided_at = models.DateTimeField(null=True, blank=True, verbose_name="Решено")
    ip = models.GenericIPAddressField(null=True, blank=True, verbose_name="IP-адрес")
    meta = models.JSONField(null=True, blank=True, verbose_name="Метаданные")

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Отложенный бонус"
        verbose_name_plural = "Отложенные бонусы"
        constraints = [
            # Идемпотентность welcome-бонуса (#35): не больше одной записи на
            # (пользователь, причина). Реально reason всегда 'welcome'. Делает
            # get_or_create в antifraud гонко-безопасным (ловит IntegrityError).
            models.UniqueConstraint(
                fields=["user", "reason"], name="uniq_pendingbonus_user_reason"
            ),
        ]

    def __str__(self) -> str:
        return f"PendingBonus(user={self.user_id}, {self.amount}, {self.status})"


# Коды действий журнала администратора — других значений action не бывает.
# Список закрытый: по коду сверяются инварианты (creators_check) и фильтр журнала.
ADMIN_ACTIONS = frozenset({
    "application.approve", "application.reject", "application.block", "application.unblock",
    "creator.level_change", "creator.block", "creator.unblock", "creator.code_set",
    "creator.code_change",
    # Адрес выплаты меняет сам креатор: actor — его собственный пользователь.
    "creator.payout_address_change",
    "publication.approve", "publication.reject",
    "referral.rebind", "referral.clear_suspect",
    "commission.void", "commission.release", "commission.restore",
    "withdrawal.approve", "withdrawal.reject", "withdrawal.mark_paid", "withdrawal.fix_txid",
    "withdrawal.reopen",
    "credits.grant", "level.edit",
    # Настройки программы и ручной курс сом -> доллар.
    "settings.edit",
    "payment.mark_refunded",
    # Рассылки из новой админки (письмо / уведомление на сайте / пуш).
    "broadcast.start", "broadcast.cancel", "broadcast.resume",
    # Автонапоминание новичкам: включение, выключение, текст, задержка.
    "broadcast.auto_edit",
    # Почта: сколько писем в час принимает хостинг (mails/budget.py).
    "broadcast.hourly_limit",
})


class AdminActionLog(models.Model):
    """Журнал ручных действий администратора (программа Creators, платежи, настройки).

    Пишется через audit.services.log_admin_action в той же транзакции, что и
    само действие: не записался журнал — откатилось и действие. Append-only:
    строку нельзя ни изменить, ни удалить.
    """

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="admin_action_logs",
        verbose_name="Кто сделал",
    )
    action = models.CharField(max_length=48, db_index=True, verbose_name="Действие")
    # "<app_label>.<model_name>" и pk объекта, над которым совершено действие.
    target_type = models.CharField(max_length=64, blank=True, default="", verbose_name="Тип объекта")
    target_id = models.CharField(max_length=64, blank=True, default="", verbose_name="ID объекта")
    creator = models.ForeignKey(
        "creators.Creator",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="action_logs",
        verbose_name="Креатор",
    )
    before = models.JSONField(default=dict, blank=True, verbose_name="Было")
    after = models.JSONField(default=dict, blank=True, verbose_name="Стало")
    reason = models.TextField(blank=True, default="", verbose_name="Причина")
    ip = models.GenericIPAddressField(null=True, blank=True, verbose_name="IP-адрес")
    created_at = models.DateTimeField(
        auto_now_add=True, db_index=True, verbose_name="Создано"
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["creator", "created_at"], name="audit_aal_creator"),
            models.Index(fields=["actor", "created_at"], name="audit_aal_actor"),
            models.Index(fields=["target_type", "target_id"], name="audit_aal_target"),
        ]
        verbose_name = "Действие администратора"
        verbose_name_plural = "Действия администраторов"

    def __str__(self) -> str:
        return f"[{self.created_at:%Y-%m-%d %H:%M}] {self.action} ({self.actor_id})"

    def save(self, *args, **kwargs):
        if self.pk:
            raise RuntimeError("AdminActionLog is append-only")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("AdminActionLog is append-only")


class ActivitySource(models.TextChoices):
    LIVE = "live", "Живой учёт"
    HISTORY = "history", "Восстановлено из истории"


class UserActivityDay(models.Model):
    """Человек был на сайте в этот день (местная дата Бишкека) — отчёт «Возвраты».

    Одна строка на пару (пользователь, день); строки только добавляются через
    bulk_create(ignore_conflicts=True). Первая записанная строка остаётся:
    «live» поверх «history» не переписываем — для подсчёта откуда пришла
    строка не важно, а лишняя запись на каждый заход стоила бы дороже.
    Пишется для всех, включая сотрудников: кого не считать, решает отчёт.
    """

    # Без ограничения FK в базе: проверка FK при вставке берёт блокировку
    # строки пользователя (FOR KEY SHARE), а кошелёк держит её FOR UPDATE до
    # конца своей вью — запись дня ждала бы чужое списание, задерживая ответ.
    # Удаление пользователя всё равно уносит его строки (CASCADE делает Django),
    # а отчёт строки неизвестных пользователей пропускает.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        db_constraint=False,
        # Отдельный индекс не нужен: уникальность (user, day) начинается с user.
        db_index=False,
        related_name="activity_days",
        verbose_name="Пользователь",
    )
    day = models.DateField(verbose_name="День (Бишкек)")
    source = models.CharField(
        max_length=16,
        choices=ActivitySource.choices,
        default=ActivitySource.LIVE,
        verbose_name="Откуда",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Записано")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "day"], name="uniq_activityday_user_day"),
        ]
        indexes = [
            # Досинхронизация перед отчётом считает строки последних дней
            # (day >= since), отчёт берёт самый ранний день — без индекса оба
            # читали бы таблицу целиком.
            models.Index(fields=["day"], name="audit_uad_day"),
        ]
        verbose_name = "День активности"
        verbose_name_plural = "Дни активности"

    def __str__(self) -> str:
        return f"{self.user_id} @ {self.day:%Y-%m-%d} ({self.source})"
