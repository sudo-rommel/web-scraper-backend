import logging
import os
from typing import Any, Dict, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)


def build_telegram_alert_payload(
    chat_id: str,
    product_name: str,
    part_number: Optional[str],
    vendor_name: str,
    previous_price_usd: Optional[float],
    detected_price_usd: float,
    savings_pct: Optional[float],
    product_url: Optional[str],
    message: str,
) -> Dict[str, Any]:
    prev_txt = f"${previous_price_usd:,.2f}" if previous_price_usd is not None else "N/A"
    savings_txt = f"{savings_pct:.1f}%" if savings_pct is not None else "Objetivo alcanzado"

    text = (
        f"🚨 <b>ALERTA DE PRECIO - CIRION SCRAPER</b>\n\n"
        f"📦 <b>Producto:</b> {product_name}\n"
        f"🔖 <b>Part Number:</b> <code>{part_number or 'N/A'}</code>\n"
        f"🏪 <b>Proveedor:</b> {vendor_name}\n"
        f"💵 <b>Precio Anterior:</b> {prev_txt}\n"
        f"✅ <b>Nuevo Precio:</b> <b>${detected_price_usd:,.2f} USD</b>\n"
        f"📉 <b>Descuento / Variación:</b> <b>{savings_txt}</b>\n\n"
        f"📝 {message}"
    )

    payload: Dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }
    if product_url:
        payload["reply_markup"] = {
            "inline_keyboard": [
                [{"text": "🛒 Abrir publicación en tienda", "url": product_url}]
            ]
        }
    return payload


async def send_telegram_alert(
    chat_id: Optional[str],
    product_name: str,
    part_number: Optional[str],
    vendor_name: str,
    previous_price_usd: Optional[float],
    detected_price_usd: float,
    savings_pct: Optional[float],
    product_url: Optional[str],
    message: str,
) -> Tuple[str, Dict[str, Any], Optional[str]]:
    """
    [ALERT-03] Envía alerta instantánea a Telegram Bot API de forma asíncrona con httpx.
    Nunca lanza excepción no controlada para no interrumpir el flujo principal de scraping.
    Retorna: (delivery_status, payload, error_detail)
    """
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    target_chat = (chat_id or os.getenv("TELEGRAM_CHAT_ID", "")).strip()

    payload = build_telegram_alert_payload(
        chat_id=target_chat or "NOT_CONFIGURED",
        product_name=product_name,
        part_number=part_number,
        vendor_name=vendor_name,
        previous_price_usd=previous_price_usd,
        detected_price_usd=detected_price_usd,
        savings_pct=savings_pct,
        product_url=product_url,
        message=message,
    )

    if not bot_token or not target_chat:
        logger.info("[TelegramService] TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID no configurado. Registro SIMULATED.")
        return (
            "SIMULATED",
            payload,
            "TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID no configurados en .env",
        )

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code == 200:
                logger.info(f"[TelegramService] Alerta enviada a chat_id={target_chat}")
                return "SENT", payload, None
            err = f"Telegram API HTTP {resp.status_code}: {resp.text[:250]}"
            logger.error(f"[TelegramService] {err}")
            return "FAILED", payload, err
    except Exception as exc:
        logger.error(f"[TelegramService] Error de red al contactar Telegram API: {exc}")
        return "FAILED", payload, str(exc)


async def send_telegram_text(chat_id: str, text: str) -> Tuple[bool, str]:
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not bot_token or not chat_id:
        return False, "TELEGRAM_BOT_TOKEN o chat_id no configurado"
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"})
            if resp.status_code == 200:
                return True, "Mensaje enviado correctamente"
            return False, f"HTTP {resp.status_code}: {resp.text[:200]}"
    except Exception as exc:
        return False, str(exc)
