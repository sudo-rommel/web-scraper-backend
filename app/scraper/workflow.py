import asyncio
import logging
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Deque, Dict, List, Optional

from aiolimiter import AsyncLimiter
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import func
from sqlalchemy.future import select

from app.db.database import async_session
from app.models.models import Product, ScrapingLog, StockStatus, Vendor, VendorCatalog
from app.scraper.engine import scraper_engine
from app.services.alert_engine import evaluate_scraping_log

logger = logging.getLogger(__name__)

# Rate Limiter global: Máximo 1 petición cada 2 segundos para proteger WAFs
global_rate_limiter = AsyncLimiter(max_rate=1, time_period=2.0)


@dataclass
class ScrapeJobStatus:
    job_id: str
    scope: str  # ALL, VENDOR, PRODUCT
    target_label: str
    status: str = "QUEUED"  # QUEUED, RUNNING, COMPLETED, FAILED
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    total_tasks: int = 0
    completed_tasks: int = 0
    offers_found: int = 0
    alerts_triggered: int = 0
    errors_count: int = 0
    logs: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "scope": self.scope,
            "target_label": self.target_label,
            "status": self.status,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "total_tasks": self.total_tasks,
            "completed_tasks": self.completed_tasks,
            "offers_found": self.offers_found,
            "alerts_triggered": self.alerts_triggered,
            "errors_count": self.errors_count,
            "logs": self.logs[-30:],
        }


class ScrapeJobManager:
    """[SCRAP-05] Gestor de cola de ejecuciones asíncronas bajo demanda y programadas."""

    def __init__(self, max_history: int = 50):
        self._jobs: Dict[str, ScrapeJobStatus] = {}
        self._order: Deque[str] = deque(maxlen=max_history)

    def create_job(self, scope: str, target_label: str) -> ScrapeJobStatus:
        job_id = f"job-{uuid.uuid4().hex[:8]}"
        job = ScrapeJobStatus(job_id=job_id, scope=scope, target_label=target_label)
        self._jobs[job_id] = job
        self._order.appendleft(job_id)
        return job

    def get_job(self, job_id: str) -> Optional[ScrapeJobStatus]:
        return self._jobs.get(job_id)

    def list_jobs(self, limit: int = 20) -> List[Dict[str, Any]]:
        result = []
        for jid in list(self._order)[:limit]:
            job = self._jobs.get(jid)
            if job:
                result.append(job.to_dict())
        return result

    def add_log(self, job_id: Optional[str], message: str) -> None:
        if not job_id:
            return
        job = self._jobs.get(job_id)
        if job:
            ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
            job.logs.append(f"[{ts}] {message}")


job_manager = ScrapeJobManager()


def _normalize_name(s: str) -> str:
    return (
        (s or "")
        .lower()
        .replace(" ", "")
        .replace("ú", "u")
        .replace("é", "e")
        .replace("á", "a")
        .replace("í", "i")
        .replace("ó", "o")
    )


def find_strategy_for_vendor(vendor_name: str):
    target = _normalize_name(vendor_name)
    for k, strat in scraper_engine._strategies.items():
        if _normalize_name(k) == target:
            return k, strat
    return None, None


async def get_or_create_vendor(session, vendor_name: str) -> Vendor:
    result = await session.execute(select(Vendor).where(Vendor.vendor_name == vendor_name))
    vendor = result.scalars().first()
    if not vendor:
        vendor = Vendor(vendor_name=vendor_name, country_code="US", default_currency_id=1)
        session.add(vendor)
        await session.flush()
    return vendor


async def get_or_create_catalog(session, product_id: int, vendor_id: int) -> VendorCatalog:
    result = await session.execute(
        select(VendorCatalog).where(
            VendorCatalog.product_id == product_id,
            VendorCatalog.vendor_id == vendor_id,
        )
    )
    catalog = result.scalars().first()
    if not catalog:
        catalog = VendorCatalog(
            product_id=product_id,
            vendor_id=vendor_id,
            vendor_sku=f"SKU-AUTO-{product_id}-{vendor_id}",
            product_url=f"https://vendor-{vendor_id}.local/search?q={product_id}",
            currency_id=1,
        )
        session.add(catalog)
        await session.flush()
    return catalog


