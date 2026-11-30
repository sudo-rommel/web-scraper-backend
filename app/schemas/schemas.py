from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict


class ORMBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ==========================================
# PRODUCTOS, MARCAS, CATEGORIAS, OFERTAS
# ==========================================
class ProductCreate(BaseModel):
    product_name: str
    brand_id: int
    category_id: int
    model_number: Optional[str] = None
    part_number: Optional[str] = None
    description: Optional[str] = None


class BrandCreate(BaseModel):
    brand_name: str


class BrandResponse(ORMBase):
    brand_id: int
    brand_name: str


class CategoryCreate(BaseModel):
    category_name: str


class CategoryResponse(ORMBase):
    category_id: int
    category_name: str


class ProductResponse(ORMBase):
    product_id: int
    product_name: str
    brand: Optional[BrandResponse] = None
    category: Optional[CategoryResponse] = None
    model_number: Optional[str] = None
    part_number: Optional[str] = None
    description: Optional[str] = None


class DealResponse(ORMBase):
    log_id: int
    scraped_at: datetime
    price_original: float
    currency_code: str = "USD"
    currency_symbol: str = "$"
    price_usd: float
    stock_status: str
    stock_quantity: Optional[int] = None
    product_id: Optional[int] = None
    product_name: str
    vendor_id: Optional[int] = None
    vendor_name: str
    product_url: str
    offer_title: Optional[str] = None
    image_url: Optional[str] = None
    condition: Optional[str] = "NEW"
    warranty: Optional[str] = None
    rating: Optional[float] = None
    http_status_code: Optional[int] = None
    scraping_ms: Optional[int] = None


# ==========================================
# MONEDAS Y PROVEEDORES ([SCRAP-01])
# ==========================================
class CurrencyResponse(ORMBase):
    currency_id: int
    currency_code: str
    currency_name: str
    symbol: str


class VendorCreate(BaseModel):
    vendor_name: str
    country_code: str = "US"
    website: Optional[str] = None
    contact_email: Optional[str] = None
    default_currency_id: int = 1
    is_active: bool = True
    scraping_interval_hours: int = 12


class VendorUpdate(BaseModel):
    vendor_name: Optional[str] = None
    country_code: Optional[str] = None
    website: Optional[str] = None
    contact_email: Optional[str] = None
    default_currency_id: Optional[int] = None
    is_active: Optional[bool] = None
    scraping_interval_hours: Optional[int] = None


class VendorScheduleUpdate(BaseModel):
    scraping_interval_hours: int


class VendorResponse(ORMBase):
    vendor_id: int
    vendor_name: str
    country_code: str
    website: Optional[str] = None
    contact_email: Optional[str] = None
    default_currency_id: int
    is_active: bool
    scraping_interval_hours: int = 12
    next_run_at: Optional[datetime] = None
    created_at: datetime
    currency: Optional[CurrencyResponse] = None
    total_catalogs: int = 0
    has_driver: bool = True


# ==========================================
# LOGS DE EJECUCION Y METRICAS ([SCRAP-02])
# ==========================================
class ScrapingLogItem(BaseModel):
    log_id: int
    scraped_at: datetime
    product_id: int
    product_name: str
    part_number: Optional[str] = None
    vendor_id: int
    vendor_name: str
    price_original: float
    currency_code: str = "USD"
    price_usd: float
    stock_status: str
    stock_quantity: Optional[int] = None
    http_status_code: Optional[int] = None
    scraping_ms: Optional[int] = None
    error_message: Optional[str] = None
    condition: Optional[str] = None
    image_url: Optional[str] = None
    product_url: Optional[str] = None


class ScrapingLogsSummary(BaseModel):
    scans_today: int
    success_rate_pct: float
    avg_scraping_ms: float
    online_vendors: int
    total_vendors: int


class ScrapingLogsPageResponse(BaseModel):
    items: List[ScrapingLogItem]
    total: int
    page: int
    page_size: int
    summary: ScrapingLogsSummary


# ==========================================
# SEGURIDAD Y RBAC (TABLA USERS)
# ==========================================
class LoginRequest(BaseModel):
    username: str  # Acepta username o email
    password: str


class UserCreateRequest(BaseModel):
    username: str
    email: str
    full_name: Optional[str] = None
    password: str
    role: str = "VIEWER"
    telegram_chat_id: Optional[str] = None
    email_digest_mode: str = "IMMEDIATE"


class UserRoleUpdateRequest(BaseModel):
    role: str


class UserPreferencesUpdate(BaseModel):
    telegram_chat_id: Optional[str] = None
    email_digest_mode: Optional[str] = None
    full_name: Optional[str] = None


class UserResponse(ORMBase):
    user_id: int
    username: str
    email: str
    full_name: Optional[str] = None
    role: str
    is_active: bool
    telegram_chat_id: Optional[str] = None
    email_digest_mode: str = "IMMEDIATE"
    last_login_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    permissions: List[str] = []


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


# ==========================================
# SPRINT 5: REGLAS, EVENTOS Y LOGS DE ALERTA
# ==========================================
class AlertRuleCreate(BaseModel):
    product_id: int
    vendor_id: Optional[int] = None
    condition_type: str = "PRICE_BELOW"  # PRICE_BELOW, PRICE_ABOVE, PRICE_DROP_PCT, STOCK_RECOVERY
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


class AlertRuleResponse(ORMBase):
    rule_id: int
    product_id: int
    product_name: Optional[str] = None
    part_number: Optional[str] = None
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
    last_triggered_price_usd: Optional[float] = None
    created_at: datetime


class SnoozeRequest(BaseModel):
    duration: str = "24h"  # 24h, 7d, indefinite, clear


class AlertEventResponse(ORMBase):
    event_id: int
    rule_id: int
    product_id: int
    product_name: Optional[str] = None
    part_number: Optional[str] = None
    vendor_id: Optional[int] = None
    vendor_name: Optional[str] = None
    previous_price_usd: Optional[float] = None
    detected_price_usd: float
    savings_pct: Optional[float] = None
    message: str
    product_url: Optional[str] = None
    is_read: bool
    triggered_at: datetime


class AlertLogResponse(ORMBase):
    alert_log_id: int
    event_id: int
    channel: str
    recipient: Optional[str] = None
    payload: Optional[Dict[str, Any]] = None
    delivery_status: str
    error_detail: Optional[str] = None
    sent_at: datetime


class SimulatePriceRequest(BaseModel):
    product_id: int
    vendor_id: Optional[int] = None
    price_usd: float
    stock_status: str = "IN_STOCK"
    product_url: Optional[str] = None
    bypass_rate_limit: bool = True


class TestTelegramRequest(BaseModel):
    chat_id: Optional[str] = None


class TestEmailRequest(BaseModel):
    recipient_email: Optional[str] = None
