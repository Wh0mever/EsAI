"""«Рассылки» в новой админке: письмо, уведомление на сайте и пуш одним окном.

  GET    mailing/                 список рассылок + лимиты почты
  POST   mailing/                 новый черновик
  POST   mailing/audience/        сколько получателей по каждому каналу для условий {audience}
  POST   mailing/preview/         HTML письма по полям {subject, body, button_text, button_url}
  GET    mailing/<id>/            одна рассылка с прогрессом
  PATCH  mailing/<id>/            поправить черновик
  DELETE mailing/<id>/            удалить черновик (запущенные не удаляются)
  POST   mailing/<id>/test/       пробная отправка себе {email}
  POST   mailing/<id>/start/      запустить — только главный администратор
  POST   mailing/<id>/cancel/     остановить отправку писем и пушей
  POST   mailing/<id>/resume/     продолжить после паузы — только главный администратор
  GET    mailing/auto/            автонапоминание новичкам: настройки, сводка, последние запуски
  PATCH  mailing/auto/            поменять (включить, текст, задержку) — только главный администратор
  POST   mailing/auto/test/       пробная отправка себе текущего текста автонапоминания {email}
  PATCH  mailing/limits/          сколько писем в час принимает хостинг {hourly_limit} — только главный администратор

Логика — mails/broadcast.py; здесь разбор запроса и ответ.
"""
from __future__ import annotations

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.response import Response

from mails import auto
from mails import broadcast as bc
from mails.models import Broadcast

from .permissions import IsSuperuser
from .views import StaffAPIView


def _body(request) -> dict:
    data = getattr(request, "data", None)
    return data if hasattr(data, "get") else {}


def _error(exc: bc.BroadcastError, code=status.HTTP_400_BAD_REQUEST) -> Response:
    return Response({"error": exc.code, "detail": exc.message}, status=code)


class MailingListView(StaffAPIView):
    def get(self, request):
        # Запуски автонапоминания — в его карточке, не в общем списке.
        items = Broadcast.objects.filter(automation__isnull=True).select_related("created_by", "started_by")[:100]
        return Response({
            "items": [bc.row(b) for b in items],
            "limits": bc.limits_payload(),
            # Запускать и продолжать рассылку может только главный администратор.
            "can_start": bool(request.user.is_superuser),
        })

    def post(self, request):
        data = _body(request)
        try:
            fields = bc.clean_content({"channels": ["email", "site"], "audience": {"kind": "all"}, **data})
        except bc.BroadcastError as exc:
            return _error(exc)
        b = Broadcast.objects.create(created_by=request.user, **fields)
        return Response(bc.row(b), status=status.HTTP_201_CREATED)


class MailingLimitsView(StaffAPIView):
    """Часовой лимит хостинга (mails/budget.py). Подняли на хостинге — меняем здесь, без выкладки."""

    permission_classes = [IsSuperuser]

    def patch(self, request):
        from audit.services import log_admin_action
        from mails import budget

        from .runtime import set_runtime

        raw = _body(request).get("hourly_limit")
        try:
            value = 0 if isinstance(raw, bool) else int(raw)
        except (TypeError, ValueError):
            value = 0
        if not 1 <= value <= budget.LIMIT_MAX:
            return Response({"error": "hourly_limit", "detail": f"Лимит писем в час — целое от 1 до {budget.LIMIT_MAX}"},
                            status=status.HTTP_400_BAD_REQUEST)
        before = budget.hourly_limit()
        set_runtime(budget.LIMIT_KEY, value)
        log_admin_action(request.user, "broadcast.hourly_limit", request=request,
                         before={"hourly_limit": before}, after={"hourly_limit": value})
        return Response(bc.limits_payload())


class MailingAudienceView(StaffAPIView):
    def post(self, request):
        try:
            return Response(bc.audience_counts(_body(request).get("audience") or {}))
        except bc.BroadcastError as exc:
            return _error(exc)


class MailingPreviewView(StaffAPIView):
    def post(self, request):
        data = _body(request)
        try:
            fields = bc.clean_content(
                {k: data.get(k) for k in ("subject", "body", "button_text", "button_url")}, partial=True)
        except bc.BroadcastError as exc:
            return _error(exc)
        html_out, text_out = bc.render_email(
            fields.get("subject") or "Тема письма",
            fields.get("body") or "Текст письма",
            fields.get("button_text") or "",
            fields.get("button_url") or "",
            unsub_url="#",
        )
        return Response({"html": html_out, "text": text_out})