async def scrape_search_task(
    product_id: int,
    product_name: str,
    model_number: Optional[str],
    part_number: Optional[str],
    active_vendors_set: set,
    job_id: Optional[str] = None,
) -> Dict[str, int]:
    """
    Ejecuta la búsqueda asíncrona para un producto en los proveedores seleccionados,
    persiste métricas HTTP/latencia/errores ([SCRAP-02]), ficha enriquecida ([SCRAP-04])
    y evalúa las reglas de alerta inmediatamente ([ALERT-01]).
    """
    summary = {"offers": 0, "errors": 0, "alerts": 0}
    async with global_rate_limiter:
        try:
            query_parts = [product_name]
            if model_number and model_number.strip():
                query_parts.append(model_number.strip())
            if part_number and part_number.strip() and part_number.lower() not in (model_number or "").lower():
                query_parts.append(part_number.strip())

            search_term = " ".join(query_parts).strip()
            logger.info(
                f"[Busqueda] Producto #{product_id}: '{search_term}' "
                f"(Modelo: {model_number or 'N/A'}, P/N: {part_number or 'N/A'})"
            )
            job_manager.add_log(job_id, f"Buscando '{search_term}' en {len(active_vendors_set)} proveedor(es)...")

            results_to_save: Dict[str, Dict[str, Any]] = {}
            normalized_active = {_normalize_name(v) for v in active_vendors_set}

            for v_name, strategy in scraper_engine._strategies.items():
                if _normalize_name(v_name) not in normalized_active:
                    continue

                t0 = time.perf_counter()
                strategy.last_fetch_meta = None
                try:
                    top_offers = await strategy.search_offers(
                        query=search_term,
                        model_number=model_number,
                        part_number=part_number,
                        product_name=product_name,
                    )
                    elapsed_ms = int((time.perf_counter() - t0) * 1000)
                    meta = getattr(strategy, "last_fetch_meta", None)
                    http_status = meta.http_status_code if meta else 200
                    scraping_ms = meta.scraping_ms if (meta and meta.scraping_ms > 0) else elapsed_ms
                    err_msg = meta.error_message if (meta and meta.error_message) else None

                    results_to_save[v_name] = {
                        "offers": top_offers or [],
                        "http_status_code": http_status,
                        "scraping_ms": scraping_ms,
                        "error_message": err_msg,
                        "retries": meta.retries if meta else 0,
                    }
                    if top_offers:
                        job_manager.add_log(
                            job_id,
                            f"{v_name}: {len(top_offers)} oferta(s) válida(s) en {scraping_ms}ms (HTTP {http_status})",
                        )
                    elif err_msg:
                        summary["errors"] += 1
                        job_manager.add_log(job_id, f"{v_name}: error HTTP {http_status} - {err_msg}")
                    else:
                        job_manager.add_log(job_id, f"{v_name}: sin coincidencias estrictas ({scraping_ms}ms)")
                except Exception as exc:
                    elapsed_ms = int((time.perf_counter() - t0) * 1000)
                    summary["errors"] += 1
                    logger.error(f"[Error] Falló búsqueda en {v_name}: {exc}")
                    results_to_save[v_name] = {
                        "offers": [],
                        "http_status_code": 500,
                        "scraping_ms": elapsed_ms,
                        "error_message": str(exc),
                        "retries": 0,
                    }
                    job_manager.add_log(job_id, f"{v_name}: excepción - {exc}")

            async with async_session() as session:
                prod_res = await session.execute(select(Product).where(Product.product_id == product_id))
                product_obj = prod_res.scalars().first()
                if not product_obj:
                    return summary

                for vendor_name, payload in results_to_save.items():
                    vendor = await get_or_create_vendor(session, vendor_name)
                    catalog = await get_or_create_catalog(session, product_id, vendor.vendor_id)
                    offers = payload["offers"]
                    http_status = payload["http_status_code"]
                    scraping_ms = payload["scraping_ms"]
                    err_msg = payload["error_message"]

                    # Si hubo error/bloqueo sin ofertas, registrar log técnico de diagnóstico [SCRAP-02]
                    if not offers and err_msg:
                        error_log = ScrapingLog(
                            catalog_id=catalog.catalog_id,
                            price_original=0,
                            currency_id=vendor.default_currency_id or 1,
                            exchange_rate_id=1,
                            price_usd=0,
                            stock_status=StockStatus.UNKNOWN,
                            http_status_code=http_status,
                            scraping_ms=scraping_ms,
                            error_message=err_msg,
                            raw_data={"retries": payload.get("retries", 0), "query": search_term},
                        )
                        session.add(error_log)
                        continue

                    for offer in offers:
                        raw_status = (offer.get("stock_status") or "UNKNOWN").upper()
                        try:
                            status_enum = StockStatus[raw_status]
                        except KeyError:
                            status_enum = StockStatus.UNKNOWN

                        direct_url = offer.get("url")
                        if direct_url:
                            catalog.product_url = direct_url
                            catalog.last_scraped_at = func.now()

                        price_orig = float(offer.get("price_original", 0))
                        currency_code = offer.get("currency_code", "USD")

                        if currency_code == "PEN":
                            price_usd = round(price_orig / 3.75, 2)
                            curr_id = 2
                        else:
                            price_usd = round(price_orig, 2)
                            curr_id = 1

                        new_log = ScrapingLog(
                            catalog_id=catalog.catalog_id,
                            price_original=price_orig,
                            currency_id=curr_id,
                            exchange_rate_id=1,
                            price_usd=price_usd,
                            stock_status=status_enum,
                            stock_quantity=offer.get("stock_quantity"),
                            http_status_code=http_status,
                            scraping_ms=scraping_ms,
                            error_message=None,
                            raw_data={
                                "url": direct_url,
                                "name": offer.get("name"),
                                "rating": offer.get("rating"),
                                "image_url": offer.get("image_url"),
                                "condition": offer.get("condition", "NEW"),
                                "warranty": offer.get("warranty"),
                                "retries": payload.get("retries", 0),
                            },
                        )
                        session.add(new_log)
                        await session.flush()
                        summary["offers"] += 1

                        # [ALERT-01] Evaluar reglas de alerta en tiempo real al guardar el precio
                        try:
                            triggered_events = await evaluate_scraping_log(
                                session=session,
                                scraping_log=new_log,
                                product=product_obj,
                                vendor=vendor,
                                product_url=direct_url,
                            )
                            summary["alerts"] += len(triggered_events)
                            if triggered_events:
                                job_manager.add_log(
                                    job_id,
                                    f"ALERTA DISPARADA: {len(triggered_events)} regla(s) activadas para '{product_obj.product_name}' (${price_usd:,.2f})",
                                )
                        except Exception as alert_exc:
                            logger.error(f"[AlertEngine] Error evaluando alertas tras scraping: {alert_exc}")

                await session.commit()
        except Exception as exc:
            summary["errors"] += 1
            logger.error(f"[Error] Buscando el producto {product_id}: {exc}")
            job_manager.add_log(job_id, f"Error general en producto #{product_id}: {exc}")
        finally:
            if job_id:
                job = job_manager.get_job(job_id)
                if job:
                    job.completed_tasks += 1
                    job.offers_found += summary["offers"]
                    job.errors_count += summary["errors"]
                    job.alerts_triggered += summary["alerts"]
    return summary


