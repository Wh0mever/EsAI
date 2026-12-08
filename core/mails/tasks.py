from core.celery import app
from .models import SimpleMail
from .services import send_simple_mail


@app.task(name="mails.send_simple_mail")
def send_simple_mail_task(mail_id: int, test_to: str | None = None) -> int:
    try:
        mail = SimpleMail.objects.get(pk=mail_id)
    except SimpleMail.DoesNotExist:
        return 0
    return send_simple_mail(mail, test_to=test_to)



@app.task(name="mails.broadcast_tick", ignore_result=True)
def broadcast_tick(broadcast_id: int) -> str:
    """Порция рассылки из новой админки (см. mails/broadcast.py); сама ставит следующую."""
    from .broadcast import tick

    return tick(broadcast_id)


@app.task(name="mails.auto_idle_newcomers", ignore_result=True)
def auto_idle_newcomers() -> dict:
    """Автонапоминание новичкам, которые ещё ничего не создали (mails/auto.py). Раз в час."""
    from .auto import run

    return run()
