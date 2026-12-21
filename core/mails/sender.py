import logging

from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.conf import settings

logger = logging.getLogger("mails")


def send_template_email(
    subject,
    template_name=None,
    context=None,
    recipient_list=None,
    from_email=None,
    attachments=None,
    raw_html: str | None = None,
    raw_text: str | None = None,
    kind: str = "info",
):
    """
    Either render from template_name or use raw_html/raw_text.

    kind — важность письма (mails.budget): code / contact / info. Возвращает False,
    если письмо не отправлялось: час почты занят более важными. Код входа (kind="code")
    отправляется всегда.
    """
    from . import budget

    if not budget.allows(kind):
        logger.info("mail %s: не отправлено, часовой лимит почты бережём для кодов входа", kind)
        return False
    context = context or {}
    # Inject branding defaults if not provided
    context.setdefault("company_name", getattr(settings, "SITE_NAME", "EsAI"))
    context.setdefault("company_logo_url", "/static/img/base.png")
    from_email = from_email or settings.DEFAULT_FROM_EMAIL
    recipient_list = recipient_list or []

    if raw_html is not None:
        html_content = raw_html
        text_content = raw_text or " "
    else:
        html_content = render_to_string(template_name, context or {})
        text_content = raw_text or f"Your verification code is: {context.get('code', '')}"

    msg = EmailMultiAlternatives(
        subject=subject,
        body=text_content,
        from_email=from_email,
        to=recipient_list,
    )
    msg.attach_alternative(html_content, "text/html")

    if attachments:
        for attachment in attachments:
            msg.attach(*attachment)

    msg.mail_kind = kind
    msg.send()
    return True
