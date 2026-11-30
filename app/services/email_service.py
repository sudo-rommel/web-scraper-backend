import logging
import os
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import aiosmtplib
from jinja2 import Environment, FileSystemLoader, select_autoescape

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
jinja_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(["html", "xml"]),
)


def render_alert_email_html(context: Dict[str, Any]) -> str:
    template = jinja_env.get_template("alert_email.html")
    return template.render(**context)


async def send_alert_email(
    recipient: str,
    subject: str,
    context: Dict[str, Any],
) -> Tuple[str, str, Optional[str]]:
    """
    Renderiza la plantilla HTML corporativa y la envía de forma asíncrona vía aiosmtplib.
    Retorna: (delivery_status, html_body, error_detail)
    Si SMTP no está configurado en variables de entorno, retorna SIMULATED con el HTML renderizado
    para vista previa sin bloquear el flujo principal.
    """
    html_body = render_alert_email_html(context)

    smtp_host = os.getenv("SMTP_HOST", "").strip()
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_password = os.getenv("SMTP_PASSWORD", "").strip()
    smtp_from = os.getenv("SMTP_FROM", smtp_user or "alertas@cirion-scraper.local").strip()

    if not smtp_host or not recipient:
        logger.info(f"[EmailService] SMTP no configurado. Correo HTML renderizado en modo SIMULATED para {recipient or 'N/A'}.")
        return "SIMULATED", html_body, "SMTP_HOST no configurado en .env (HTML renderizado y disponible para vista previa)"

    try:
        msg = EmailMessage()
        msg["From"] = smtp_from
        msg["To"] = recipient
        msg["Subject"] = subject
        msg.set_content(context.get("message", "Nueva alerta de precio detectada por Web Scraper Cirion."))
        msg.add_alternative(html_body, subtype="html")

        await aiosmtplib.send(
            msg,
            hostname=smtp_host,
            port=smtp_port,
            username=smtp_user or None,
            password=smtp_password or None,
            start_tls=(smtp_port == 587),
            use_tls=(smtp_port == 465),
            timeout=15,
        )
        logger.info(f"[EmailService] Alerta enviada correctamente a {recipient}")
        return "SENT", html_body, None
    except Exception as exc:
        logger.error(f"[EmailService] Error enviando correo a {recipient}: {exc}")
        return "FAILED", html_body, str(exc)
