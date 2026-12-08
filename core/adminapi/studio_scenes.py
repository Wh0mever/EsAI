"""Сцены мультстудии в панели: библиотека, которую владелец ведёт сам.

  GET    studio/scenes/?section=&audience=&published=&pick=&q=   сцены, разделы, справочники
  POST   studio/scenes/                                           новая сцена (JSON)
  GET    studio/scenes/<id>/                                      одна сцена (опрос сборки превью)
  PATCH  studio/scenes/<id>/                                      поправить, опубликовать, снять
  DELETE studio/scenes/<id>/                                      удалить, если её никто не взял
  POST   studio/scenes/<id>/preview/                              ролик превью (multipart, file)
  POST   studio/scenes/<id>/preview/rebuild/                      собрать копии превью заново
  GET    studio/sections/                                         разделы библиотеки
  POST   studio/sections/                                         новый раздел
  PATCH  studio/sections/<id>/                                    поправить, порядок, скрыть

ТЗ «300 сцен» (08.12.2026):
  GET    studio/scenes/?stage=&tag=&technique=&untagged=&sort=    + этап, рубрика, приём, сортировка
  GET    studio/scenes/check/?title=&slug=&exclude=               код свободен? похожие названия
  POST   studio/scenes/bulk/                                      {ids, action, tag_ids?, technique_id?}
  GET    studio/scenes/export/?format=csv|json&<фильтры списка>   выгрузка
  POST   studio/scenes/import/                                    multipart file + dry_run=1|0
  GET    studio/tags/                                             форматы, темы, подтемы, приёмы
  POST   studio/tags/                                             новая рубрика
  PATCH  studio/tags/<id>/                                        поправить, порядок, скрыть, перенести
  DELETE studio/tags/<id>/                                        удалить, если её нет ни у одной сцены

Только staff. Проверка полей, журнал действий и сборка превью — в
cartoon.panel; здесь только разбор запроса и форма ответа. Отказы — телом
{"detail": "<текст>"}, как у остальной панели.
"""
from __future__ import annotations

from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from cartoon import catalog, panel

from .views import StaffAPIView


def _body(request) -> dict:
    data = getattr(request, "data", None)
    return data if hasattr(data, "get") else {}


def _sections_payload() -> dict:
    return {
        "sections": panel.sections_rows(),
        "audiences": [{"key": key, "label": label} for key, label in panel.AUDIENCES],
        "aspects": list(panel.STUDIO_ASPECTS),
        "limits": panel.limits(),
        # ТЗ «300 сцен»: рубрики для формы и фильтров, этапы, массовые действия.
        "tags": panel.tags_rows(),
        "stages": [{"key": key, "label": label} for key, label in panel.STAGES],
        "bulk_actions": [{"key": key, "label": label} for key, label in catalog.BULK_ACTIONS.items()],
    }


class StudioScenesView(StaffAPIView):
    """GET — сцены библиотеки с фильтрами и всё, что нужно форме; POST — новая сцена."""

    def get(self, request):
        qs = panel.filter_scenes(panel.scenes_qs(), request.query_params)
        results = panel.scene_rows(qs)
        return Response({"count": len(results), "results": results, **_sections_payload()})

    def post(self, request):
        preset = panel.create_scene(_body(request), actor=request.user, request=request)
        return Response(panel.scene_row(panel.get_scene(preset.pk)),
                        status=status.HTTP_201_CREATED)


class StudioSceneCheckView(StaffAPIView):
    """GET ?title=&slug=&exclude= — свободен ли код и есть ли сцены с похожим названием."""

    def get(self, request):
        return Response(catalog.check_scene(request.query_params))


class StudioScenesBulkView(StaffAPIView):
    """POST {ids, action, tag_ids?, technique_id?} — одно действие над многими сценами."""

    def post(self, request):
        return Response(catalog.bulk_scenes(_body(request), actor=request.user, request=request))