async def run_automated_scraping_cycle(job_id: Optional[str] = None):
    """Workflow Principal (Cazador de Ofertas) para todos los productos y proveedores activos."""
    job = job_manager.get_job(job_id) if job_id else job_manager.create_job("ALL", "Todos los proveedores activos")
    job_id = job.job_id
    job.status = "RUNNING"
    job.started_at = datetime.now(timezone.utc).isoformat()
    job_manager.add_log(job_id, "Iniciando ciclo automatizado global...")

    try:
        async with async_session() as session:
            products = (await session.execute(select(Product))).scalars().all()
            if not products:
                job_manager.add_log(job_id, "No hay productos registrados para escanear.")
                job.status = "COMPLETED"
                job.finished_at = datetime.now(timezone.utc).isoformat()
                return

            active_vendors_res = await session.execute(select(Vendor).where(Vendor.is_active == True))
            active_vendors_set = {v.vendor_name for v in active_vendors_res.scalars().all()}

        job.total_tasks = len(products)
        tasks = [
            scrape_search_task(
                product_id=p.product_id,
                product_name=p.product_name,
                model_number=p.model_number,
                part_number=p.part_number,
                active_vendors_set=active_vendors_set,
                job_id=job_id,
            )
            for p in products
        ]
        await asyncio.gather(*tasks)
        job.status = "COMPLETED"
        job.finished_at = datetime.now(timezone.utc).isoformat()
        job_manager.add_log(
            job_id,
            f"Ciclo finalizado: {job.offers_found} ofertas, {job.alerts_triggered} alertas, {job.errors_count} errores.",
        )
    except Exception as exc:
        job.status = "FAILED"
        job.finished_at = datetime.now(timezone.utc).isoformat()
        job_manager.add_log(job_id, f"Fallo crítico del ciclo: {exc}")
        logger.error(f"[Workflow] Error en ciclo global: {exc}")


