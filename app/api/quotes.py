from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from typing import List

from app.db.database import get_db
from app.models.models import QuoteProject, QuoteProjectItem
from app.schemas.schemas import (
    QuoteProjectCreate,
    QuoteProjectUpdate,
    QuoteProjectResponse,
    QuoteItemCreate,
    QuoteItemUpdate,
    QuoteItemResponse
)
from app.services.excel_exporter import build_excel_quote

router = APIRouter(prefix="/quotes", tags=["Cotizaciones y Canasta"])

async def get_project_with_items(project_id: int, db: AsyncSession) -> QuoteProject | None:
    result = await db.execute(
        select(QuoteProject)
        .options(selectinload(QuoteProject.items))
        .where(QuoteProject.project_id == project_id)
    )
    return result.scalars().first()

def compute_project_totals(project: QuoteProject) -> dict:
    items_response = []
    total_cost = 0.0
    total_shipping = 0.0
    subtotal = 0.0

    items = getattr(project, "items", []) or []
    for it in items:
        qty = it.quantity or 1
        cost = float(it.unit_cost_usd or 0.0)
        shipping = float(it.shipping_usd or 0.0)
        margin = float(it.margin_percentage or 0.0)

        # Cálculo unitario y subtotal
        unit_price = round((cost + shipping) * (1.0 + margin / 100.0), 2)
        item_subtotal = round(unit_price * qty, 2)

        total_cost += cost * qty
        total_shipping += shipping * qty
        subtotal += item_subtotal

        items_response.append({
            "item_id": it.item_id,
            "project_id": it.project_id,
            "product_id": it.product_id,
            "log_id": it.log_id,
            "product_name": it.product_name,
            "offer_title": it.offer_title,
            "vendor_name": it.vendor_name,
            "product_url": it.product_url,
            "image_url": it.image_url,
            "quantity": qty,
            "unit_cost_usd": cost,
            "shipping_usd": shipping,
            "margin_percentage": margin,
            "unit_price_usd": unit_price,
            "subtotal_usd": item_subtotal,
            "created_at": it.created_at
        })

    tax_usd = round(subtotal * 0.18, 2) # IGV 18%
    total_usd = round(subtotal + tax_usd, 2)

    return {
        "project_id": project.project_id,
        "project_name": project.project_name,
        "client_name": project.client_name,
        "status": project.status,
        "notes": project.notes,
        "created_at": project.created_at,
        "updated_at": project.updated_at,
        "items": items_response,
        "total_cost_usd": round(total_cost, 2),
        "total_shipping_usd": round(total_shipping, 2),
        "subtotal_usd": round(subtotal, 2),
        "tax_usd": tax_usd,
        "total_usd": total_usd
    }

@router.get("/active", response_model=QuoteProjectResponse, summary="Obtener o crear la canasta activa actual")
async def get_or_create_active_project(db: AsyncSession = Depends(get_db)):
    """Obtiene el proyecto borrador más reciente o crea uno por defecto para usar como canasta rápida."""
    result = await db.execute(
        select(QuoteProject)
        .options(selectinload(QuoteProject.items))
        .where(QuoteProject.status == "DRAFT")
        .order_by(QuoteProject.project_id.desc())
    )
    project = result.scalars().first()

    if not project:
        project = QuoteProject(
            project_name="Canasta de Adquisiciones IT",
            client_name="Cirion Technologies / Voyant",
            status="DRAFT",
            notes="Canasta activa creada automáticamente para selección rápida de ofertas."
        )
        db.add(project)
        await db.commit()
        project = await get_project_with_items(project.project_id, db)

    return compute_project_totals(project)

@router.get("/projects", response_model=List[QuoteProjectResponse], summary="Listar todos los proyectos de cotización")
async def list_projects(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(QuoteProject)
        .options(selectinload(QuoteProject.items))
        .order_by(QuoteProject.project_id.desc())
    )
    projects = result.scalars().all()
    return [compute_project_totals(p) for p in projects]

@router.post("/projects", response_model=QuoteProjectResponse, summary="Crear un nuevo proyecto de cotización")
async def create_project(data: QuoteProjectCreate, db: AsyncSession = Depends(get_db)):
    project = QuoteProject(
        project_name=data.project_name,
        client_name=data.client_name or "Cirion Technologies / Interno",
        notes=data.notes,
        status="DRAFT"
    )
    db.add(project)
    await db.commit()
    project_full = await get_project_with_items(project.project_id, db)
    return compute_project_totals(project_full)

@router.get("/projects/{project_id}", response_model=QuoteProjectResponse, summary="Detalle de proyecto de cotización")
async def get_project(project_id: int, db: AsyncSession = Depends(get_db)):
    project = await get_project_with_items(project_id, db)
    if not project:
        raise HTTPException(status_code=404, detail="Proyecto de cotización no encontrado")
    return compute_project_totals(project)