class StudioScenesExportView(StaffAPIView):
    """GET ?format=csv|json + фильтры списка — файл со сценами (рубрики — кодами и названиями)."""

    def perform_content_negotiation(self, request, force=False):
        # ?format= DRF читает как выбор рендерера: на «csv» его нет — был бы 404 до входа во вью.
        # Ответ здесь — готовый файл (HttpResponse), рендерер ему не нужен.
        return super().perform_content_negotiation(request, force=True)

    def get(self, request):
        fmt = str(request.query_params.get("format") or "csv").lower()
        if fmt not in ("csv", "json"):
            raise panel.PanelError("Формат: csv или json")
        rows = catalog.export_rows(panel.filter_scenes(panel.scenes_qs(), request.query_params))
        stamp = timezone.localtime().strftime("%Y%m%d-%H%M")
        if fmt == "json":
            body, ctype = catalog.export_json(rows), "application/json; charset=utf-8"
        else:
            body, ctype = catalog.export_csv(rows), "text/csv; charset=utf-8"
        response = HttpResponse(body, content_type=ctype)
        response["Content-Disposition"] = f'attachment; filename="esai-scenes-{stamp}.{fmt}"'
        return response


class StudioScenesImportView(StaffAPIView):
    """POST multipart file=<csv|json>, dry_run=1|0 — обновить сцены по коду, новые — черновиками."""

    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        dry_run = str(request.data.get("dry_run", "1")).strip().lower() not in ("0", "false", "")
        report = catalog.import_scenes(request.FILES.get("file"), dry_run=dry_run, actor=request.user,
                                       request=request)
        return Response(report)


class StudioTagsView(StaffAPIView):
    """GET — все рубрики (и скрытые) со счётчиками; POST — новая рубрика."""

    def get(self, request):
        return Response({"results": panel.tags_rows()})

    def post(self, request):
        tag = panel.create_tag(_body(request), actor=request.user, request=request)
        return Response(_tag(tag.pk), status=status.HTTP_201_CREATED)


class StudioTagView(StaffAPIView):
    """PATCH — название, значок, порядок, показ, категория подтемы; DELETE — если не используется."""

    def patch(self, request, pk):
        tag = panel.edit_tag(panel.get_tag(pk), _body(request), actor=request.user, request=request)
        return Response(_tag(tag.pk))

    def delete(self, request, pk):
        panel.delete_tag(panel.get_tag(pk), actor=request.user, request=request)
        return Response(status=status.HTTP_204_NO_CONTENT)


def _tag(pk) -> dict:
    return next(row for row in panel.tags_rows() if row["id"] == pk)


class StudioSceneView(StaffAPIView):
    """GET — одна сцена; PATCH — поправить (is_active — публикация); DELETE — удалить."""

    def get(self, request, pk):
        return Response(panel.scene_row(panel.get_scene(pk)))

    def patch(self, request, pk):
        preset = panel.edit_scene(panel.get_scene(pk), _body(request), actor=request.user,
                                  request=request)
        return Response(panel.scene_row(preset))

    def delete(self, request, pk):
        panel.delete_scene(panel.get_scene(pk), actor=request.user, request=request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class StudioScenePreviewView(StaffAPIView):
    """POST multipart file=<mp4> — новый ролик превью; копии собираются в фоне."""

    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, pk):
        preset = panel.upload_preview(panel.get_scene(pk), request.FILES.get("file"),
                                      actor=request.user, request=request)
        return Response(panel.scene_row(panel.get_scene(preset.pk)),
                        status=status.HTTP_202_ACCEPTED)


class StudioScenePreviewRebuildView(StaffAPIView):
    """POST — собрать лёгкую копию, обложку и миниатюру заново из текущего ролика."""

    def post(self, request, pk):
        preset = panel.rebuild_preview(panel.get_scene(pk))
        return Response(panel.scene_row(preset), status=status.HTTP_202_ACCEPTED)


class StudioSectionsView(StaffAPIView):
    """GET — разделы (и скрытые); POST — новый раздел."""

    def get(self, request):
        return Response({"results": panel.sections_rows()})

    def post(self, request):
        section = panel.create_section(_body(request), actor=request.user, request=request)
        return Response(_section(section.pk), status=status.HTTP_201_CREATED)


class StudioSectionView(StaffAPIView):
    """PATCH — название, значок, порядок, показ. Удаления нет: раздел скрывают."""

    def patch(self, request, pk):
        section = panel.edit_section(panel.get_section(pk), _body(request), actor=request.user,
                                     request=request)
        return Response(_section(section.pk))


def _section(pk) -> dict:
    # Строка со счётчиками сцен — та же, что в списке.
    return next(row for row in panel.sections_rows() if row["id"] == pk)
