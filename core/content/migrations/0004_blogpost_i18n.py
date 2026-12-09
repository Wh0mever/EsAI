from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("content", "0003_alter_blogpost_author"),
    ]

    operations = [
        migrations.AddField(
            model_name="blogpost",
            name="excerpt_en",
            field=models.TextField(blank=True, default="", help_text="Анонс на английском"),
        ),
        migrations.AddField(
            model_name="blogpost",
            name="excerpt_kg",
            field=models.TextField(blank=True, default="", help_text="Анонс на кыргызском"),
        ),
        migrations.AddField(
            model_name="blogpost",
            name="translations",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
