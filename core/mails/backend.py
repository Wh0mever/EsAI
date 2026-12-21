# -*- coding: utf-8 -*-
"""Почтовый бэкенд с учётом: каждое письмо сайта попадает в часовой бюджет.

Сам ничего не отправляет — передаёт письмо настоящему бэкенду (MAIL_TRANSPORT_BACKEND)
и записывает, принял ли его хостинг. Стоит на уровне бэкенда, а не в местах отправки:
так в счёт попадает и письмо, которое добавят завтра.
Вид письма — атрибут mail_kind у сообщения (mails.budget.KINDS).
"""
from __future__ import annotations

import smtplib

from django.conf import settings
from django.core.mail import get_connection
from django.core.mail.backends.base import BaseEmailBackend

from . import budget

# Адрес с опечаткой: до хостинга письмо не дошло или он не знает такого ящика.
_BAD_ADDRESS = (smtplib.SMTPRecipientsRefused, ValueError)


class BudgetEmailBackend(BaseEmailBackend):
    def __init__(self, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently)
        self._inner = get_connection(settings.MAIL_TRANSPORT_BACKEND, fail_silently=fail_silently, **kwargs)

    def open(self):
        return self._inner.open()

    def close(self):
        return self._inner.close()

    def send_messages(self, email_messages):
        from .broadcast import is_quota_error

        sent = 0
        for message in email_messages or []:
            kind = getattr(message, "mail_kind", budget.INFO)
            try:
                accepted = self._inner.send_messages([message]) or 0
            except Exception as exc:
                outcome = ("quota" if is_quota_error(exc)
                           else "rejected" if isinstance(exc, _BAD_ADDRESS) else "error")
                budget.note(kind, outcome, str(exc))
                raise
            if accepted:
                budget.note(kind, "sent")
            sent += accepted
        return sent
