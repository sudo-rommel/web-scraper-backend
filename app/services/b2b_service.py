import io
import os
import re
import csv
import logging
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple, Any
import openpyxl
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import desc

from app.models.models import (
    Vendor, 
    Product, 
    Brand, 
    ProductCategory, 
    VendorCatalog, 
    ScrapingLog, 
    StockStatus, 
    Currency, 
    ExchangeRate,
    B2BImport
)

logger = logging.getLogger("b2b_service")

def _normalize_header(h: str) -> str:
    return str(h).strip().lower().replace("_", " ").replace("-", " ")

def suggest_column_mapping(headers: List[str]) -> Dict[str, Optional[str]]:
    """
    Heurística inteligente para detectar columnas en hojas de cálculo de mayoristas IT
    (Deltron, Ingram Micro, Wesco, Tech Data, Nexus, etc.).
    """
    mapping = {
        "part_number_col": None,
        "name_col": None,
        "price_col": None,
        "currency_col": None,
        "stock_col": None,
        "brand_col": None,
        "category_col": None
    }
    
    pn_keywords = ["part number", "partnumber", "pn", "p/n", "sku", "codigo", "código", "cod fabricante", "código fabricante", "item", "modelo", "num parte"]
    name_keywords = ["descripcion", "descripción", "nombre", "producto", "name", "title", "detalle", "especificacion"]
    price_keywords = ["precio", "precio venta", "precio distribuidor", "price", "costo", "unit price", "p. venta", "p venta", "p. distribuidor", "dealer", "distribuidor"]
    curr_keywords = ["moneda", "currency", "divisa", "mon"]
    stock_keywords = ["stock", "disponible", "cantidad", "qty", "existencia", "disp"]
    brand_keywords = ["marca", "brand", "fabricante", "manufacturer"]
    cat_keywords = ["categoria", "categoría", "category", "linea", "línea", "familia", "grupo"]

    for h in headers:
        norm = _normalize_header(h)
        if not mapping["part_number_col"] and any(k == norm or k in norm for k in pn_keywords):
            mapping["part_number_col"] = h
            continue
        if not mapping["price_col"] and any(k == norm or k in norm for k in price_keywords):
            mapping["price_col"] = h
            continue
        if not mapping["name_col"] and any(k == norm or k in norm for k in name_keywords):
            mapping["name_col"] = h
            continue
        if not mapping["currency_col"] and any(k == norm or k in norm for k in curr_keywords):
            mapping["currency_col"] = h
            continue
        if not mapping["stock_col"] and any(k == norm or k in norm for k in stock_keywords):
            mapping["stock_col"] = h
            continue
        if not mapping["brand_col"] and any(k == norm or k in norm for k in brand_keywords):
            mapping["brand_col"] = h
            continue
        if not mapping["category_col"] and any(k == norm or k in norm for k in cat_keywords):
            mapping["category_col"] = h
            continue

    return mapping

def read_tabular_rows(file_bytes: bytes, filename: str, max_rows: Optional[int] = None) -> Tuple[List[str], List[Dict[str, Any]]]:
    """
    Lee archivos .xlsx, .xls o .csv y devuelve (headers, lista de dicts de filas).
    """
    lower_name = filename.lower()
    
    if lower_name.endswith(".csv"):
        # Detectar encoding (utf-8, latin-1)
        content = None
        for enc in ["utf-8-sig", "utf-8", "latin-1", "cp1252"]:
            try:
                content = file_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if content is None:
            content = file_bytes.decode("latin-1", errors="replace")

        # Detectar delimitador (, o ;)
        sample = content[:2048]
        delimiter = ";" if sample.count(";") > sample.count(",") else ","
        reader = csv.DictReader(io.StringIO(content), delimiter=delimiter)
        headers = [h.strip() for h in (reader.fieldnames or []) if h]
        
        rows = []
        for i, r in enumerate(reader):
            if max_rows and i >= max_rows:
                break
            # Limpiar valores vacíos o nulos
            cleaned_row = {k.strip(): str(v).strip() if v is not None else "" for k, v in r.items() if k}
            if any(cleaned_row.values()):
                rows.append(cleaned_row)
        return headers, rows

    elif lower_name.endswith((".xlsx", ".xlsm", ".xltx")):
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        
        best_sheet = wb.active
        best_header_row_idx = None
        best_headers: List[str] = []
        best_score = -1

        # Evaluar todas las hojas para encontrar la tabla real de productos/precios
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            for row_idx, row_values in enumerate(ws.iter_rows(max_row=25, values_only=True), start=1):
                valid_cells = [str(c).strip() for c in row_values if c is not None and str(c).strip()]
                if len(valid_cells) < 2:
                    continue
                candidate_headers = [
                    str(c).strip() if (c is not None and str(c).strip()) else f"Col_{i+1}"
                    for i, c in enumerate(row_values)
                ]
                sug = suggest_column_mapping(candidate_headers)
                score = sum(1 for v in sug.values() if v is not None)
                # Priorizar fuertemente hojas que tengan Precio + (Part Number o Nombre)
                if sug.get("price_col"):
                    score += 3
                if sug.get("part_number_col"):
                    score += 2
                if sug.get("name_col"):
                    score += 2

                if score > best_score:
                    best_score = score
                    best_sheet = ws
                    best_header_row_idx = row_idx
                    best_headers = candidate_headers

        if not best_header_row_idx:
            wb.close()
            return [], []

        rows = []
        for row_idx, row_values in enumerate(best_sheet.iter_rows(min_row=best_header_row_idx + 1, values_only=True), start=1):
            if max_rows and len(rows) >= max_rows:
                break
            if not any(row_values):
                continue
            row_dict = {}
            for col_idx, h in enumerate(best_headers):
                val = row_values[col_idx] if col_idx < len(row_values) else None
                row_dict[h] = str(val).strip() if val is not None else ""
            if any(row_dict.values()):
                rows.append(row_dict)
                
        wb.close()
        return best_headers, rows

    else:
        raise ValueError(f"Formato no soportado para '{filename}'. Debe ser archivo .xlsx o .csv.")