@router.put("/projects/{project_id}", response_model=QuoteProjectResponse, summary="Actualizar metadatos del proyecto")
async def update_project(project_id: int, data: QuoteProjectUpdate, db: AsyncSession = Depends(get_db)):
    project = await get_project_with_items(project_id, db)
    if not project:
        raise HTTPException(status_code=404, detail="Proyecto de cotización no encontrado")

    if data.project_name is not None:
        project.project_name = data.project_name
    if data.client_name is not None:
        project.client_name = data.client_name
    if data.status is not None:
        project.status = data.status
    if data.notes is not None:
        project.notes = data.notes

    await db.commit()
    project_full = await get_project_with_items(project_id, db)
    return compute_project_totals(project_full)

@router.delete("/projects/{project_id}", summary="Eliminar proyecto de cotización")
async def delete_project(project_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(QuoteProject).where(QuoteProject.project_id == project_id))
    project = result.scalars().first()
    if not project:
        raise HTTPException(status_code=404, detail="Proyecto de cotización no encontrado")

    await db.delete(project)
    await db.commit()
    return {"message": "Proyecto de cotización eliminado exitosamente"}

@router.post("/projects/{project_id}/items", response_model=QuoteProjectResponse, summary="Añadir ítem a la canasta/proyecto")
async def add_item_to_project(project_id: int, item_in: QuoteItemCreate, db: AsyncSession = Depends(get_db)):
    project = await get_project_with_items(project_id, db)
    if not project:
        raise HTTPException(status_code=404, detail="Proyecto de cotización no encontrado")

    cost = float(item_in.unit_cost_usd or 0.0)
    shipping = float(item_in.shipping_usd or 0.0)
    margin = float(item_in.margin_percentage or 15.0)
    unit_price = round((cost + shipping) * (1.0 + margin / 100.0), 2)

    new_item = QuoteProjectItem(
        project_id=project_id,
        product_id=item_in.product_id,
        log_id=item_in.log_id,
        product_name=item_in.product_name,
        offer_title=item_in.offer_title,
        vendor_name=item_in.vendor_name,
        product_url=item_in.product_url,
        image_url=item_in.image_url,
        quantity=max(1, item_in.quantity),
        unit_cost_usd=cost,
        shipping_usd=shipping,
        margin_percentage=margin,
        unit_price_usd=unit_price,
        notes=item_in.notes
    )
    db.add(new_item)
    await db.commit()
    project_full = await get_project_with_items(project_id, db)
    return compute_project_totals(project_full)

@router.put("/projects/{project_id}/items/{item_id}", response_model=QuoteProjectResponse, summary="Modificar cantidad, flete o margen de un ítem")
async def update_item(project_id: int, item_id: int, item_data: QuoteItemUpdate, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(QuoteProjectItem)
        .where(QuoteProjectItem.item_id == item_id, QuoteProjectItem.project_id == project_id)
    )
    item = result.scalars().first()
    if not item:
        raise HTTPException(status_code=404, detail="Ítem no encontrado en este proyecto")

    if item_data.quantity is not None:
        item.quantity = max(1, item_data.quantity)
    if item_data.unit_cost_usd is not None:
        item.unit_cost_usd = max(0.0, item_data.unit_cost_usd)
    if item_data.shipping_usd is not None:
        item.shipping_usd = max(0.0, item_data.shipping_usd)
    if item_data.margin_percentage is not None:
        item.margin_percentage = max(0.0, item_data.margin_percentage)
    if item_data.notes is not None:
        item.notes = item_data.notes

    # Recalcular precio unitario
    cost = float(item.unit_cost_usd or 0.0)
    shipping = float(item.shipping_usd or 0.0)
    margin = float(item.margin_percentage or 0.0)
    item.unit_price_usd = round((cost + shipping) * (1.0 + margin / 100.0), 2)

    await db.commit()
    project_full = await get_project_with_items(project_id, db)
    return compute_project_totals(project_full)

@router.delete("/projects/{project_id}/items/{item_id}", response_model=QuoteProjectResponse, summary="Eliminar ítem del proyecto")
async def delete_item(project_id: int, item_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(QuoteProjectItem)
        .where(QuoteProjectItem.item_id == item_id, QuoteProjectItem.project_id == project_id)
    )
    item = result.scalars().first()
    if not item:
        raise HTTPException(status_code=404, detail="Ítem no encontrado en este proyecto")

    await db.delete(item)
    await db.commit()
    project_full = await get_project_with_items(project_id, db)
    return compute_project_totals(project_full)

@router.get("/projects/{project_id}/export/excel", summary="Exportar cotización formal a Excel con fórmulas")
async def export_excel(project_id: int, db: AsyncSession = Depends(get_db)):
    project = await get_project_with_items(project_id, db)
    if not project:
        raise HTTPException(status_code=404, detail="Proyecto de cotización no encontrado")

    excel_buffer = build_excel_quote(project, project.items)
    filename = f"Cotizacion_COT_{project.project_id:04d}_{project.project_name.replace(' ', '_')}.xlsx"

    return StreamingResponse(
        excel_buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )
