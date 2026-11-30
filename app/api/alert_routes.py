import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.security import decode_access_token, get_current_user, require_roles
from app.db.database import get_db
from app.models.models import (
    AlertConditionType,
    AlertEvent,
    AlertLog,
    AlertRule,
    Product,
    ScrapingLog,
    StockStatus,
    User,
    UserRole,
    Vendor,
    VendorCatalog,
)
from app.schemas.schemas import (
    AlertEventResponse,
    AlertLogResponse,
    AlertRuleCreate,
    AlertRuleResponse,
    AlertRuleUpdate,
    SimulatePriceRequest,
    SnoozeRequest,
    TestEmailRequest,
    TestTelegramRequest,
)
from app.scraper.workflow import get_or_create_catalog, job_manager
from app.services.alert_engine import CONDITION_LABELS, alert_broadcaster, evaluate_scraping_log
from app.services.email_service import render_alert_email_html, send_alert_email
from app.services.telegram_service import send_telegram_alert, send_telegram_text

alert_router = APIRouter(prefix="/alerts", tags=["Sprint 5 - Alertas y Notificaciones"])

VALID_CONDITIONS = {c.value for c in AlertConditionType}


def _serialize_rule(rule: AlertRule) -> dict:
    return {
        "rule_id": rule.rule_id,
        "product_id": rule.product_id,
        "product_name": rule.product.product_name if rule.product else None,
        "part_number": rule.product.part_number if rule.product else None,
        "vendor_id": rule.vendor_id,
        "vendor_name": rule.vendor.vendor_name if rule.vendor else "Todos los proveedores",
        "condition_type": rule.condition_type,
        "threshold_value": float(rule.threshold_value or 0),
        "is_percentage": bool(rule.is_percentage),
        "notify_in_app": bool(rule.notify_in_app),
        "notify_email": bool(rule.notify_email),
        "notify_telegram": bool(rule.notify_telegram),
        "recipient_email": rule.recipient_email,
        "telegram_chat_id": rule.telegram_chat_id,
        "email_frequency": rule.email_frequency or "IMMEDIATE",
        "is_active": bool(rule.is_active),
        "snoozed_until": rule.snoozed_until,
        "snooze_indefinite": bool(rule.snooze_indefinite),
        "last_triggered_at": rule.last_triggered_at,
        "last_triggered_price_usd": float(rule.last_triggered_price_usd) if rule.last_triggered_price_usd is not None else None,
        "created_at": rule.created_at,
    }


def _serialize_event(ev: AlertEvent) -> dict:
    return {
        "event_id": ev.event_id,
        "rule_id": ev.rule_id,
        "product_id": ev.product_id,
        "product_name": ev.product.product_name if ev.product else None,
        "part_number": ev.product.part_number if ev.product else None,
        "vendor_id": ev.vendor_id,
        "vendor_name": ev.vendor.vendor_name if ev.vendor else "General",
        "previous_price_usd": float(ev.previous_price_usd) if ev.previous_price_usd is not None else None,
        "detected_price_usd": float(ev.detected_price_usd),
        "savings_pct": float(ev.savings_pct) if ev.savings_pct is not None else None,
        "message": ev.message,
        "product_url": ev.product_url,
        "is_read": bool(ev.is_read),
        "triggered_at": ev.triggered_at,
    }


