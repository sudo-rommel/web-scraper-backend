import asyncio
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.models.models import (
    AlertConditionType,
    AlertEvent,
    AlertLog,
    AlertRule,
    Product,
    ScrapingLog,
    StockStatus,
    Vendor,
    VendorCatalog,
)
from app.services.email_service import send_alert_email
from app.services.telegram_service import send_telegram_alert

logger = logging.getLogger(__name__)


class AlertEventBroadcaster:
    """
    Hub ligero de Server-Sent Events (SSE) para empujar alertas en tiempo real al frontend.
    """

    def __init__(self):
        self._subscribers: Set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    async def publish(self, event_payload: Dict[str, Any]) -> None:
        dead: List[asyncio.Queue] = []
        for q in list(self._subscribers):
            try:
                q.put_nowait(event_payload)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)


alert_broadcaster = AlertEventBroadcaster()

CONDITION_LABELS = {
    AlertConditionType.PRICE_BELOW.value: "Precio por debajo del umbral",
    AlertConditionType.PRICE_ABOVE.value: "Precio por encima del umbral",
    AlertConditionType.PRICE_DROP_PCT.value: "Caída porcentual significativa",
    AlertConditionType.STOCK_RECOVERY.value: "Recuperación de inventario (En Stock)",
}


def evaluate_rule_condition(
    condition_type: str,
    threshold_value: float,
    detected_price_usd: float,
    historical_avg_price_usd: Optional[float] = None,
    previous_stock_status: Optional[str] = None,
    current_stock_status: Optional[str] = None,
) -> Tuple[bool, Optional[float], str]:
    """
    [ALERT-01] Lógica pura de evaluación matemática de reglas de alerta.
    Retorna: (triggered: bool, savings_pct: Optional[float], reason_message: str)
    """
    cond = (condition_type or AlertConditionType.PRICE_BELOW.value).upper()

    if cond == AlertConditionType.PRICE_BELOW.value:
        if detected_price_usd > 0 and detected_price_usd < threshold_value:
            savings_pct = ((threshold_value - detected_price_usd) / threshold_value * 100.0) if threshold_value > 0 else 0.0
            return (
                True,
                round(savings_pct, 2),
                f"Precio detectado (${detected_price_usd:,.2f} USD) es menor al umbral configurado (${threshold_value:,.2f} USD).",
            )
        return False, None, ""

    if cond == AlertConditionType.PRICE_ABOVE.value:
        if detected_price_usd > threshold_value:
            delta_pct = ((detected_price_usd - threshold_value) / threshold_value * 100.0) if threshold_value > 0 else 0.0
            return (
                True,
                round(-delta_pct, 2),
                f"Precio detectado (${detected_price_usd:,.2f} USD) superó el techo configurado (${threshold_value:,.2f} USD).",
            )
        return False, None, ""

    if cond == AlertConditionType.PRICE_DROP_PCT.value:
        if historical_avg_price_usd and historical_avg_price_usd > 0 and detected_price_usd > 0:
            drop_pct = ((historical_avg_price_usd - detected_price_usd) / historical_avg_price_usd) * 100.0
            if drop_pct >= threshold_value:
                return (
                    True,
                    round(drop_pct, 2),
                    f"Caída del {drop_pct:.1f}% detectada respecto al promedio histórico (${historical_avg_price_usd:,.2f} -> ${detected_price_usd:,.2f} USD).",
                )
        return False, None, ""

    if cond == AlertConditionType.STOCK_RECOVERY.value:
        prev = (previous_stock_status or "").upper()
        curr = (current_stock_status or "").upper()
        if curr == StockStatus.IN_STOCK.value and prev in {
            StockStatus.OUT_OF_STOCK.value,
            StockStatus.UNKNOWN.value,
            StockStatus.LIMITED.value,
        }:
            return (
                True,
                None,
                f"Recuperación de stock detectada: el equipo volvió a estar disponible (IN_STOCK) a ${detected_price_usd:,.2f} USD.",
            )
        return False, None, ""

    return False, None, ""


def is_rule_snoozed(rule: AlertRule, now: Optional[datetime] = None) -> bool:
    """[ALERT-05] Verifica si la regla está silenciada temporal o indefinidamente."""
    now = now or datetime.now(timezone.utc)
    if rule.snooze_indefinite:
        return True
    if rule.snoozed_until:
        snooze_dt = rule.snoozed_until
        if snooze_dt.tzinfo is None:
            snooze_dt = snooze_dt.replace(tzinfo=timezone.utc)
        if snooze_dt > now:
            return True
    return False