async def run_vendor_scraping_job(vendor_id: int, job_id: Optional[str] = None):
    """[SCRAP-01 / SCRAP-05] Ejecuta scraping para un proveedor específico."""
    async with async_session() as session:
        vendor = (await session.execute(select(Vendor).where(Vendor.vendor_id == vendor_id))).scalars().first()
        if not vendor:
            return
        vendor_name = vendor.vendor_name
        is_active = vendor.is_active
        interval_hours = vendor.scraping_interval_hours or 12
        products = (await session.execute(select(Product))).scalars().all()

        # Actualizar next_run_at al ejecutarse
        if is_active:
            vendor.next_run_at = datetime.now(timezone.utc) + timedelta(hours=interval_hours)
            await session.commit()

    job = job_manager.get_job(job_id) if job_id else job_manager.create_job("VENDOR", vendor_name)
    job_id = job.job_id
    job.status = "RUNNING"
    job.started_at = datetime.now(timezone.utc).isoformat()

    if not is_active:
        job_manager.add_log(job_id, f"Proveedor '{vendor_name}' está pausado. Ejecución omitida.")
        job.status = "COMPLETED"
        job.finished_at = datetime.now(timezone.utc).isoformat()
        return

    job.total_tasks = len(products)
    job_manager.add_log(job_id, f"Escaneando {len(products)} producto(s) en '{vendor_name}'...")

    try:
        tasks = [
            scrape_search_task(
                product_id=p.product_id,
                product_name=p.product_name,
                model_number=p.model_number,
                part_number=p.part_number,
                active_vendors_set={vendor_name},
                job_id=job_id,
            )
            for p in products
        ]
        await asyncio.gather(*tasks)
        job.status = "COMPLETED"
    except Exception as exc:
        job.status = "FAILED"
        job_manager.add_log(job_id, f"Error en proveedor {vendor_name}: {exc}")
    finally:
        job.finished_at = datetime.now(timezone.utc).isoformat()


async def run_product_scraping_job(product_id: int, job_id: Optional[str] = None):
    """[SCRAP-05] Ejecuta scraping bajo demanda para un producto o Part Number individual."""
    async with async_session() as session:
        product = (await session.execute(select(Product).where(Product.product_id == product_id))).scalars().first()
        if not product:
            return
        active_vendors_res = await session.execute(select(Vendor).where(Vendor.is_active == True))
        active_vendors_set = {v.vendor_name for v in active_vendors_res.scalars().all()}

    label = f"{product.product_name} ({product.part_number or product.model_number or f'#{product_id}'})"
    job = job_manager.get_job(job_id) if job_id else job_manager.create_job("PRODUCT", label)
    job_id = job.job_id
    job.status = "RUNNING"
    job.started_at = datetime.now(timezone.utc).isoformat()
    job.total_tasks = 1

    try:
        await scrape_search_task(
            product_id=product.product_id,
            product_name=product.product_name,
            model_number=product.model_number,
            part_number=product.part_number,
            active_vendors_set=active_vendors_set,
            job_id=job_id,
        )
        job.status = "COMPLETED"
    except Exception as exc:
        job.status = "FAILED"
        job_manager.add_log(job_id, f"Error escaneando producto #{product_id}: {exc}")
    finally:
        job.finished_at = datetime.now(timezone.utc).isoformat()


scheduler = AsyncIOScheduler()


def schedule_single_vendor(vendor_id: int, interval_hours: int, is_active: bool) -> Optional[datetime]:
    """[SCRAP-01] Programa o pausa inmediatamente la tarea recurrente de un proveedor."""
    job_id = f"vendor_scrape_{vendor_id}"
    existing = scheduler.get_job(job_id)
    if existing:
        scheduler.remove_job(job_id)

    if not is_active:
        logger.info(f"[Scheduler] Tarea '{job_id}' pausada (proveedor inactivo).")
        return None

    hours = max(1, int(interval_hours or 12))
    next_run = datetime.now(timezone.utc) + timedelta(hours=hours)
    if scheduler.running:
        scheduler.add_job(
            run_vendor_scraping_job,
            "interval",
            hours=hours,
            args=[vendor_id],
            id=job_id,
            replace_existing=True,
            next_run_time=next_run,
        )
        logger.info(f"[Scheduler] Proveedor #{vendor_id} programado cada {hours}h (próxima: {next_run.isoformat()}).")
    return next_run


async def sync_vendor_schedules():
    """[SCRAP-01] Sincroniza todas las tareas recurrentes de proveedores con la BD."""
    try:
        async with async_session() as session:
            vendors = (await session.execute(select(Vendor))).scalars().all()
            for v in vendors:
                next_run = schedule_single_vendor(v.vendor_id, v.scraping_interval_hours or 12, v.is_active)
                v.next_run_at = next_run
            await session.commit()
    except Exception as exc:
        logger.warning(f"[Scheduler] No se pudo sincronizar horarios de proveedores: {exc}")


def start_scheduler():
    if not scheduler.running:
        scheduler.add_job(
            run_automated_scraping_cycle,
            "interval",
            hours=12,
            id="main_scraping_job",
            replace_existing=True,
        )
        scheduler.start()
        logger.info("[Scheduler] AsyncIOScheduler iniciado.")
