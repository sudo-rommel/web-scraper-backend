import enum
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    Boolean,
    Numeric,
    ForeignKey,
    DateTime,
    Enum,
    SmallInteger,
    BigInteger,
    JSON,
    Index,
)
from sqlalchemy.orm import relationship
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func
from app.db.database import Base

# Tipo JSON portable: JSONB nativo en PostgreSQL y JSON estandar en SQLite (tests)
PortableJSON = JSON().with_variant(JSONB(), "postgresql")
PortableSmallPK = SmallInteger().with_variant(Integer(), "sqlite")
PortableBigPK = BigInteger().with_variant(Integer(), "sqlite")


class StockStatus(enum.Enum):
    IN_STOCK = "IN_STOCK"
    OUT_OF_STOCK = "OUT_OF_STOCK"
    LIMITED = "LIMITED"
    UNKNOWN = "UNKNOWN"


class UserRole(str, enum.Enum):
    ADMIN = "ADMIN"
    ANALYST = "ANALYST"
    VIEWER = "VIEWER"


class AlertConditionType(str, enum.Enum):
    PRICE_BELOW = "PRICE_BELOW"
    PRICE_ABOVE = "PRICE_ABOVE"
    PRICE_DROP_PCT = "PRICE_DROP_PCT"
    STOCK_RECOVERY = "STOCK_RECOVERY"


class Currency(Base):
    __tablename__ = "currencies"
    currency_id = Column(PortableSmallPK, primary_key=True, index=True, autoincrement=True)
    currency_code = Column(String(3), nullable=False, unique=True)
    currency_name = Column(String(50), nullable=False)
    symbol = Column(String(5), nullable=False)


class ExchangeRate(Base):
    __tablename__ = "exchange_rates"
    exchange_rate_id = Column(PortableBigPK, primary_key=True, autoincrement=True)
    currency_id = Column(SmallInteger, ForeignKey("currencies.currency_id"), nullable=False)
    rate_to_usd = Column(Numeric(18, 6), nullable=False)
    rate_date = Column(DateTime(timezone=True), nullable=False)
    source = Column(String(100))


class ProductCategory(Base):
    __tablename__ = "product_categories"
    category_id = Column(PortableSmallPK, primary_key=True, autoincrement=True)
    category_name = Column(String(100), nullable=False, unique=True)
    description = Column(Text)
    parent_category_id = Column(SmallInteger, ForeignKey("product_categories.category_id"))


class Brand(Base):
    __tablename__ = "brands"
    brand_id = Column(PortableSmallPK, primary_key=True, autoincrement=True)
    brand_name = Column(String(100), nullable=False, unique=True)
    website = Column(String(512))