def is_rate_limited(
    rule: AlertRule,
    detected_price_usd: float,
    now: Optional[datetime] = None,
) -> bool:
    """
    [ALERT-05] Control de frecuencia: máximo 1 alerta por regla/producto cada 24 horas,
    SALVO que exista una variación adicional a la baja mayor al 5% respecto al último precio alertado.
    """
    now = now or datetime.now(timezone.utc)
    if not rule.last_triggered_at:
        return False

    last_dt = rule.last_triggered_at
    if last_dt.tzinfo is None:
        last_dt = last_dt.replace(tzinfo=timezone.utc)

    if now - last_dt >= timedelta(hours=24):
        return False

    # Excepción: caída adicional > 5% respecto al último precio alertado
    if rule.last_triggered_price_usd and float(rule.last_triggered_price_usd) > 0:
        last_price = float(rule.last_triggered_price_usd)
        additional_drop_pct = ((last_price - detected_price_usd) / last_price) * 100.0
        if additional_drop_pct > 5.0:
            return False

    return True


async def evaluate_scraping_log(
    session: AsyncSession,
    scraping_log: ScrapingLog,
    product: Product,
    vendor: Vendor,
    product_url: Optional[str] = None,
    bypass_rate_limit: bool = False,
) -> List[AlertEvent]:
    """
    Evalúa inmediatamente todas las reglas activas que apliquen al producto/proveedor
    cuando se registra un nuevo ScrapingLog, dispara notificaciones multicanal y
    publica eventos en tiempo real vía SSE.
    """
    detected_price = float(scraping_log.price_usd or 0)
    if detected_price <= 0 and scraping_log.stock_status != StockStatus.IN_STOCK:
        return []

    rules_res = await session.execute(
        select(AlertRule).where(
            AlertRule.product_id == product.product_id,
            AlertRule.is_active == True,
        )
    )
    rules = rules_res.scalars().all()
    if not rules:
        return []

    # Promedio histórico y último estado previo del producto (excluyendo el log actual)
    hist_query = (
        select(func.avg(ScrapingLog.price_usd))
        .join(VendorCatalog, ScrapingLog.catalog_id == VendorCatalog.catalog_id)
        .where(
            VendorCatalog.product_id == product.product_id,
            ScrapingLog.price_usd > 0,
            ScrapingLog.log_id != scraping_log.log_id,
        )
    )
    avg_res = await session.execute(hist_query)
    hist_avg_raw = avg_res.scalar()
    historical_avg = float(hist_avg_raw) if hist_avg_raw is not None else None

    prev_log_query = (
        select(ScrapingLog)
        .join(VendorCatalog, ScrapingLog.catalog_id == VendorCatalog.catalog_id)
        .where(
            VendorCatalog.product_id == product.product_id,
            ScrapingLog.log_id != scraping_log.log_id,
        )
        .order_by(ScrapingLog.scraped_at.desc())
        .limit(1)
    )
    prev_log = (await session.execute(prev_log_query)).scalars().first()
    prev_price = float(prev_log.price_usd) if (prev_log and prev_log.price_usd) else historical_avg
    prev_stock = (
        prev_log.stock_status.value
        if (prev_log and hasattr(prev_log.stock_status, "value"))
        else (str(prev_log.stock_status) if prev_log else None)
    )
    curr_stock = (
        scraping_log.stock_status.value
        if hasattr(scraping_log.stock_status, "value")
        else str(scraping_log.stock_status)
    )

    now = datetime.now(timezone.utc)
    created_events: List[AlertEvent] = []
    public_api_base = os.getenv("PUBLIC_API_URL", "http://127.0.0.1:8000/api")

    for rule in rules:
        if rule.vendor_id and rule.vendor_id != vendor.vendor_id:
            continue

        triggered, savings_pct, reason = evaluate_rule_condition(
            condition_type=rule.condition_type,
            threshold_value=float(rule.threshold_value or 0),
            detected_price_usd=detected_price,
            historical_avg_price_usd=historical_avg or prev_price,
            previous_stock_status=prev_stock,
            current_stock_status=curr_stock,
        )
        if not triggered:
            continue

        if is_rule_snoozed(rule, now):
            logger.info(f"[AlertEngine] Regla #{rule.rule_id} silenciada (snooze). Omitiendo despacho.")
            continue

        if not bypass_rate_limit and is_rate_limited(rule, detected_price, now):
            logger.info(f"[AlertEngine] Regla #{rule.rule_id} en rate-limit 24h (variación adicional <= 5%).")
            continue

        event = AlertEvent(
            rule_id=rule.rule_id,
            product_id=product.product_id,
            vendor_id=vendor.vendor_id,
            log_id=scraping_log.log_id,
            previous_price_usd=prev_price,
            detected_price_usd=detected_price,
            savings_pct=savings_pct,
            message=reason,
            product_url=product_url,
            is_read=False,
        )
        session.add(event)
        await session.flush()

        rule.last_triggered_at = now
        rule.last_triggered_price_usd = detected_price

        # Canal 1: In-App
        if rule.notify_in_app:
            session.add(
                AlertLog(
                    event_id=event.event_id,
                    channel="IN_APP",
                    recipient=f"rule:{rule.rule_id}",
                    payload={"message": reason, "detected_price_usd": detected_price},
                    delivery_status="SENT",
                )
            )

        # Canal 2: Correo Electrónico HTML (Jinja2 + aiosmtplib)
        if rule.notify_email:
            recipient = rule.recipient_email or os.getenv("DEFAULT_ALERT_EMAIL", "compras@cirion.com")
            if rule.email_frequency == "DAILY_DIGEST":
                session.add(
                    AlertLog(
                        event_id=event.event_id,
                        channel="EMAIL",
                        recipient=recipient,
                        payload={"mode": "DAILY_DIGEST", "queued": True},
                        delivery_status="QUEUED_DIGEST",
                    )
                )
            else:
                email_ctx = {
                    "condition_label": CONDITION_LABELS.get(rule.condition_type, rule.condition_type),
                    "product_name": product.product_name,
                    "part_number": product.part_number,
                    "vendor_name": vendor.vendor_name,
                    "previous_price_usd": prev_price,
                    "detected_price_usd": detected_price,
                    "savings_pct": savings_pct,
                    "message": reason,
                    "product_url": product_url,
                    "triggered_at": now.strftime("%Y-%m-%d %H:%M:%S"),
                    "snooze_url": f"{public_api_base}/alerts/rules/{rule.rule_id}/snooze-link?duration=24h",
                }
                subject = f"[Cirion Alerta] {product.product_name} a ${detected_price:,.2f} USD en {vendor.vendor_name}"
                email_status, _, email_err = await send_alert_email(recipient, subject, email_ctx)
                session.add(
                    AlertLog(
                        event_id=event.event_id,
                        channel="EMAIL",
                        recipient=recipient,
                        payload={"subject": subject, "mode": "IMMEDIATE"},
                        delivery_status=email_status,
                        error_detail=email_err,
                    )
                )

        # Canal 3: Bot de Telegram (httpx)
        if rule.notify_telegram:
            tg_status, tg_payload, tg_err = await send_telegram_alert(
                chat_id=rule.telegram_chat_id,
                product_name=product.product_name,
                part_number=product.part_number,
                vendor_name=vendor.vendor_name,
                previous_price_usd=prev_price,
                detected_price_usd=detected_price,
                savings_pct=savings_pct,
                product_url=product_url,
                message=reason,
            )
            session.add(
                AlertLog(
                    event_id=event.event_id,
                    channel="TELEGRAM",
                    recipient=rule.telegram_chat_id or os.getenv("TELEGRAM_CHAT_ID", "default"),
                    payload=tg_payload,
                    delivery_status=tg_status,
                    error_detail=tg_err,
                )
            )

        created_events.append(event)

        # Empujar notificación en tiempo real al frontend vía SSE
        await alert_broadcaster.publish(
            {
                "type": "ALERT_TRIGGERED",
                "event_id": event.event_id,
                "rule_id": rule.rule_id,
                "product_id": product.product_id,
                "product_name": product.product_name,
                "part_number": product.part_number,
                "vendor_name": vendor.vendor_name,
                "detected_price_usd": detected_price,
                "previous_price_usd": prev_price,
                "savings_pct": savings_pct,
                "message": reason,
                "product_url": product_url,
                "triggered_at": now.isoformat(),
            }
        )

    return created_events
