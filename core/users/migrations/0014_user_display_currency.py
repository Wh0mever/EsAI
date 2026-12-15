# Валюта показа денежного эквивалента кредитов (ТЗ Fara 03.12.2026).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('users', '0013_alter_signupblock_kind_alter_signupblock_value'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='display_currency',
            field=models.CharField(blank=True, default='', max_length=3, verbose_name='Валюта показа цен'),
        ),
    ]
