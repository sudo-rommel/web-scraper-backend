import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import httpx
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
    Renderiza la plantilla HTML corporativa y la envía de forma asíncrona vía Resend API.
    Retorna: (delivery_status, html_body, error_detail)
    Si RESEND_API_KEY no está configurada en .env, retorna SIMULATED con el HTML renderizado
    para vista previa sin bloquear el flujo principal.
    """
    html_body = render_alert_email_html(context)

    resend_api_key = os.getenv("RESEND_API_KEY", "").strip()
    resend_from = os.getenv("RESEND_FROM_EMAIL", "SpiderWeb Cirion <onboarding@resend.dev>").strip()

    if not resend_api_key or not recipient:
        logger.info(f"[EmailService] RESEND_API_KEY no configurada. Correo HTML renderizado en modo SIMULATED para {recipient or 'N/A'}.")
        return "SIMULATED", html_body, "RESEND_API_KEY no configurada en .env (HTML renderizado y disponible para vista previa)"

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {resend_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "from": resend_from,
                    "to": [recipient],
                    "subject": subject,
                    "html": html_body,
                    "text": context.get("message", "Nueva alerta de precio detectada por SpiderWeb - Cirion Tech."),
                },
            )
        if resp.status_code in (200, 201):
            logger.info(f"[EmailService] Alerta enviada vía Resend a {recipient}")
            return "SENT", html_body, None
        err = f"Resend HTTP {resp.status_code}: {resp.text[:200]}"
        logger.error(f"[EmailService] {err}")
        return "FAILED", html_body, err
    except Exception as exc:
        logger.error(f"[EmailService] Error enviando correo vía Resend a {recipient}: {exc}")
        return "FAILED", html_body, str(exc)
