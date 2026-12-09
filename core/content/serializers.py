from rest_framework import serializers
from . import i18n
from .models import BlogPost, SiteSettings, PageSeo


class _TranslatedMixin(serializers.Serializer):
    # {en: bool, kg: bool}: есть ли настоящий перевод (не заглушка и не копия русского) —
    # по нему сайт показывает статью на языке посетителя или русскую с пометкой.
    translated = serializers.SerializerMethodField()

    def get_translated(self, obj):
        return i18n.showable(obj)


class BlogPostSerializer(serializers.ModelSerializer):
    class Meta:
        model = BlogPost
        fields = [
            'id',
            'image',
            'title_ru', 'title_en', 'title_kg',
            'content_ru', 'content_en', 'content_kg',
            'author',
            'created_at',
            'updated_at',
        ]


class ArticleListSerializer(_TranslatedMixin, serializers.ModelSerializer):
    """Краткое представление статьи (список опубликованных)."""
    class Meta:
        model = BlogPost
        fields = [
            'id', 'slug',
            'title_ru', 'title_en', 'title_kg',
            'excerpt', 'excerpt_en', 'excerpt_kg', 'translated',
            'image', 'cover', 'cover_url',
            'meta_title', 'meta_description',
            'author',
            'is_published', 'published_at',
            'created_at', 'updated_at',
        ]


class ArticleDetailSerializer(_TranslatedMixin, serializers.ModelSerializer):
    """Полное представление статьи (детально)."""
    class Meta:
        model = BlogPost
        fields = [
            'id', 'slug',
            'title_ru', 'title_en', 'title_kg',
            'excerpt', 'excerpt_en', 'excerpt_kg', 'translated',
            'content_ru', 'content_en', 'content_kg',
            'image', 'cover', 'cover_url',
            'meta_title', 'meta_description',
            'author',
            'is_published', 'published_at',
            'created_at', 'updated_at',
        ]


class SiteSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = SiteSettings
        fields = [
            'site_name', 'logo', 'favicon',
            'contact_email', 'contact_phone', 'social_links',
            'footer_text', 'support_text', 'error_text',
            'updated_at',
        ]


class PageSeoSerializer(serializers.ModelSerializer):
    class Meta:
        model = PageSeo
        fields = [
            'path', 'title', 'description', 'keywords',
            'og_title', 'og_description', 'og_image',
            'canonical', 'robots',
            'updated_at',
        ]
