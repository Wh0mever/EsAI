from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('mails', '0003_automailing'),
    ]

    operations = [
        migrations.CreateModel(
            name='MailSendLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('kind', models.CharField(max_length=8, verbose_name='Вид письма')),
                ('outcome', models.CharField(choices=[('sent', 'Принято'), ('quota', 'Отказ: лимит писем'), ('error', 'Отказ: другое'), ('rejected', 'Неверный адрес')], max_length=8, verbose_name='Итог')),
                ('error', models.CharField(blank=True, default='', max_length=300, verbose_name='Ответ почтового сервера')),
            ],
            options={
                'verbose_name': 'Отправка письма',
                'verbose_name_plural': 'Отправки писем',
                'ordering': ['-created_at', '-id'],
            },
        ),
    ]