class MailingDetailView(StaffAPIView):
    def get(self, request, pk):
        return Response(bc.row(get_object_or_404(Broadcast, pk=pk)))

    def patch(self, request, pk):
        b = get_object_or_404(Broadcast, pk=pk)
        if b.status != Broadcast.Status.DRAFT:
            return Response({"error": "not_draft", "detail": "Запущенную рассылку менять нельзя"},
                            status=status.HTTP_409_CONFLICT)
        try:
            fields = bc.clean_content(_body(request), partial=True)
        except bc.BroadcastError as exc:
            return _error(exc)
        for k, v in fields.items():
            setattr(b, k, v)
        b.save()
        return Response(bc.row(b))

    def delete(self, request, pk):
        b = get_object_or_404(Broadcast, pk=pk)
        if b.status != Broadcast.Status.DRAFT:
            return Response({"error": "not_draft", "detail": "Удалить можно только черновик"},
                            status=status.HTTP_409_CONFLICT)
        b.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MailingTestView(StaffAPIView):
    def post(self, request, pk):
        b = get_object_or_404(Broadcast, pk=pk)
        email = str(_body(request).get("email") or getattr(request.user, "email", "") or "")
        try:
            result = bc.send_test(b, request.user, email)
        except bc.BroadcastError as exc:
            return _error(exc)
        except Exception as exc:  # noqa: BLE001 — показать человеку, что ответила почта
            return Response({"error": "send_failed", "detail": f"Почта не приняла письмо: {exc}"[:300]},
                            status=status.HTTP_502_BAD_GATEWAY)
        return Response({"ok": True, "result": result})


class MailingStartView(StaffAPIView):
    permission_classes = [IsSuperuser]

    def post(self, request, pk):
        b = get_object_or_404(Broadcast, pk=pk)
        try:
            b = bc.start(b, request.user, request=request)
        except bc.BroadcastError as exc:
            return _error(exc, status.HTTP_409_CONFLICT if exc.code == "not_draft" else status.HTTP_400_BAD_REQUEST)
        return Response(bc.row(b))


class MailingCancelView(StaffAPIView):
    def post(self, request, pk):
        b = get_object_or_404(Broadcast, pk=pk)
        try:
            b = bc.cancel(b, request.user, request=request)
        except bc.BroadcastError as exc:
            return _error(exc, status.HTTP_409_CONFLICT)
        return Response(bc.row(b))


class MailingResumeView(StaffAPIView):
    permission_classes = [IsSuperuser]

    def post(self, request, pk):
        b = get_object_or_404(Broadcast, pk=pk)
        try:
            b = bc.resume(b, request.user, request=request)
        except bc.BroadcastError as exc:
            return _error(exc, status.HTTP_409_CONFLICT)
        return Response(bc.row(b))


class MailingAutoView(StaffAPIView):
    """Автонапоминание новичкам (mails/auto.py): смотреть могут все сотрудники, менять — главный."""

    def get(self, request):
        return Response(auto.payload(auto.config(), request.user))

    def patch(self, request):
        if not request.user.is_superuser:
            return Response({"error": "forbidden", "detail": "Менять автонапоминание может только главный администратор"},
                            status=status.HTTP_403_FORBIDDEN)
        try:
            cfg = auto.update(auto.config(), _body(request), request.user, request=request)
        except bc.BroadcastError as exc:
            return _error(exc)
        return Response(auto.payload(cfg, request.user))


class MailingAutoTestView(StaffAPIView):
    def post(self, request):
        email = str(_body(request).get("email") or getattr(request.user, "email", "") or "")
        try:
            result = auto.send_test(auto.config(), request.user, email)
        except bc.BroadcastError as exc:
            return _error(exc)
        except Exception as exc:  # noqa: BLE001 — показать человеку, что ответила почта
            return Response({"error": "send_failed", "detail": f"Почта не приняла письмо: {exc}"[:300]},
                            status=status.HTTP_502_BAD_GATEWAY)
        return Response({"ok": True, "result": result})