def parse_price_value(val_str: Any) -> Optional[float]:
    """Limpia cadenas como '$ 1,250.00', 'S/. 4,500.50' a float."""
    if val_str is None:
        return None
    if isinstance(val_str, (int, float)):
        return float(val_str)
    s = str(val_str).strip().replace("$", "").replace("S/.", "").replace("S/", "").replace("USD", "").replace("PEN", "").strip()
    # Si tiene formato europeo (1.200,50) vs americano (1,200.50)
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s and "." not in s:
        # Puede ser 1250,50 o 1,250
        parts = s.split(",")
        if len(parts[-1]) == 2:
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")
    try:
        f = float(s)
        return f if f > 0 else None
    except ValueError:
        return None

async def preview_b2b_file(file_bytes: bytes, filename: str) -> Dict[str, Any]:
    """Genera una vista previa rápida de las primeras 5 filas y sugiere el mapeo de columnas."""
    headers, rows = read_tabular_rows(file_bytes, filename, max_rows=5)
    suggested = suggest_column_mapping(headers)
    
    # Contar filas aproximadas
    _, full_sample = read_tabular_rows(file_bytes, filename, max_rows=1000)
    
    return {
        "file_name": filename,
        "file_size": len(file_bytes),
        "columns": headers,
        "preview_rows": rows[:5],
        "total_estimated_rows": len(full_sample),
        "suggested_mapping": suggested
    }

