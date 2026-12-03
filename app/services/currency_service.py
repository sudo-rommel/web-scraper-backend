import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional
import httpx
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import desc

from app.models.models import Currency, ExchangeRate

logger = logging.getLogger("currency_service")

# APIs de sincronización
OPEN_EXCHANGE_URL = "https://open.er-api.com/v6/latest/USD"
SUNAT_API_URL = "https://api.apis.net.pe/v1/tipo-cambio-sunat"

async def fetch_external_rates() -> Dict[str, Dict[str, any]]:
    """
    Obtiene las tasas de cambio de fuentes oficiales en tiempo real:
    - SUNAT Oficial (Perú) para PEN (tasa venta).
    - Open Exchange API (Bancos Centrales) para el resto de monedas de LATAM y globales.
    Retorna un diccionario: { "PEN": { "rate_from_usd": 3.465, "source": "SUNAT Oficial (Perú)" }, ... }
    """
    results: Dict[str, Dict[str, any]] = {
        "USD": {"rate_from_usd": 1.0, "source": "Base Oficial USD"}
    }
    
    async with httpx.AsyncClient(timeout=10.0) as client:
        # 1. Intentar obtener tasa oficial SUNAT para Perú
        try:
            sunat_resp = await client.get(SUNAT_API_URL)
            if sunat_resp.status_code == 200:
                sunat_data = sunat_resp.json()
                # En operaciones de compra/importación IT se usa la tasa venta oficial
                venta = float(sunat_data.get("venta") or sunat_data.get("compra"))
                if venta > 0:
                    results["PEN"] = {
                        "rate_from_usd": venta,
                        "source": f"SUNAT Oficial ({sunat_data.get('fecha', 'Hoy')})"
                    }
                    logger.info(f"Tasa SUNAT obtenida: 1 USD = {venta} PEN")
        except Exception as e:
            logger.warning(f"No se pudo consultar API SUNAT, usando fallback global: {e}")

        # 2. Consultar Open Exchange API para todas las divisas restantes
        try:
            global_resp = await client.get(OPEN_EXCHANGE_URL)
            if global_resp.status_code == 200:
                global_data = global_resp.json()
                rates = global_data.get("rates", {})
                for code, rate in rates.items():
                    # Si PEN ya fue registrado por SUNAT, conservamos SUNAT; de lo contrario fallback
                    if code not in results and isinstance(rate, (int, float)) and rate > 0:
                        results[code] = {
                            "rate_from_usd": float(rate),
                            "source": "Open Exchange Rates (Forex / Bancos Centrales)"
                        }
        except Exception as e:
            logger.error(f"Error consultando Open Exchange API: {e}")
            
    return results

async def sync_currencies_rates(db: AsyncSession) -> List[dict]:
    """
    Sincroniza todas las monedas registradas en la tabla `currencies` con las tasas oficiales.
    Calcula:
        rate_to_usd = 1 / rate_from_usd   (1 [Moneda] = X USD)
    Inserta un nuevo registro histórico en `exchange_rates`.
    """
    currencies_res = await db.execute(select(Currency).order_by(Currency.currency_id))
    db_currencies = currencies_res.scalars().all()
    
    external_rates = await fetch_external_rates()
    now_utc = datetime.now(timezone.utc)
    
    synced_list = []
    
    for cur in db_currencies:
        code = cur.currency_code.upper()
        if code in external_rates:
            rate_info = external_rates[code]
            rate_from_usd = rate_info["rate_from_usd"]
            source = rate_info["source"]
            
            # 1 [moneda] = X USD
            rate_to_usd = round(1.0 / rate_from_usd, 6) if rate_from_usd > 0 else 1.0
            
            new_rate = ExchangeRate(
                currency_id=cur.currency_id,
                rate_to_usd=rate_to_usd,
                rate_date=now_utc,
                source=source
            )
            db.add(new_rate)
            
            synced_list.append({
                "currency_id": cur.currency_id,
                "currency_code": cur.currency_code,
                "currency_name": cur.currency_name,
                "symbol": cur.symbol,
                "rate_to_usd": rate_to_usd,
                "rate_from_usd": rate_from_usd,
                "rate_date": now_utc,
                "source": source
            })
            
    await db.commit()
    return synced_list