class Product(Base):
    __tablename__ = "products"
    product_id = Column(Integer, primary_key=True)
    product_name = Column(String(255), nullable=False)
    brand_id = Column(SmallInteger, ForeignKey("brands.brand_id"), nullable=False)
    category_id = Column(SmallInteger, ForeignKey("product_categories.category_id"), nullable=False)
    model_number = Column(String(100))
    part_number = Column(String(100))
    description = Column(Text)
    specifications = Column(PortableJSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    brand = relationship("Brand", lazy="joined")
    category = relationship("ProductCategory", lazy="joined")


class Vendor(Base):
    __tablename__ = "vendors"
    vendor_id = Column(Integer, primary_key=True)
    vendor_name = Column(String(255), nullable=False)
    country_code = Column(String(2), nullable=False)
    website = Column(String(512))
    contact_email = Column(String(255))
    default_currency_id = Column(SmallInteger, ForeignKey("currencies.currency_id"), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    # [SCRAP-01] Programacion recurrente por proveedor
    scraping_interval_hours = Column(Integer, nullable=False, default=12)
    next_run_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    currency = relationship("Currency", lazy="joined")


class VendorCatalog(Base):
    __tablename__ = "vendor_catalog"
    catalog_id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.product_id"), nullable=False)
    vendor_id = Column(Integer, ForeignKey("vendors.vendor_id"), nullable=False)
    vendor_sku = Column(String(150), nullable=False)
    product_url = Column(String(2048), nullable=False)
    currency_id = Column(SmallInteger, ForeignKey("currencies.currency_id"), nullable=False)
    scraping_enabled = Column(Boolean, nullable=False, default=True)
    scraping_frequency = Column(Integer, nullable=False, default=60)
    last_scraped_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ScrapingLog(Base):
    __tablename__ = "scraping_logs"
    __table_args__ = (
        Index("idx_scraping_logs_scraped_at", "scraped_at"),
        Index("idx_scraping_logs_catalog_id", "catalog_id"),
    )
    log_id = Column(PortableBigPK, primary_key=True, autoincrement=True)
    catalog_id = Column(Integer, ForeignKey("vendor_catalog.catalog_id"), nullable=False)
    scraped_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    price_original = Column(Numeric(18, 4), nullable=False)
    currency_id = Column(SmallInteger, ForeignKey("currencies.currency_id"), nullable=False)
    exchange_rate_id = Column(BigInteger, ForeignKey("exchange_rates.exchange_rate_id"), nullable=False)
    price_usd = Column(Numeric(18, 4), nullable=False)
    stock_status = Column(
        Enum(StockStatus, name="stock_status_t", create_type=False),
        nullable=False,
        default=StockStatus.UNKNOWN,
    )
    stock_quantity = Column(Integer)
    http_status_code = Column(SmallInteger)
    scraping_ms = Column(Integer)
    error_message = Column(Text)
    raw_data = Column(PortableJSON)


# ==========================================
# MODULO DE SEGURIDAD (RBAC - TABLA USERS)
# ==========================================
class User(Base):
    __tablename__ = "users"
    user_id = Column(Integer, primary_key=True, index=True)
    username = Column(String(100), nullable=False, unique=True, index=True)
    email = Column(String(255), nullable=False, unique=True, index=True)
    full_name = Column(String(255))
    password_hash = Column(String(255), nullable=False)
    role = Column(String(30), nullable=False, default=UserRole.VIEWER.value)
    is_active = Column(Boolean, nullable=False, default=True)
    telegram_chat_id = Column(String(100))
    email_digest_mode = Column(String(20), nullable=False, default="IMMEDIATE")
    last_login_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


# ==========================================
# SPRINT 5: MOTOR DE ALERTAS Y NOTIFICACIONES
# ==========================================
class AlertRule(Base):
    __tablename__ = "alert_rules"
    rule_id = Column(Integer, primary_key=True, index=True)
    product_id = Column(Integer, ForeignKey("products.product_id", ondelete="CASCADE"), nullable=False, index=True)
    vendor_id = Column(Integer, ForeignKey("vendors.vendor_id", ondelete="SET NULL"), nullable=True)
    user_id = Column(Integer, ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True)
    condition_type = Column(String(30), nullable=False, default=AlertConditionType.PRICE_BELOW.value)
    threshold_value = Column(Numeric(18, 4), nullable=False, default=0)
    is_percentage = Column(Boolean, nullable=False, default=False)
    notify_in_app = Column(Boolean, nullable=False, default=True)
    notify_email = Column(Boolean, nullable=False, default=False)
    notify_telegram = Column(Boolean, nullable=False, default=False)
    recipient_email = Column(String(255), nullable=True)
    telegram_chat_id = Column(String(100), nullable=True)
    email_frequency = Column(String(20), nullable=False, default="IMMEDIATE")
    is_active = Column(Boolean, nullable=False, default=True)
    snoozed_until = Column(DateTime(timezone=True), nullable=True)
    snooze_indefinite = Column(Boolean, nullable=False, default=False)
    last_triggered_at = Column(DateTime(timezone=True), nullable=True)
    last_triggered_price_usd = Column(Numeric(18, 4), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    product = relationship("Product", lazy="joined")
    vendor = relationship("Vendor", lazy="joined")


class AlertEvent(Base):
    __tablename__ = "alert_events"
    __table_args__ = (Index("idx_alert_events_triggered_at", "triggered_at"),)
    event_id = Column(Integer, primary_key=True, index=True)
    rule_id = Column(Integer, ForeignKey("alert_rules.rule_id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.product_id", ondelete="CASCADE"), nullable=False)
    vendor_id = Column(Integer, ForeignKey("vendors.vendor_id", ondelete="SET NULL"), nullable=True)
    log_id = Column(BigInteger, ForeignKey("scraping_logs.log_id", ondelete="SET NULL"), nullable=True)
    previous_price_usd = Column(Numeric(18, 4), nullable=True)
    detected_price_usd = Column(Numeric(18, 4), nullable=False)
    savings_pct = Column(Numeric(8, 2), nullable=True)
    message = Column(Text, nullable=False)
    product_url = Column(String(2048), nullable=True)
    is_read = Column(Boolean, nullable=False, default=False)
    triggered_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    product = relationship("Product", lazy="joined")
    vendor = relationship("Vendor", lazy="joined")


class AlertLog(Base):
    __tablename__ = "alert_logs"
    __table_args__ = (Index("idx_alert_logs_sent_at", "sent_at"),)
    alert_log_id = Column(Integer, primary_key=True, index=True)
    event_id = Column(Integer, ForeignKey("alert_events.event_id", ondelete="CASCADE"), nullable=False, index=True)
    channel = Column(String(20), nullable=False)  # IN_APP, EMAIL, TELEGRAM
    recipient = Column(String(255), nullable=True)
    payload = Column(PortableJSON, nullable=True)
    delivery_status = Column(String(30), nullable=False, default="SENT")
    error_detail = Column(Text, nullable=True)
    sent_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
