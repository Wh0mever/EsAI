# -*- coding: utf-8 -*-
"""Проверка здоровья сайта. Зовёт scripts/healthwatch.sh на сервере раз в пять минут.

  manage.py health_check                      показать сводку
  manage.py health_check --notify --host '{…}' проверить, сохранить данные сервера, сообщить о бедах
  manage.py health_check --say "текст"        просто отправить сообщение (проверка связи)
"""
import json

from django.core.management.base import BaseCommand

from adminapi import health


class Command(BaseCommand):
    help = "Проверяет, что сайт работает, и сообщает о неполадках"

    def add_arguments(self, parser):
        parser.add_argument("--notify", action="store_true")
        parser.add_argument("--host", default="")
        parser.add_argument("--say", default="")

    def handle(self, *args, **opts):
        if opts["say"]:
            self.stdout.write(json.dumps(health.send_alert("EsAI", opts["say"], without_db=True)))
            return
        host = None
        if opts["host"]:
            try:
                host = json.loads(opts["host"])
            except ValueError:
                self.stderr.write("host: не JSON, пропускаю")
        report = health.collect(host if isinstance(host, dict) else None)
        for row in report["checks"]:
            if row["level"] != health.OK or not opts["notify"]:
                self.stdout.write(f"{row['level']:4} {row['title']}: {row['text']}")
        if opts["notify"]:
            self.stdout.write(f"{report['level']} {health.notify(report)}")
