from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime

class ProductCreate(BaseModel):
    product_name: str
    brand_id: int
    category_id: int
    model_number: Optional[str] = None
    part_number: Optional[str] = None
    description: Optional[str] = None

class BrandCreate(BaseModel):
    brand_name: str

class BrandResponse(BaseModel):
    brand_id: int
    brand_name: str
    
    class Config:
        orm_mode = True

class CategoryCreate(BaseModel):
    category_name: str

class CategoryResponse(BaseModel):
    category_id: int
    category_name: str
    
    class Config:
        orm_mode = True

class ProductResponse(BaseModel):
    product_id: int
    product_name: str
    brand: Optional[BrandResponse] = None
    category: Optional[CategoryResponse] = None
    model_number: Optional[str] = None
    part_number: Optional[str] = None
    description: Optional[str] = None
    
    class Config:
        orm_mode = True

class DealResponse(BaseModel):
    log_id: int
    scraped_at: datetime
    price_original: float
    currency_code: str = "USD"
    currency_symbol: str = "$"
    price_usd: float
    stock_status: str
    product_name: str
    vendor_name: str
    product_url: Optional[str] = None
    offer_title: Optional[str] = None
    
    class Config:
        orm_mode = True

class CurrencyResponse(BaseModel):
    currency_id: int
    currency_code: str
    currency_name: str
    symbol: str

    class Config:
        orm_mode = True

class VendorCreate(BaseModel):
    vendor_name: str
    country_code: str = "US"
    website: Optional[str] = None
    contact_email: Optional[str] = None
    default_currency_id: int = 1
    is_active: bool = True

class VendorUpdate(BaseModel):
    vendor_name: Optional[str] = None
    country_code: Optional[str] = None
    website: Optional[str] = None
    contact_email: Optional[str] = None
    default_currency_id: Optional[int] = None
    is_active: Optional[bool] = None

class VendorResponse(BaseModel):
    vendor_id: int
    vendor_name: str
    country_code: str
    website: Optional[str] = None
    contact_email: Optional[str] = None
    default_currency_id: int
    is_active: bool
    created_at: datetime
    currency: Optional[CurrencyResponse] = None
    total_catalogs: int = 0
    has_driver: bool = True

    class Config:
        orm_mode = True

# ==========================================
# ESQUEMAS DE CANASTA Y PROYECTOS DE COTIZACIÓN (SPRINT 2)
# ==========================================

class QuoteItemCreate(BaseModel):
    product_id: Optional[int] = None
    log_id: Optional[int] = None
    product_name: str
    offer_title: Optional[str] = None
    vendor_name: Optional[str] = None
    product_url: Optional[str] = None
    image_url: Optional[str] = None
    quantity: int = 1
    unit_cost_usd: float = 0.0
    shipping_usd: float = 0.0
    margin_percentage: float = 15.0
    notes: Optional[str] = None

class QuoteItemUpdate(BaseModel):
    quantity: Optional[int] = None
    unit_cost_usd: Optional[float] = None
    shipping_usd: Optional[float] = None
    margin_percentage: Optional[float] = None
    notes: Optional[str] = None

class QuoteItemResponse(BaseModel):
    item_id: int
    project_id: int
    product_id: Optional[int] = None
    log_id: Optional[int] = None
    product_name: str
    offer_title: Optional[str] = None
    vendor_name: Optional[str] = None
    product_url: Optional[str] = None
    image_url: Optional[str] = None
    quantity: int
    unit_cost_usd: float
    shipping_usd: float
    margin_percentage: float
    unit_price_usd: float
    subtotal_usd: float
    created_at: datetime

    class Config:
        orm_mode = True

class QuoteProjectCreate(BaseModel):
    project_name: str
    client_name: Optional[str] = "Cirion Technologies / Interno"
    notes: Optional[str] = None

class QuoteProjectUpdate(BaseModel):
    project_name: Optional[str] = None
    client_name: Optional[str] = None
    status: Optional[str] = None
    notes: Optional[str] = None

class QuoteProjectResponse(BaseModel):
    project_id: int
    project_name: str
    client_name: str
    status: str
    notes: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None
    items: List[QuoteItemResponse] = []
    total_cost_usd: float = 0.0
    total_shipping_usd: float = 0.0
    subtotal_usd: float = 0.0
    tax_usd: float = 0.0
    total_usd: float = 0.0

    class Config:
        orm_mode = True