# ==========================================
# CRUD REGLAS DE ALERTA ([ALERT-01 / ALERT-02])
# ==========================================
@alert_router.get("/rules", response_model=List[AlertRuleResponse], summary="Listar reglas de alerta configuradas")
async def get_alert_rules(
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    result = await db.execute(select(AlertRule).order_by(AlertRule.created_at.desc()))
    return [_serialize_rule(r) for r in result.scalars().all()]


@alert_router.post(
    "/rules",
    response_model=AlertRuleResponse,
    status_code=201,
    summary="Crear nueva regla de alerta (ADMIN / ANALYST)",
)
async def create_alert_rule(
    payload: AlertRuleCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    cond = payload.condition_type.upper()
    if cond not in VALID_CONDITIONS:
        raise HTTPException(status_code=400, detail=f"Condición inválida. Permitidas: {', '.join(sorted(VALID_CONDITIONS))}")

    prod = (await db.execute(select(Product).where(Product.product_id == payload.product_id))).scalars().first()
    if not prod:
        raise HTTPException(status_code=404, detail="Producto no encontrado.")

    if payload.vendor_id:
        vend = (await db.execute(select(Vendor).where(Vendor.vendor_id == payload.vendor_id))).scalars().first()
        if not vend:
            raise HTTPException(status_code=404, detail="Proveedor no encontrado.")

    rule = AlertRule(
        product_id=payload.product_id,
        vendor_id=payload.vendor_id,
        user_id=current_user.user_id,
        condition_type=cond,
        threshold_value=payload.threshold_value,
        is_percentage=(cond == AlertConditionType.PRICE_DROP_PCT.value) or payload.is_percentage,
        notify_in_app=payload.notify_in_app,
        notify_email=payload.notify_email,
        notify_telegram=payload.notify_telegram,
        recipient_email=payload.recipient_email or current_user.email,
        telegram_chat_id=payload.telegram_chat_id or current_user.telegram_chat_id,
        email_frequency=(payload.email_frequency or current_user.email_digest_mode or "IMMEDIATE").upper(),
        is_active=payload.is_active,
    )
    db.add(rule)
    await db.commit()
    await db.refresh(rule)
    return _serialize_rule(rule)


@alert_router.put(
    "/rules/{rule_id}",
    response_model=AlertRuleResponse,
    summary="Actualizar regla de alerta (ADMIN / ANALYST)",
)
async def update_alert_rule(
    rule_id: int,
    payload: AlertRuleUpdate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    rule = (await db.execute(select(AlertRule).where(AlertRule.rule_id == rule_id))).scalars().first()
    if not rule:
        raise HTTPException(status_code=404, detail="Regla de alerta no encontrada.")

    update_data = payload.model_dump(exclude_unset=True)
    for k, v in update_data.items():
        if k == "condition_type" and v:
            v = v.upper()
            if v not in VALID_CONDITIONS:
                raise HTTPException(status_code=400, detail="Condición inválida.")
        setattr(rule, k, v)

    await db.commit()
    await db.refresh(rule)
    return _serialize_rule(rule)


@alert_router.patch(
    "/rules/{rule_id}/toggle",
    response_model=AlertRuleResponse,
    summary="Activar o pausar regla de alerta (ADMIN / ANALYST)",
)
async def toggle_alert_rule(
    rule_id: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    rule = (await db.execute(select(AlertRule).where(AlertRule.rule_id == rule_id))).scalars().first()
    if not rule:
        raise HTTPException(status_code=404, detail="Regla de alerta no encontrada.")
    rule.is_active = not rule.is_active
    await db.commit()
    await db.refresh(rule)
    return _serialize_rule(rule)


@alert_router.post(
    "/rules/{rule_id}/snooze",
    response_model=AlertRuleResponse,
    summary="[ALERT-05] Silenciar temporalmente una regla (24h, 7d, indefinite, clear)",
)
async def snooze_alert_rule(
    rule_id: int,
    payload: SnoozeRequest,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    rule = (await db.execute(select(AlertRule).where(AlertRule.rule_id == rule_id))).scalars().first()
    if not rule:
        raise HTTPException(status_code=404, detail="Regla de alerta no encontrada.")

    now = datetime.now(timezone.utc)
    dur = payload.duration.lower()
    if dur == "24h":
        rule.snoozed_until = now + timedelta(hours=24)
        rule.snooze_indefinite = False
    elif dur == "7d":
        rule.snoozed_until = now + timedelta(days=7)
        rule.snooze_indefinite = False
    elif dur == "indefinite":
        rule.snoozed_until = None
        rule.snooze_indefinite = True
    elif dur == "clear":
        rule.snoozed_until = None
        rule.snooze_indefinite = False
    else:
        raise HTTPException(status_code=400, detail="Duración inválida. Usa: 24h, 7d, indefinite o clear.")

    await db.commit()
    await db.refresh(rule)
    return _serialize_rule(rule)


@alert_router.get("/rules/{rule_id}/snooze-link", response_class=HTMLResponse, summary="Enlace directo de silenciador desde correo")
async def snooze_via_link(
    rule_id: int,
    duration: str = Query("24h"),
    db: AsyncSession = Depends(get_db),
):
    rule = (await db.execute(select(AlertRule).where(AlertRule.rule_id == rule_id))).scalars().first()
    if not rule:
        return HTMLResponse("<h2>Regla no encontrada</h2>", status_code=404)
    now = datetime.now(timezone.utc)
    if duration == "7d":
        rule.snoozed_until = now + timedelta(days=7)
        rule.snooze_indefinite = False
    elif duration == "indefinite":
        rule.snooze_indefinite = True
    else:
        rule.snoozed_until = now + timedelta(hours=24)
        rule.snooze_indefinite = False
    await db.commit()
    return HTMLResponse(
        f"<body style='background:#050505;color:#00f0ff;font-family:Arial;padding:40px;text-align:center;'>"
        f"<h2>Regla #{rule_id} silenciada ({duration})</h2>"
        f"<p style='color:#ccc;'>No recibirás alertas repetitivas durante este periodo.</p></body>"
    )


@alert_router.delete("/rules/{rule_id}", summary="Eliminar regla de alerta (ADMIN / ANALYST)")
async def delete_alert_rule(
    rule_id: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    rule = (await db.execute(select(AlertRule).where(AlertRule.rule_id == rule_id))).scalars().first()
    if not rule:
        raise HTTPException(status_code=404, detail="Regla de alerta no encontrada.")
    await db.delete(rule)
    await db.commit()
    return {"message": "Regla de alerta eliminada correctamente."}


# ==========================================
# CENTRO DE NOTIFICACIONES Y EVENTOS ([ALERT-02 / ALERT-05])
# ==========================================
@alert_router.get("/events", response_model=List[AlertEventResponse], summary="Listar alertas disparadas (últimos 30 días)")
async def get_alert_events(
    unread_only: bool = Query(False),
    days: int = Query(30, ge=1, le=365),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    query = select(AlertEvent).where(AlertEvent.triggered_at >= cutoff)
    if unread_only:
        query = query.where(AlertEvent.is_read == False)
    query = query.order_by(AlertEvent.triggered_at.desc()).limit(limit)
    result = await db.execute(query)
    return [_serialize_event(ev) for ev in result.scalars().all()]


@alert_router.get("/events/unread-count", summary="Contador de alertas no leídas para la campana")
async def get_unread_count(
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    res = await db.execute(select(func.count(AlertEvent.event_id)).where(AlertEvent.is_read == False))
    return {"unread_count": int(res.scalar() or 0)}


@alert_router.patch("/events/{event_id}/read", response_model=AlertEventResponse, summary="Marcar notificación como leída")
async def mark_event_read(
    event_id: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    ev = (await db.execute(select(AlertEvent).where(AlertEvent.event_id == event_id))).scalars().first()
    if not ev:
        raise HTTPException(status_code=404, detail="Evento de alerta no encontrado.")
    ev.is_read = True
    await db.commit()
    await db.refresh(ev)
    return _serialize_event(ev)


@alert_router.post("/events/read-all", summary="Marcar todas las notificaciones como leídas")
async def mark_all_events_read(
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    res = await db.execute(select(AlertEvent).where(AlertEvent.is_read == False))
    events = res.scalars().all()
    for ev in events:
        ev.is_read = True
    await db.commit()
    return {"marked_read": len(events)}


@alert_router.get(
    "/events/{event_id}/email-preview",
    response_class=HTMLResponse,
    summary="[ALERT-04] Vista previa HTML renderizada con Jinja2 del correo de alerta",
)
async def preview_event_email(
    event_id: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    ev = (await db.execute(select(AlertEvent).where(AlertEvent.event_id == event_id))).scalars().first()
    if not ev:
        raise HTTPException(status_code=404, detail="Evento no encontrado.")
    rule = (await db.execute(select(AlertRule).where(AlertRule.rule_id == ev.rule_id))).scalars().first()
    cond_label = CONDITION_LABELS.get(rule.condition_type if rule else "PRICE_BELOW", "Alerta de Precio")
    public_api_base = os.getenv("PUBLIC_API_URL", "http://127.0.0.1:8000/api")
    html = render_alert_email_html(
        {
            "condition_label": cond_label,
            "product_name": ev.product.product_name if ev.product else f"Producto #{ev.product_id}",
            "part_number": ev.product.part_number if ev.product else "N/A",
            "vendor_name": ev.vendor.vendor_name if ev.vendor else "Proveedor",
            "previous_price_usd": float(ev.previous_price_usd) if ev.previous_price_usd is not None else None,
            "detected_price_usd": float(ev.detected_price_usd),
            "savings_pct": float(ev.savings_pct) if ev.savings_pct is not None else None,
            "message": ev.message,
            "product_url": ev.product_url or "https://www.amazon.com",
            "triggered_at": ev.triggered_at.strftime("%Y-%m-%d %H:%M:%S") if ev.triggered_at else "",
            "snooze_url": f"{public_api_base}/alerts/rules/{ev.rule_id}/snooze-link?duration=24h",
        }
    )
    return HTMLResponse(content=html)


@alert_router.get("/logs", response_model=List[AlertLogResponse], summary="[ALERT-05] Historial de despachos multicanal (30 días)")
async def get_alert_logs(
    days: int = Query(30, ge=1, le=365),
    channel: Optional[str] = Query(None),
    limit: int = Query(150, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    query = select(AlertLog).where(AlertLog.sent_at >= cutoff)
    if channel:
        query = query.where(AlertLog.channel == channel.upper())
    query = query.order_by(AlertLog.sent_at.desc()).limit(limit)
    return (await db.execute(query)).scalars().all()


# ==========================================
# EVALUACIÓN EN VIVO, DEMO HAPPY PATH, TELEGRAM Y EMAIL
# ==========================================
@alert_router.post(
    "/simulate-price",
    summary="Registrar detección de precio y disparar evaluación de alertas en tiempo real (Happy Path Demo)",
)
async def simulate_price_detection(
    payload: SimulatePriceRequest,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    product = (await db.execute(select(Product).where(Product.product_id == payload.product_id))).scalars().first()
    if not product:
        raise HTTPException(status_code=404, detail="Producto no encontrado.")

    if payload.vendor_id:
        vendor = (await db.execute(select(Vendor).where(Vendor.vendor_id == payload.vendor_id))).scalars().first()
    else:
        vendor = (await db.execute(select(Vendor).order_by(Vendor.vendor_id))).scalars().first()
    if not vendor:
        raise HTTPException(status_code=404, detail="No hay proveedores registrados en BD.")

    catalog = await get_or_create_catalog(db, product.product_id, vendor.vendor_id)
    direct_url = payload.product_url or catalog.product_url or "https://www.amazon.com"
    try:
        stock_enum = StockStatus[payload.stock_status.upper()]
    except KeyError:
        stock_enum = StockStatus.IN_STOCK

    new_log = ScrapingLog(
        catalog_id=catalog.catalog_id,
        price_original=payload.price_usd,
        currency_id=1,
        exchange_rate_id=1,
        price_usd=payload.price_usd,
        stock_status=stock_enum,
        stock_quantity=4,
        http_status_code=200,
        scraping_ms=185,
        raw_data={
            "url": direct_url,
            "name": f"{product.product_name} ({product.part_number or product.model_number or 'Nuevo'})",
            "condition": "NEW",
            "warranty": "Garantía oficial 12 meses",
            "source": "live_price_check",
        },
    )
    db.add(new_log)
    await db.flush()

    events = await evaluate_scraping_log(
        session=db,
        scraping_log=new_log,
        product=product,
        vendor=vendor,
        product_url=direct_url,
        bypass_rate_limit=payload.bypass_rate_limit,
    )
    await db.commit()

    return {
        "message": f"Precio ${payload.price_usd:,.2f} USD registrado. {len(events)} alerta(s) disparada(s) en tiempo real.",
        "log_id": new_log.log_id,
        "alerts_triggered": len(events),
        "events": [_serialize_event(ev) for ev in events],
    }


@alert_router.post(
    "/evaluate",
    summary="Evaluar reglas activas contra el último precio capturado de cada producto",
)
async def evaluate_all_active_rules(
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    rules = (await db.execute(select(AlertRule).where(AlertRule.is_active == True))).scalars().all()
    evaluated_products = set()
    total_events = 0
    for rule in rules:
        if rule.product_id in evaluated_products:
            continue
        evaluated_products.add(rule.product_id)
        latest_q = (
            select(ScrapingLog, VendorCatalog, Product, Vendor)
            .join(VendorCatalog, ScrapingLog.catalog_id == VendorCatalog.catalog_id)
            .join(Product, VendorCatalog.product_id == Product.product_id)
            .join(Vendor, VendorCatalog.vendor_id == Vendor.vendor_id)
            .where(Product.product_id == rule.product_id, ScrapingLog.price_usd > 0)
            .order_by(ScrapingLog.scraped_at.desc())
            .limit(1)
        )
        row = (await db.execute(latest_q)).first()
        if row:
            log_obj, cat_obj, prod_obj, vend_obj = row
            url = (log_obj.raw_data or {}).get("url") if isinstance(log_obj.raw_data, dict) else cat_obj.product_url
            events = await evaluate_scraping_log(db, log_obj, prod_obj, vend_obj, product_url=url)
            total_events += len(events)
    await db.commit()
    return {"message": f"Evaluación completada. {total_events} alerta(s) nueva(s) generada(s).", "alerts_triggered": total_events}


@alert_router.post(
    "/test-telegram",
    summary="[ALERT-03] Validar conectividad del Bot de Telegram",
)
async def test_telegram_connection(
    payload: TestTelegramRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    target_chat = payload.chat_id or current_user.telegram_chat_id or os.getenv("TELEGRAM_CHAT_ID", "")
    status_str, tg_payload, err = await send_telegram_alert(
        chat_id=target_chat,
        product_name="Switch Cisco Catalyst 48 Puertos PoE+ (Prueba)",
        part_number="C9200L-48P-4X-E",
        vendor_name="Amazon",
        previous_price_usd=3450.00,
        detected_price_usd=2890.00,
        savings_pct=16.2,
        product_url="https://www.amazon.com/dp/B08XYZ1234",
        message="Prueba de conectividad exitosa desde el Panel de Alertas Cirion.",
    )
    return {
        "status": status_str,
        "configured": bool(os.getenv("TELEGRAM_BOT_TOKEN") and target_chat),
        "error_detail": err,
        "preview_payload": tg_payload,
    }


@alert_router.post("/telegram/webhook", summary="[ALERT-03] Webhook para comando /status del Bot de Telegram")
async def telegram_webhook(update: Dict[str, Any], db: AsyncSession = Depends(get_db)):
    msg = update.get("message") or {}
    text = (msg.get("text") or "").strip()
    chat_id = str((msg.get("chat") or {}).get("id") or "")

    if text.startswith("/status"):
        total_logs = (await db.execute(select(func.count(ScrapingLog.log_id)))).scalar() or 0
        active_vendors = (await db.execute(select(func.count(Vendor.vendor_id)).where(Vendor.is_active == True))).scalar() or 0
        latest_log = (await db.execute(select(ScrapingLog.scraped_at).order_by(ScrapingLog.scraped_at.desc()).limit(1))).scalar()
        last_str = latest_log.strftime("%Y-%m-%d %H:%M UTC") if latest_log else "Sin ejecuciones"
        jobs = job_manager.list_jobs(limit=1)
        last_job_status = jobs[0]["status"] if jobs else "IDLE"
        reply = (
            f"🟢 <b>CIRION SCRAPER - ESTADO DEL MOTOR</b>\n"
            f"• Estado: <b>EN LÍNEA</b> ({last_job_status})\n"
            f"• Proveedores activos: <b>{active_vendors}</b>\n"
            f"• Registros históricos: <b>{total_logs}</b>\n"
            f"• Último escaneo: <code>{last_str}</code>"
        )
        sent, detail = await send_telegram_text(chat_id, reply)
        return {"ok": True, "command": "/status", "sent": sent, "detail": detail, "reply": reply}

    return {"ok": True, "ignored": True}


@alert_router.post(
    "/test-email",
    summary="[ALERT-04] Probar plantilla HTML de alerta por correo electrónico",
)
async def test_email_template(
    payload: TestEmailRequest,
    current_user: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    recipient = payload.recipient_email or current_user.email
    now = datetime.now(timezone.utc)
    ctx = {
        "condition_label": "Prueba de Plantilla Corporativa HTML",
        "product_name": "Switch Cisco Catalyst 48 Puertos PoE+ 1U",
        "part_number": "C9200L-48P-4X-E",
        "vendor_name": "Amazon",
        "previous_price_usd": 3450.00,
        "detected_price_usd": 2850.00,
        "savings_pct": 17.4,
        "message": "Correo de prueba generado con Jinja2 + aiosmtplib desde el Motor de Alertas Cirion.",
        "product_url": "https://www.amazon.com/dp/B08XYZ1234",
        "triggered_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "snooze_url": "http://127.0.0.1:8000/api/alerts/rules/1/snooze-link?duration=24h",
    }
    status_str, html_body, err = await send_alert_email(
        recipient=recipient,
        subject="[Cirion Alerta - Prueba] Switch Cisco Catalyst C9200L-48P-4X-E",
        context=ctx,
    )
    return {
        "status": status_str,
        "recipient": recipient,
        "error_detail": err,
        "html_preview": html_body,
    }


@alert_router.get("/stream", summary="Stream SSE de notificaciones en tiempo real")
async def stream_alerts(token: str = Query(..., description="Token JWT para autenticar el stream SSE")):
    decode_access_token(token)
    queue = alert_broadcaster.subscribe()

    async def event_generator():
        try:
            yield f"data: {json.dumps({'type': 'CONNECTED'})}\n\n"
            while True:
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield f"data: {json.dumps(data)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            alert_broadcaster.unsubscribe(queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
