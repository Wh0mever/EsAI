"""Админка студии мультфильмов.

Главное здесь — пресеты. Клиент должен добавлять новые сцены сам, не трогая
код: залил видео-превью, написал скрытый промпт, выбрал модели и длительность —
сцена появилась в студии. Цена считается автоматически по моделям, но её можно
назначить вручную.
"""
from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.utils.html import format_html

from .models import (CartoonCategory, CartoonCharacter, CartoonPreset, CartoonProject, CartoonScene,
                     CartoonTag)


@admin.register(CartoonCategory)
class CartoonCategoryAdmin(admin.ModelAdmin):
    """Разделы библиотеки. Основное место правки — admin-new «Сцены мультстудии»;
    здесь — запасной путь, правки тоже защищены от seed_presets."""
    list_display = ("title", "slug", "emoji", "sort_order", "is_active")
    list_editable = ("sort_order", "is_active")
    search_fields = ("title", "title_en", "title_kg", "slug")
    ordering = ("sort_order", "id")


@admin.register(CartoonTag)
class CartoonTagAdmin(admin.ModelAdmin):
    """Форматы, темы, подтемы и сценарные приёмы (ТЗ «300 сцен»). Основное место правки —
    admin-new «Сцены мультстудии»; здесь — запасной путь. Рубрику, которая стоит у сцен или
    у которой есть подтемы, не удалить — её скрывают."""
    list_display = ("title", "kind", "parent", "slug", "emoji", "sort_order", "is_active")
    list_filter = ("kind", "is_active")
    list_editable = ("sort_order", "is_active")
    search_fields = ("title", "title_en", "title_kg", "slug")
    ordering = ("kind", "sort_order", "id")

    def has_delete_permission(self, request, obj=None):
        if obj is not None and (obj.presets.exists() or obj.technique_presets.exists()
                                or obj.children.exists()):
            return False
        return super().has_delete_permission(request, obj)


class PresetAdminForm(forms.ModelForm):
    """То же правило публикации, что и в панели: промпт, превью и проверенный тест — иначе
    галочка «Показывать» (и в списке) не ставится."""

    def clean(self):
        from .panel import publish_blockers

        data = super().clean()
        inst = self.instance
        active = data.get("is_active", inst.is_active)
        touched = {"is_active", "scene_prompt", "preview_video", "tested_at", "archived_at"} & set(
            self.changed_data)
        if active and (inst.pk is None or touched):
            preview = data.get("preview_video", inst.preview_video)
            probe = CartoonPreset(
                scene_prompt=data.get("scene_prompt", inst.scene_prompt),
                preview_video=preview if preview is not False else "",
                tested_at=data.get("tested_at", inst.tested_at),
                archived_at=data.get("archived_at", inst.archived_at))
            missing = publish_blockers(probe)
            if missing:
                raise ValidationError("Опубликовать нельзя: " + "; ".join(missing))
        return data


@admin.register(CartoonPreset)
class CartoonPresetAdmin(admin.ModelAdmin):
    form = PresetAdminForm
    list_display = ("title", "slug", "video_model", "duration", "aspect_ratio",
                    "price", "usage_count", "is_active", "sort_order")
    list_filter = ("is_active", "video_model", "aspect_ratio", "archived_at")
    list_editable = ("is_active", "sort_order")
    search_fields = ("title", "slug", "scene_prompt", "description")
    prepopulated_fields = {"slug": ("title",)}
    ordering = ("sort_order", "id")
    filter_horizontal = ("tags",)
    readonly_fields = ("usage_count",)

    def get_changelist_form(self, request, **kwargs):
        # Галочка «Показывать» прямо в списке — та же публикация. Django собирает форму
        # списка из голой ModelForm и про self.form не знает: без этой строки черновик
        # без промпта, превью и теста (и сцена из архива) публиковались одним кликом.
        kwargs.setdefault("form", PresetAdminForm)
        return super().get_changelist_form(request, **kwargs)
    fieldsets = (
        ("Что видит пользователь", {
            "fields": ("title", "title_en", "title_kg", "subtitle", "subtitle_en", "subtitle_kg",
                       "slug", "preview_video", "preview_poster", "category", "audience",
                       "is_pick", "is_active", "sort_order"),
            "description": "Промпты и модели пользователю не показываются — он выбирает сцену по превью.",
        }),
        ("Каталог (ТЗ «300 сцен»)", {
            "fields": ("tags", "technique", "description", "cast", "admin_note", "tested_at",
                       "archived_at", "usage_count"),
            "description": ("Форматы и темы с подтемами — в «Рубриках»; приём виден только в админке. "
                            "Опубликовать можно сцену с промптом, превью и отметкой теста. Архив — "
                            "вместо удаления: сцена скрыта, статистика остаётся."),
        }),
        ("Что уходит моделям", {
            "fields": ("scene_prompt", "motion_prompt", "style_prompt"),
            "description": (
                "Слово «character» в промпте заменяется описанием персонажа. "
                "Стиль лучше держать одинаковым у всех пресетов набора — тогда сцены "
                "выглядят одним мультфильмом, а не нарезкой из разных."
            ),
        }),
        ("Модели и настройки", {
            "fields": ("image_model", "video_model", "duration", "aspect_ratio",
                       "resolution", "credits_override"),
            "description": (
                "Модель кадра ОБЯЗАНА поддерживать референс — иначе персонаж не перенесётся "
                "в сцену. Проверено: Nano Banana подходит, FLUX Flex слишком медленный. "
                "«Цена вручную» действует только в режиме цен legacy: в режиме «наценка» "
                "сцена стоит себестоимость кадра и видео с наценкой."
            ),
        }),
    )

    @admin.display(description="Цена, кр")
    def price(self, obj: CartoonPreset) -> str:
        from ai.pricing import is_markup

        try:
            base = obj.estimated_credits()
        except Exception:
            return "—"
        if not obj.credits_override:
            return f"{base}"
        # В режиме наценки ручная цена не участвует — пометка, чтобы её не приняли за цену сцены.
        return f"{base}" + (" (ручная цена не действует)" if is_markup() else " (вручную)")


@admin.register(CartoonCharacter)
class CartoonCharacterAdmin(admin.ModelAdmin):
    list_display = ("preview", "name", "source", "owner", "is_public", "sort_order", "created_at")
    list_filter = ("source", "is_public")
    list_editable = ("is_public", "sort_order")
    search_fields = ("name", "description", "user__email")
    ordering = ("sort_order", "-created_at")

    @admin.display(description="Вид")
    def preview(self, obj: CartoonCharacter):
        if not obj.image:
            return "—"
        return format_html('<img src="{}" style="height:44px;border-radius:6px" />', obj.image.url)

    @admin.display(description="Владелец", ordering="user")
    def owner(self, obj: CartoonCharacter):
        if obj.guest_key:
            return "Гость (ещё не вошёл)"
        return obj.user or "Общая библиотека"


class CartoonSceneInline(admin.TabularInline):
    model = CartoonScene
    extra = 0
    fields = ("order", "preset", "status", "credits_spent", "keyframe", "video", "error")
    readonly_fields = ("keyframe", "video", "credits_spent", "error")
    ordering = ("order",)


@admin.register(CartoonProject)
class CartoonProjectAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "character", "status", "scenes_count", "created_at")
    list_filter = ("status", "created_at")
    search_fields = ("title", "user__email")
    readonly_fields = ("result_video", "error", "created_at", "updated_at")
    inlines = (CartoonSceneInline,)
    ordering = ("-created_at",)

    @admin.display(description="Сцен")
    def scenes_count(self, obj: CartoonProject) -> int:
        return obj.scenes.count()