async def execute_b2b_import(
    db: AsyncSession,
    file_bytes: bytes,
    filename: str,
    vendor_id: int,
    mapping: Dict[str, Optional[str]],
    default_currency_code: str = "USD"
) -> Dict[str, Any]:
    """
    Procesa el archivo completo, cruza por Part Number o crea productos,
    actualiza vendor_catalog y genera registros de precios en scraping_logs.
    """
    # 1. Validar proveedor
    v_res = await db.execute(select(Vendor).where(Vendor.vendor_id == vendor_id))
    vendor = v_res.scalars().first()
    if not vendor:
        raise ValueError(f"Proveedor con ID {vendor_id} no encontrado.")

    # 2. Catálogo de monedas y últimas tasas
    currencies_res = await db.execute(select(Currency))
    currencies_by_code = {c.currency_code.upper(): c for c in currencies_res.scalars().all()}
    
    # Obtener última tasa por moneda
    rates_res = await db.execute(
        select(ExchangeRate).order_by(desc(ExchangeRate.rate_date), desc(ExchangeRate.exchange_rate_id))
    )
    all_rates = rates_res.scalars().all()
    latest_rate_by_cur_id = {}
    for r in all_rates:
        if r.currency_id not in latest_rate_by_cur_id:
            latest_rate_by_cur_id[r.currency_id] = r

    default_cur = currencies_by_code.get(default_currency_code.upper()) or currencies_by_code.get("USD")
    
    # Fallback si no hay tasa registrada para la moneda
    usd_cur = currencies_by_code.get("USD")
    default_rate_to_usd = 1.0

    # 3. Leer todas las filas
    headers, rows = read_tabular_rows(file_bytes, filename)
    if not rows:
        raise ValueError("El archivo no contiene filas con datos procesables.")

    pn_col = mapping.get("part_number_col")
    name_col = mapping.get("name_col")
    price_col = mapping.get("price_col")
    curr_col = mapping.get("currency_col")
    stock_col = mapping.get("stock_col")
    brand_col = mapping.get("brand_col")
    cat_col = mapping.get("category_col")

    if not price_col:
        raise ValueError("Debe asignarse al menos una columna para el Precio.")
    if not pn_col and not name_col:
        raise ValueError("Debe asignarse al menos una columna para Part Number o Nombre del Producto.")

    # Cache de marcas y categorías para evitar queries repetitivas
    brands_res = await db.execute(select(Brand))
    brands_by_name = {b.brand_name.strip().lower(): b for b in brands_res.scalars().all()}
    
    cats_res = await db.execute(select(ProductCategory))
    cats_by_name = {c.category_name.strip().lower(): c for c in cats_res.scalars().all()}
    
    # Categoría default
    default_cat = cats_by_name.get("hardware it") or next(iter(cats_by_name.values()), None)
    if not default_cat:
        default_cat = ProductCategory(category_name="Hardware IT General", description="Categoría asignada a importaciones B2B")
        db.add(default_cat)
        await db.flush()
        cats_by_name["hardware it"] = default_cat

    # Marca default
    default_brand = brands_by_name.get("generico") or next(iter(brands_by_name.values()), None)
    if not default_brand:
        default_brand = Brand(brand_name="Genérico / Varios", website=vendor.website)
        db.add(default_brand)
        await db.flush()
        brands_by_name["generico"] = default_brand

    # Cache de productos por Part Number y Model Number
    prods_res = await db.execute(select(Product))
    prods = prods_res.scalars().all()
    prods_by_pn = {}
    for p in prods:
        if p.part_number:
            prods_by_pn[p.part_number.strip().upper()] = p
        if p.model_number:
            prods_by_pn[p.model_number.strip().upper()] = p

    # Cache de vendor_catalogs
    cats_query = await db.execute(select(VendorCatalog).where(VendorCatalog.vendor_id == vendor_id))
    existing_catalogs = {vc.product_id: vc for vc in cats_query.scalars().all()}

    matched_count = 0
    created_count = 0
    processed_count = 0
    now_utc = datetime.now(timezone.utc)

    for r in rows:
        raw_price = r.get(price_col) if price_col else None
        price_val = parse_price_value(raw_price)
        if price_val is None or price_val <= 0:
            continue

        pn_val = r.get(pn_col, "").strip() if pn_col else ""
        name_val = r.get(name_col, "").strip() if name_col else ""
        if not pn_val and not name_val:
            continue

        processed_count += 1

        # Determinar Moneda de la fila
        row_cur_code = (r.get(curr_col, "").strip().upper() if curr_col else "") or default_currency_code.upper()
        cur_obj = currencies_by_code.get(row_cur_code) or default_cur
        cur_id = cur_obj.currency_id

        # Tasa de cambio para esta moneda
        rate_record = latest_rate_by_cur_id.get(cur_id)
        if rate_record:
            exchange_rate_id = rate_record.exchange_rate_id
            rate_to_usd = float(rate_record.rate_to_usd)
        else:
            # Fallback seguro con USD
            usd_rate = latest_rate_by_cur_id.get(usd_cur.currency_id) if usd_cur else None
            exchange_rate_id = usd_rate.exchange_rate_id if usd_rate else 1
            rate_to_usd = 1.0

        price_usd = round(price_val * rate_to_usd, 4)

        # Buscar producto existente por Part Number
        matched_product = None
        if pn_val and pn_val.upper() in prods_by_pn:
            matched_product = prods_by_pn[pn_val.upper()]
            matched_count += 1
        else:
            # Si no existe, crear Brand si viene especificada
            brand_val = r.get(brand_col, "").strip() if brand_col else ""
            brand_obj = default_brand
            if brand_val:
                b_key = brand_val.lower()
                if b_key in brands_by_name:
                    brand_obj = brands_by_name[b_key]
                else:
                    brand_obj = Brand(brand_name=brand_val)
                    db.add(brand_obj)
                    await db.flush()
                    brands_by_name[b_key] = brand_obj

            # Crear Category si viene especificada
            cat_val = r.get(cat_col, "").strip() if cat_col else ""
            cat_obj = default_cat
            if cat_val:
                c_key = cat_val.lower()
                if c_key in cats_by_name:
                    cat_obj = cats_by_name[c_key]
                else:
                    cat_obj = ProductCategory(category_name=cat_val)
                    db.add(cat_obj)
                    await db.flush()
                    cats_by_name[c_key] = cat_obj

            # Crear nuevo Producto
            matched_product = Product(
                product_name=name_val or f"Producto IT P/N: {pn_val}",
                brand_id=brand_obj.brand_id,
                category_id=cat_obj.category_id,
                part_number=pn_val or None,
                model_number=pn_val or None,
                description=f"Importado automáticamente de lista B2B mayorista: {vendor.vendor_name}"
            )
            db.add(matched_product)
            await db.flush()
            if pn_val:
                prods_by_pn[pn_val.upper()] = matched_product
            created_count += 1

        # Vincular con VendorCatalog
        catalog_entry = existing_catalogs.get(matched_product.product_id)
        if not catalog_entry:
            catalog_entry = VendorCatalog(
                product_id=matched_product.product_id,
                vendor_id=vendor_id,
                vendor_sku=pn_val or f"SKU-{matched_product.product_id}",
                product_url=vendor.website or f"https://b2b.{vendor.vendor_name.lower().replace(' ', '')}.com",
                currency_id=cur_id,
                scraping_enabled=False, # Fuente manual B2B, no necesita scraper web
                last_scraped_at=now_utc
            )
            db.add(catalog_entry)
            await db.flush()
            existing_catalogs[matched_product.product_id] = catalog_entry
        else:
            catalog_entry.last_scraped_at = now_utc

        # Evaluar Stock
        stock_val = r.get(stock_col, "").strip().lower() if stock_col else ""
        stock_qty = None
        stock_st = StockStatus.IN_STOCK
        if stock_val:
            try:
                stock_qty = int(float(stock_val))
                stock_st = StockStatus.IN_STOCK if stock_qty > 0 else StockStatus.OUT_OF_STOCK
            except ValueError:
                if any(k in stock_val for k in ["agotado", "sin stock", "out", "0"]):
                    stock_st = StockStatus.OUT_OF_STOCK
                elif any(k in stock_val for k in ["limitado", "poco", "low"]):
                    stock_st = StockStatus.LIMITED
                else:
                    stock_st = StockStatus.IN_STOCK

        # Registrar en ScrapingLog (para alimentar inmediatamente la tabla de Deals y comparadores)
        log_entry = ScrapingLog(
            catalog_id=catalog_entry.catalog_id,
            scraped_at=now_utc,
            price_original=price_val,
            currency_id=cur_id,
            exchange_rate_id=exchange_rate_id,
            price_usd=price_usd,
            stock_status=stock_st,
            stock_quantity=stock_qty,
            http_status_code=200,
            scraping_ms=10,
            raw_data={
                "source": "B2B Excel Import",
                "file_name": filename,
                "vendor_name": vendor.vendor_name,
                "part_number": pn_val,
                "name": name_val or matched_product.product_name,
                "imported_at": now_utc.isoformat()
            }
        )
        db.add(log_entry)

    # 4. Guardar archivo físico en uploads/b2b/ para respaldo y descarga
    upload_dir = Path("uploads") / "b2b"
    upload_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", os.path.basename(filename))
    ts_prefix = now_utc.strftime("%Y%m%d_%H%M%S")
    stored_filename = f"{ts_prefix}_{vendor_id}_{safe_name}"
    stored_path = upload_dir / stored_filename
    stored_path.write_bytes(file_bytes)

    # 5. Registrar en historial de auditoría B2B
    b2b_rec = B2BImport(
        vendor_id=vendor_id,
        file_name=filename,
        file_size=len(file_bytes),
        total_rows=len(rows),
        matched_products=matched_count,
        created_products=created_count,
        status="COMPLETED" if processed_count > 0 else "EMPTY",
        imported_at=now_utc,
        raw_metadata={
            "processed_items": processed_count,
            "mapping": mapping,
            "vendor_name": vendor.vendor_name,
            "file_path": str(stored_path),
            "stored_filename": stored_filename
        }
    )
    db.add(b2b_rec)
    await db.commit()
    await db.refresh(b2b_rec)

    return {
        "import_id": b2b_rec.import_id,
        "vendor_id": vendor_id,
        "vendor_name": vendor.vendor_name,
        "file_name": filename,
        "file_size": len(file_bytes),
        "total_rows": len(rows),
        "matched_products": matched_count,
        "created_products": created_count,
        "status": b2b_rec.status,
        "imported_at": now_utc,
        "raw_metadata": b2b_rec.raw_metadata
    }

async def get_b2b_history(db: AsyncSession, limit: int = 50) -> List[Dict[str, Any]]:
    """Obtiene el historial de importaciones B2B."""
    query = (
        select(B2BImport, Vendor.vendor_name)
        .join(Vendor, B2BImport.vendor_id == Vendor.vendor_id)
        .order_by(desc(B2BImport.imported_at))
        .limit(limit)
    )
    res = await db.execute(query)
    rows = res.all()
    
    history = []
    for imp, v_name in rows:
        history.append({
            "import_id": imp.import_id,
            "vendor_id": imp.vendor_id,
            "vendor_name": v_name,
            "file_name": imp.file_name,
            "file_size": imp.file_size,
            "total_rows": imp.total_rows,
            "matched_products": imp.matched_products,
            "created_products": imp.created_products,
            "status": imp.status,
            "imported_at": imp.imported_at,
            "raw_metadata": imp.raw_metadata
        })
    return history