# ==========================================
# ESQUEMAS DE DIVISAS Y TIPO DE CAMBIO
# ==========================================

class CurrencyRateResponse(BaseModel):
    currency_id: int
    currency_code: str
    currency_name: str
    symbol: str
    rate_to_usd: float
    rate_from_usd: float
    rate_date: Optional[datetime] = None
    source: Optional[str] = None

    class Config:
        orm_mode = True

class ManualRateCreate(BaseModel):
    currency_code: str
    rate_from_usd: float
    source: Optional[str] = "Ajuste Manual"

class ExchangeRateHistoryResponse(BaseModel):
    exchange_rate_id: int
    currency_id: int
    currency_code: str
    currency_name: Optional[str] = None
    symbol: Optional[str] = None
    rate_to_usd: float
    rate_from_usd: float
    rate_date: datetime
    source: Optional[str] = None

    class Config:
        orm_mode = True

class CurrencySyncResponse(BaseModel):
    success: bool
    message: str
    synced_count: int
    rates: List[dict] = []

# ==========================================
# ESQUEMAS DE INGESTA B2B MAYORISTA
# ==========================================

class B2BFilePreviewResponse(BaseModel):
    file_name: str
    file_size: int = 0
    columns: List[str] = []
    preview_rows: List[dict] = []
    total_estimated_rows: int = 0
    suggested_mapping: dict = {}

class B2BImportResponse(BaseModel):
    success: bool
    message: str
    total_processed: int
    imported_count: int
    updated_count: int
    errors_count: int
    vendor_id: int
    filename: str

# ==========================================
# ESQUEMAS DE ALERTAS MULTICANAL (SPRINT 5)
# ==========================================

class AlertRuleCreate(BaseModel):
    product_id: int
    vendor_id: Optional[int] = None
    condition_type: str = "PRICE_BELOW"
    threshold_value: float = 0.0
    is_percentage: bool = False
    notify_in_app: bool = True
    notify_email: bool = False
    notify_telegram: bool = False
    recipient_email: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    email_frequency: str = "IMMEDIATE"
    is_active: bool = True


class AlertRuleUpdate(BaseModel):
    vendor_id: Optional[int] = None
    condition_type: Optional[str] = None
    threshold_value: Optional[float] = None
    is_percentage: Optional[bool] = None
    notify_in_app: Optional[bool] = None
    notify_email: Optional[bool] = None
    notify_telegram: Optional[bool] = None
    recipient_email: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    email_frequency: Optional[str] = None
    is_active: Optional[bool] = None


class AlertRuleResponse(BaseModel):
    rule_id: int
    product_id: int
    product_name: Optional[str] = None
    vendor_id: Optional[int] = None
    vendor_name: Optional[str] = None
    condition_type: str
    threshold_value: float
    is_percentage: bool
    notify_in_app: bool
    notify_email: bool
    notify_telegram: bool
    recipient_email: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    email_frequency: str
    is_active: bool
    snoozed_until: Optional[datetime] = None
    snooze_indefinite: bool = False
    last_triggered_at: Optional[datetime] = None
    created_at: datetime

    class Config:
        orm_mode = True


class SnoozeRequest(BaseModel):
    hours: Optional[int] = 24
    indefinite: bool = False


class AlertEventResponse(BaseModel):
    event_id: int
    rule_id: int
    product_id: int
    product_name: Optional[str] = None
    vendor_id: Optional[int] = None
    vendor_name: Optional[str] = None
    log_id: Optional[int] = None
    previous_price_usd: Optional[float] = None
    detected_price_usd: float
    savings_pct: Optional[float] = None
    message: str
    product_url: Optional[str] = None
    is_read: bool
    triggered_at: datetime

    class Config:
        orm_mode = True


class AlertLogResponse(BaseModel):
    alert_log_id: int
    event_id: int
    channel: str
    recipient: Optional[str] = None
    delivery_status: str
    error_detail: Optional[str] = None
    sent_at: datetime

    class Config:
        orm_mode = True


class SimulatePriceRequest(BaseModel):
    product_id: int
    vendor_id: Optional[int] = None
    new_price_usd: Optional[float] = None
    price_usd: Optional[float] = None
    stock_status: str = "IN_STOCK"
    product_url: Optional[str] = None
    bypass_rate_limit: bool = False


class TestTelegramRequest(BaseModel):
    chat_id: Optional[str] = None
    message: Optional[str] = None


class TestEmailRequest(BaseModel):
    recipient_email: Optional[str] = None