async def get_all_latest_rates(db: AsyncSession) -> List[dict]:
    """
    Retorna la tasa vigente más reciente para cada moneda en la base de datos.
    Si una moneda aún no tiene tasa registrada en exchange_rates, calcula un valor por defecto o base.
    """
    currencies_res = await db.execute(select(Currency).order_by(Currency.currency_id))
    db_currencies = currencies_res.scalars().all()
    
    latest_rates = []
    for cur in db_currencies:
        # Buscar la tasa más reciente para este currency_id
        rate_res = await db.execute(
            select(ExchangeRate)
            .where(ExchangeRate.currency_id == cur.currency_id)
            .order_by(desc(ExchangeRate.rate_date), desc(ExchangeRate.exchange_rate_id))
            .limit(1)
        )
        latest_record = rate_res.scalars().first()
        
        if latest_record:
            rate_to_usd = float(latest_record.rate_to_usd)
            rate_from_usd = round(1.0 / rate_to_usd, 6) if rate_to_usd > 0 else 1.0
            latest_rates.append({
                "currency_id": cur.currency_id,
                "currency_code": cur.currency_code,
                "currency_name": cur.currency_name,
                "symbol": cur.symbol,
                "rate_to_usd": rate_to_usd,
                "rate_from_usd": rate_from_usd,
                "rate_date": latest_record.rate_date,
                "source": latest_record.source or "Sin especificar"
            })
        else:
            # Moneda sin tasa histórica registrada aún
            fallback_from_usd = 1.0 if cur.currency_code == "USD" else (3.75 if cur.currency_code == "PEN" else 1.0)
            fallback_to_usd = round(1.0 / fallback_from_usd, 6)
            latest_rates.append({
                "currency_id": cur.currency_id,
                "currency_code": cur.currency_code,
                "currency_name": cur.currency_name,
                "symbol": cur.symbol,
                "rate_to_usd": fallback_to_usd,
                "rate_from_usd": fallback_from_usd,
                "rate_date": None,
                "source": "Pendiente de primera sincronización"
            })
            
    return latest_rates

async def get_rates_history(db: AsyncSession, currency_code: Optional[str] = None, limit: int = 50) -> List[dict]:
    """
    Retorna el histórico de cambios de tasa ordenado descendentemente.
    """
    query = (
        select(ExchangeRate, Currency)
        .join(Currency, ExchangeRate.currency_id == Currency.currency_id)
        .order_by(desc(ExchangeRate.rate_date), desc(ExchangeRate.exchange_rate_id))
        .limit(limit)
    )
    if currency_code:
        query = query.where(Currency.currency_code == currency_code.upper())
        
    result = await db.execute(query)
    rows = result.all()
    
    history = []
    for rate_obj, cur_obj in rows:
        rate_to_usd = float(rate_obj.rate_to_usd)
        rate_from_usd = round(1.0 / rate_to_usd, 6) if rate_to_usd > 0 else 1.0
        history.append({
            "exchange_rate_id": rate_obj.exchange_rate_id,
            "currency_id": cur_obj.currency_id,
            "currency_code": cur_obj.currency_code,
            "currency_name": cur_obj.currency_name,
            "symbol": cur_obj.symbol,
            "rate_to_usd": rate_to_usd,
            "rate_from_usd": rate_from_usd,
            "rate_date": rate_obj.rate_date,
            "source": rate_obj.source
        })
    return history

async def set_manual_rate(db: AsyncSession, currency_code: str, rate_from_usd: float, source: str = "Ajuste Manual") -> dict:
    """
    Permite fijar manualmente una tasa de cambio contable o interna.
    """
    code = currency_code.upper()
    cur_res = await db.execute(select(Currency).where(Currency.currency_code == code))
    cur = cur_res.scalars().first()
    if not cur:
        raise ValueError(f"La divisa con código '{code}' no está registrada en el sistema.")
        
    if rate_from_usd <= 0:
        raise ValueError("La tasa de cambio debe ser un número positivo mayor a 0.")
        
    rate_to_usd = round(1.0 / rate_from_usd, 6)
    now_utc = datetime.now(timezone.utc)
    
    new_rate = ExchangeRate(
        currency_id=cur.currency_id,
        rate_to_usd=rate_to_usd,
        rate_date=now_utc,
        source=source
    )
    db.add(new_rate)
    await db.commit()
    await db.refresh(new_rate)
    
    return {
        "currency_id": cur.currency_id,
        "currency_code": cur.currency_code,
        "currency_name": cur.currency_name,
        "symbol": cur.symbol,
        "rate_to_usd": rate_to_usd,
        "rate_from_usd": rate_from_usd,
        "rate_date": now_utc,
        "source": source
    }
