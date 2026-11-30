from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.security import get_current_user, require_roles
from app.db.database import get_db
from app.models.models import (
    Brand,
    Currency,
    Product,
    ProductCategory,
    ScrapingLog,
    User,
    UserRole,
    Vendor,
    VendorCatalog,
)
from app.schemas.schemas import (
    BrandCreate,
    BrandResponse,
    CategoryCreate,
    CategoryResponse,
    CurrencyResponse,
    DealResponse,
    ProductCreate,
    ProductResponse,
    ScrapingLogsPageResponse,
    VendorCreate,
    VendorResponse,
    VendorScheduleUpdate,
    VendorUpdate,
)
from app.scraper.workflow import (
    job_manager,
    run_automated_scraping_cycle,
    run_product_scraping_job,
    run_vendor_scraping_job,
    schedule_single_vendor,
)

router = APIRouter()


# ==========================================
# SPRINT 1 [SCRAP-05]: COLA ASÍNCRONA Y DISPARADORES MANUALES
# ==========================================
@router.post("/scrape/run", summary="Ejecutar el bot scraper global de forma manual (ADMIN / ANALYST)")
async def trigger_scraper(
    background_tasks: BackgroundTasks,
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    job = job_manager.create_job("ALL", "Todos los proveedores activos")
    background_tasks.add_task(run_automated_scraping_cycle, job.job_id)
    return {
        "message": "El Cazador de Ofertas ha sido enviado a buscar en segundo plano. Los resultados aparecerán en la base de datos pronto.",
        "job_id": job.job_id,
        "status": job.status,
    }


@router.post("/scrape/vendor/{vendor_id}", summary="[SCRAP-05] Escanear un proveedor específico bajo demanda")
async def trigger_vendor_scrape(
    vendor_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    vendor = (await db.execute(select(Vendor).where(Vendor.vendor_id == vendor_id))).scalars().first()
    if not vendor:
        raise HTTPException(status_code=404, detail="Proveedor no encontrado.")
    if not vendor.is_active:
        raise HTTPException(status_code=400, detail=f"El proveedor '{vendor.vendor_name}' está pausado. Actívalo antes de escanear.")

    job = job_manager.create_job("VENDOR", vendor.vendor_name)
    background_tasks.add_task(run_vendor_scraping_job, vendor_id, job.job_id)
    return {
        "message": f"Escaneo manual encolado para el proveedor '{vendor.vendor_name}'.",
        "job_id": job.job_id,
        "status": job.status,
    }


@router.post("/scrape/product/{product_id}", summary="[SCRAP-05] Escanear un producto / Part Number individual bajo demanda")
async def trigger_product_scrape(
    product_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    product = (await db.execute(select(Product).where(Product.product_id == product_id))).scalars().first()
    if not product:
        raise HTTPException(status_code=404, detail="Producto no encontrado.")

    label = f"{product.product_name} ({product.part_number or product.model_number or f'#{product_id}'})"
    job = job_manager.create_job("PRODUCT", label)
    background_tasks.add_task(run_product_scraping_job, product_id, job.job_id)
    return {
        "message": f"Escaneo manual encolado para '{product.product_name}'.",
        "job_id": job.job_id,
        "status": job.status,
    }


@router.get("/scrape/jobs", summary="[SCRAP-05] Consultar cola e historial reciente de ejecuciones asíncronas")
async def list_scrape_jobs(
    limit: int = Query(15, ge=1, le=50),
    _: User = Depends(get_current_user),
):
    return job_manager.list_jobs(limit=limit)


@router.get("/scrape/jobs/{job_id}", summary="[SCRAP-05] Consultar estado de un trabajo de scraping específico")
async def get_scrape_job(
    job_id: str,
    _: User = Depends(get_current_user),
):
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Trabajo de scraping no encontrado.")
    return job.to_dict()


# ==========================================
# SPRINT 1 [SCRAP-02]: PANEL DE MONITOREO, LOGS Y LATENCIA
# ==========================================
@router.get("/scraping-logs", response_model=ScrapingLogsPageResponse, summary="[SCRAP-02] Logs paginados de ejecuciones y KPIs de salud")
async def get_scraping_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=5, le=100),
    vendor_id: Optional[int] = Query(None),
    http_status: Optional[int] = Query(None),
    only_errors: bool = Query(False),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    base_query = (
        select(
            ScrapingLog.log_id,
            ScrapingLog.scraped_at,
            ScrapingLog.price_original,
            ScrapingLog.price_usd,
            ScrapingLog.stock_status,
            ScrapingLog.stock_quantity,
            ScrapingLog.http_status_code,
            ScrapingLog.scraping_ms,
            ScrapingLog.error_message,
            ScrapingLog.raw_data,
            Product.product_id,
            Product.product_name,
            Product.part_number,
            Vendor.vendor_id,
            Vendor.vendor_name,
            VendorCatalog.product_url,
            Currency.currency_code,
        )
        .join(VendorCatalog, ScrapingLog.catalog_id == VendorCatalog.catalog_id)
        .join(Product, VendorCatalog.product_id == Product.product_id)
        .join(Vendor, VendorCatalog.vendor_id == Vendor.vendor_id)
        .outerjoin(Currency, ScrapingLog.currency_id == Currency.currency_id)
    )

    filters = []
    if vendor_id is not None:
        filters.append(Vendor.vendor_id == vendor_id)
    if http_status is not None:
        filters.append(ScrapingLog.http_status_code == http_status)
    if only_errors:
        filters.append(ScrapingLog.error_message.isnot(None))
    if date_from:
        try:
            dt_from = datetime.fromisoformat(date_from)
            filters.append(ScrapingLog.scraped_at >= dt_from)
        except ValueError:
            pass
    if date_to:
        try:
            dt_to = datetime.fromisoformat(date_to)
            filters.append(ScrapingLog.scraped_at <= dt_to)
        except ValueError:
            pass

    if filters:
        base_query = base_query.where(*filters)

    count_query = select(func.count()).select_from(base_query.subquery())
    total = int((await db.execute(count_query)).scalar() or 0)

    offset = (page - 1) * page_size
    rows = (
        await db.execute(base_query.order_by(ScrapingLog.scraped_at.desc()).offset(offset).limit(page_size))
    ).all()

    items = []
    for r in rows:
        raw = r.raw_data if isinstance(r.raw_data, dict) else {}
        items.append(
            {
                "log_id": r.log_id,
                "scraped_at": r.scraped_at,
                "product_id": r.product_id,
                "product_name": r.product_name,
                "part_number": r.part_number,
                "vendor_id": r.vendor_id,
                "vendor_name": r.vendor_name,
                "price_original": float(r.price_original or 0),
                "currency_code": r.currency_code or "USD",
                "price_usd": float(r.price_usd or 0),
                "stock_status": r.stock_status.value if hasattr(r.stock_status, "value") else str(r.stock_status),
                "stock_quantity": r.stock_quantity,
                "http_status_code": r.http_status_code or (500 if r.error_message else 200),
                "scraping_ms": r.scraping_ms,
                "error_message": r.error_message,
                "condition": raw.get("condition", "NEW"),
                "image_url": raw.get("image_url"),
                "product_url": raw.get("url") or r.product_url,
            }
        )

    # KPIs de resumen
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    scans_today = int(
        (await db.execute(select(func.count(ScrapingLog.log_id)).where(ScrapingLog.scraped_at >= today_start))).scalar()
        or 0
    )
    total_all_logs = int((await db.execute(select(func.count(ScrapingLog.log_id)))).scalar() or 0)
    success_logs = int(
        (
            await db.execute(
                select(func.count(ScrapingLog.log_id)).where(
                    ScrapingLog.error_message.is_(None),
                )
            )
        ).scalar()
        or 0
    )
    success_rate = round((success_logs / total_all_logs) * 100.0, 1) if total_all_logs > 0 else 100.0
    avg_ms_raw = (await db.execute(select(func.avg(ScrapingLog.scraping_ms)).where(ScrapingLog.scraping_ms.isnot(None)))).scalar()
    avg_ms = round(float(avg_ms_raw), 1) if avg_ms_raw is not None else 0.0

    total_vendors = int((await db.execute(select(func.count(Vendor.vendor_id)))).scalar() or 0)
    online_vendors = int(
        (await db.execute(select(func.count(Vendor.vendor_id)).where(Vendor.is_active == True))).scalar() or 0
    )

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "summary": {
            "scans_today": scans_today,
            "success_rate_pct": success_rate,
            "avg_scraping_ms": avg_ms,
            "online_vendors": online_vendors,
            "total_vendors": total_vendors,
        },
    }


# ==========================================
# PRODUCTOS, MARCAS Y CATEGORÍAS
# ==========================================
@router.post("/products", response_model=ProductResponse, summary="Registrar nuevo término de búsqueda (ADMIN / ANALYST)")
async def create_product(
    product: ProductCreate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    try:
        new_product = Product(
            product_name=product.product_name,
            brand_id=product.brand_id,
            category_id=product.category_id,
            model_number=product.model_number,
            part_number=product.part_number,
            description=product.description,
        )
        db.add(new_product)
        await db.commit()
        await db.refresh(new_product)
        return new_product
    except Exception as e:
        await db.rollback()
        raise HTTPException(
            status_code=400,
            detail=f"Error creando producto: {str(e)}. Verifica que brand_id y category_id existan.",
        )


@router.get("/products", response_model=List[ProductResponse], summary="Listar productos bajo monitoreo")
async def get_products(
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    result = await db.execute(select(Product))
    return result.scalars().all()


@router.delete("/products/{product_id}", summary="Eliminar un término de búsqueda (ADMIN / ANALYST)")
async def delete_product(
    product_id: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    result = await db.execute(select(Product).where(Product.product_id == product_id))
    product = result.scalars().first()
    if not product:
        raise HTTPException(status_code=404, detail="Producto no encontrado")

    await db.delete(product)
    await db.commit()
    return {"message": "Producto eliminado exitosamente"}


@router.put("/products/{product_id}", response_model=ProductResponse, summary="Actualizar un producto existente (ADMIN / ANALYST)")
async def update_product(
    product_id: int,
    product_data: ProductCreate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    result = await db.execute(select(Product).where(Product.product_id == product_id))
    product = result.scalars().first()
    if not product:
        raise HTTPException(status_code=404, detail="Producto no encontrado")

    product.product_name = product_data.product_name
    product.brand_id = product_data.brand_id
    product.category_id = product_data.category_id
    product.model_number = product_data.model_number
    product.part_number = product_data.part_number
    product.description = product_data.description

    await db.commit()
    await db.refresh(product)
    return product


@router.get("/deals", response_model=List[DealResponse], summary="[SCRAP-04] Obtener las mejores ofertas capturadas enriquecidas")
async def get_best_deals(
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    query = (
        select(
            ScrapingLog.log_id,
            ScrapingLog.scraped_at,
            ScrapingLog.price_original,
            ScrapingLog.price_usd,
            ScrapingLog.stock_status,
            ScrapingLog.stock_quantity,
            ScrapingLog.http_status_code,
            ScrapingLog.scraping_ms,
            ScrapingLog.raw_data,
            Product.product_id,
            Product.product_name,
            Vendor.vendor_id,
            Vendor.vendor_name,
            VendorCatalog.product_url,
            Currency.currency_code,
            Currency.symbol.label("currency_symbol"),
        )
        .join(VendorCatalog, ScrapingLog.catalog_id == VendorCatalog.catalog_id)
        .join(Product, VendorCatalog.product_id == Product.product_id)
        .join(Vendor, VendorCatalog.vendor_id == Vendor.vendor_id)
        .outerjoin(Currency, ScrapingLog.currency_id == Currency.currency_id)
        .where(ScrapingLog.price_usd > 0, ScrapingLog.error_message.is_(None))
        .order_by(ScrapingLog.scraped_at.desc())
        .limit(60)
    )
    result = await db.execute(query)
    rows = result.all()

    deals = []
    for r in rows:
        raw = r.raw_data if isinstance(r.raw_data, dict) else {}
        url = raw.get("url") or r.product_url
        deals.append(
            {
                "log_id": r.log_id,
                "scraped_at": r.scraped_at,
                "price_original": float(r.price_original),
                "currency_code": r.currency_code or "USD",
                "currency_symbol": r.currency_symbol or "$",
                "price_usd": float(r.price_usd),
                "stock_status": r.stock_status.value if hasattr(r.stock_status, "value") else str(r.stock_status),
                "stock_quantity": r.stock_quantity,
                "product_id": r.product_id,
                "product_name": r.product_name,
                "vendor_id": r.vendor_id,
                "vendor_name": r.vendor_name,
                "product_url": url,
                "offer_title": raw.get("name"),
                "image_url": raw.get("image_url"),
                "condition": raw.get("condition", "NEW"),
                "warranty": raw.get("warranty"),
                "rating": raw.get("rating"),
                "http_status_code": r.http_status_code,
                "scraping_ms": r.scraping_ms,
            }
        )
    return deals


@router.get("/brands", response_model=List[BrandResponse], summary="Obtener todas las marcas")
async def get_brands(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    result = await db.execute(select(Brand))
    return result.scalars().all()


@router.post("/brands", response_model=BrandResponse, summary="Crear una nueva marca (ADMIN / ANALYST)")
async def create_brand(
    brand: BrandCreate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    new_brand = Brand(brand_name=brand.brand_name)
    db.add(new_brand)
    await db.commit()
    await db.refresh(new_brand)
    return new_brand


@router.delete("/brands/{brand_id}", summary="Eliminar una marca (ADMIN / ANALYST)")
async def delete_brand(
    brand_id: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    brand = (await db.execute(select(Brand).where(Brand.brand_id == brand_id))).scalars().first()
    if not brand:
        raise HTTPException(status_code=404, detail="Marca no encontrada")
    try:
        await db.delete(brand)
        await db.commit()
        return {"message": "Marca eliminada exitosamente"}
    except Exception:
        await db.rollback()
        raise HTTPException(
            status_code=400,
            detail="No se puede eliminar esta marca porque está asignada a uno o más objetivos.",
        )


@router.get("/categories", response_model=List[CategoryResponse], summary="Obtener todas las categorias")
async def get_categories(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    result = await db.execute(select(ProductCategory))
    return result.scalars().all()


@router.post("/categories", response_model=CategoryResponse, summary="Crear una nueva categoria (ADMIN / ANALYST)")
async def create_category(
    cat: CategoryCreate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    new_cat = ProductCategory(category_name=cat.category_name)
    db.add(new_cat)
    await db.commit()
    await db.refresh(new_cat)
    return new_cat


@router.delete("/categories/{category_id}", summary="Eliminar una categoria (ADMIN / ANALYST)")
async def delete_category(
    category_id: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value, UserRole.ANALYST.value)),
):
    category = (await db.execute(select(ProductCategory).where(ProductCategory.category_id == category_id))).scalars().first()
    if not category:
        raise HTTPException(status_code=404, detail="Categoría no encontrada")
    try:
        await db.delete(category)
        await db.commit()
        return {"message": "Categoría eliminada exitosamente"}
    except Exception:
        await db.rollback()
        raise HTTPException(
            status_code=400,
            detail="No se puede eliminar esta categoría porque está asignada a uno o más objetivos.",
        )


# ==========================================
# MONEDAS Y PROVEEDORES ([SCRAP-01])
# ==========================================
@router.get("/currencies", response_model=List[CurrencyResponse], summary="Obtener catálogo de monedas")
async def get_currencies(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    result = await db.execute(select(Currency).order_by(Currency.currency_id))
    return result.scalars().all()


@router.get("/vendors", response_model=List[VendorResponse], summary="Obtener todos los proveedores y su programación")
async def get_vendors(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    result = await db.execute(select(Vendor).order_by(Vendor.vendor_id))
    vendors = result.scalars().all()

    counts_res = await db.execute(
        select(VendorCatalog.vendor_id, func.count(VendorCatalog.catalog_id)).group_by(VendorCatalog.vendor_id)
    )
    catalog_counts = dict(counts_res.all())

    from app.scraper.engine import scraper_engine

    def normalize_name(s: str) -> str:
        return (
            s.lower()
            .replace(" ", "")
            .replace("ú", "u")
            .replace("é", "e")
            .replace("á", "a")
            .replace("í", "i")
            .replace("ó", "o")
        )

    available_drivers = [normalize_name(k) for k in scraper_engine._strategies.keys()]

    response = []
    for v in vendors:
        response.append(
            {
                "vendor_id": v.vendor_id,
                "vendor_name": v.vendor_name,
                "country_code": v.country_code,
                "website": v.website,
                "contact_email": v.contact_email,
                "default_currency_id": v.default_currency_id,
                "is_active": v.is_active,
                "scraping_interval_hours": v.scraping_interval_hours or 12,
                "next_run_at": v.next_run_at,
                "created_at": v.created_at,
                "currency": v.currency,
                "total_catalogs": catalog_counts.get(v.vendor_id, 0),
                "has_driver": normalize_name(v.vendor_name) in available_drivers,
            }
        )
    return response


@router.post("/vendors", response_model=VendorResponse, summary="Registrar nuevo proveedor (Solo ADMIN)")
async def create_vendor(
    vendor_in: VendorCreate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value)),
):
    existing = await db.execute(select(Vendor).where(Vendor.vendor_name == vendor_in.vendor_name))
    if existing.scalars().first():
        raise HTTPException(
            status_code=400, detail=f"Ya existe un proveedor registrado con el nombre '{vendor_in.vendor_name}'"
        )

    new_vendor = Vendor(
        vendor_name=vendor_in.vendor_name,
        country_code=vendor_in.country_code.upper(),
        website=vendor_in.website,
        contact_email=vendor_in.contact_email,
        default_currency_id=vendor_in.default_currency_id,
        is_active=vendor_in.is_active,
        scraping_interval_hours=max(1, vendor_in.scraping_interval_hours),
    )
    db.add(new_vendor)
    await db.flush()
    new_vendor.next_run_at = schedule_single_vendor(
        new_vendor.vendor_id, new_vendor.scraping_interval_hours, new_vendor.is_active
    )
    await db.commit()
    await db.refresh(new_vendor)
    return new_vendor


@router.put("/vendors/{vendor_id}", response_model=VendorResponse, summary="Actualizar proveedor (Solo ADMIN)")
async def update_vendor(
    vendor_id: int,
    vendor_data: VendorUpdate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value)),
):
    vendor = (await db.execute(select(Vendor).where(Vendor.vendor_id == vendor_id))).scalars().first()
    if not vendor:
        raise HTTPException(status_code=404, detail="Proveedor no encontrado")

    if vendor_data.vendor_name is not None:
        vendor.vendor_name = vendor_data.vendor_name
    if vendor_data.country_code is not None:
        vendor.country_code = vendor_data.country_code.upper()
    if vendor_data.website is not None:
        vendor.website = vendor_data.website
    if vendor_data.contact_email is not None:
        vendor.contact_email = vendor_data.contact_email
    if vendor_data.default_currency_id is not None:
        vendor.default_currency_id = vendor_data.default_currency_id
    if vendor_data.is_active is not None:
        vendor.is_active = vendor_data.is_active
    if vendor_data.scraping_interval_hours is not None:
        vendor.scraping_interval_hours = max(1, vendor_data.scraping_interval_hours)

    vendor.next_run_at = schedule_single_vendor(
        vendor.vendor_id, vendor.scraping_interval_hours or 12, vendor.is_active
    )
    await db.commit()
    await db.refresh(vendor)
    return vendor


@router.patch("/vendors/{vendor_id}/schedule", response_model=VendorResponse, summary="[SCRAP-01] Actualizar frecuencia de escaneo recurrente (Solo ADMIN)")
async def update_vendor_schedule(
    vendor_id: int,
    payload: VendorScheduleUpdate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value)),
):
    if payload.scraping_interval_hours not in {1, 3, 6, 12, 24}:
        raise HTTPException(status_code=400, detail="Intervalo permitido: 1, 3, 6, 12 o 24 horas.")

    vendor = (await db.execute(select(Vendor).where(Vendor.vendor_id == vendor_id))).scalars().first()
    if not vendor:
        raise HTTPException(status_code=404, detail="Proveedor no encontrado")

    vendor.scraping_interval_hours = payload.scraping_interval_hours
    vendor.next_run_at = schedule_single_vendor(vendor.vendor_id, vendor.scraping_interval_hours, vendor.is_active)
    await db.commit()
    await db.refresh(vendor)
    return vendor


@router.patch("/vendors/{vendor_id}/status", response_model=VendorResponse, summary="Alternar estado activo/inactivo de proveedor (Solo ADMIN)")
async def toggle_vendor_status(
    vendor_id: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value)),
):
    vendor = (await db.execute(select(Vendor).where(Vendor.vendor_id == vendor_id))).scalars().first()
    if not vendor:
        raise HTTPException(status_code=404, detail="Proveedor no encontrado")

    vendor.is_active = not vendor.is_active
    vendor.next_run_at = schedule_single_vendor(
        vendor.vendor_id, vendor.scraping_interval_hours or 12, vendor.is_active
    )
    await db.commit()
    await db.refresh(vendor)
    return vendor


@router.delete("/vendors/{vendor_id}", summary="Eliminar proveedor (Solo ADMIN)")
async def delete_vendor(
    vendor_id: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN.value)),
):
    vendor = (await db.execute(select(Vendor).where(Vendor.vendor_id == vendor_id))).scalars().first()
    if not vendor:
        raise HTTPException(status_code=404, detail="Proveedor no encontrado")
    try:
        schedule_single_vendor(vendor.vendor_id, 12, False)
        await db.delete(vendor)
        await db.commit()
        return {"message": "Proveedor eliminado exitosamente"}
    except Exception:
        await db.rollback()
        raise HTTPException(
            status_code=400,
            detail="No se puede eliminar este proveedor porque tiene catálogos o registros de scraping históricos vinculados. Puedes desactivarlo en su lugar.",
        )
