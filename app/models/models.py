import enum
from sqlalchemy import Column, Integer, String, Text, Boolean, Numeric, ForeignKey, DateTime, Enum, SmallInteger, BigInteger, Index
from sqlalchemy.orm import relationship
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func
from app.db.database import Base

class StockStatus(enum.Enum):
    IN_STOCK = 'IN_STOCK'
    OUT_OF_STOCK = 'OUT_OF_STOCK'
    LIMITED = 'LIMITED'
    UNKNOWN = 'UNKNOWN'

class Currency(Base):
    __tablename__ = 'currencies'
    currency_id = Column(SmallInteger, primary_key=True, index=True)
    currency_code = Column(String(3), nullable=False, unique=True)
    currency_name = Column(String(50), nullable=False)
    symbol = Column(String(5), nullable=False)

class ExchangeRate(Base):
    __tablename__ = 'exchange_rates'
    exchange_rate_id = Column(BigInteger, primary_key=True)
    currency_id = Column(SmallInteger, ForeignKey('currencies.currency_id'), nullable=False)
    rate_to_usd = Column(Numeric(18, 6), nullable=False)
    rate_date = Column(DateTime(timezone=True), nullable=False)
    source = Column(String(100))
    
    currency = relationship("Currency", lazy="joined")

class ProductCategory(Base):
    __tablename__ = 'product_categories'
    category_id = Column(SmallInteger, primary_key=True)
    category_name = Column(String(100), nullable=False, unique=True)
    description = Column(Text)
    parent_category_id = Column(SmallInteger, ForeignKey('product_categories.category_id'))

class Brand(Base):
    __tablename__ = 'brands'
    brand_id = Column(SmallInteger, primary_key=True)
    brand_name = Column(String(100), nullable=False, unique=True)
    website = Column(String(512))

class Product(Base):
    __tablename__ = 'products'
    product_id = Column(Integer, primary_key=True)
    product_name = Column(String(255), nullable=False)
    brand_id = Column(SmallInteger, ForeignKey('brands.brand_id'), nullable=False)
    category_id = Column(SmallInteger, ForeignKey('product_categories.category_id'), nullable=False)
    model_number = Column(String(100))
    part_number = Column(String(100))
    description = Column(Text)
    specifications = Column(JSONB)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    
    brand = relationship("Brand", lazy="joined")
    category = relationship("ProductCategory", lazy="joined")

class Vendor(Base):
    __tablename__ = 'vendors'
    vendor_id = Column(Integer, primary_key=True)
    vendor_name = Column(String(255), nullable=False)
    country_code = Column(String(2), nullable=False)
    website = Column(String(512))
    contact_email = Column(String(255))
    default_currency_id = Column(SmallInteger, ForeignKey('currencies.currency_id'), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    
    currency = relationship("Currency", lazy="joined")

class VendorCatalog(Base):
    __tablename__ = 'vendor_catalog'
    catalog_id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey('products.product_id'), nullable=False)
    vendor_id = Column(Integer, ForeignKey('vendors.vendor_id'), nullable=False)
    vendor_sku = Column(String(150), nullable=False)
    product_url = Column(String(2048), nullable=False)
    currency_id = Column(SmallInteger, ForeignKey('currencies.currency_id'), nullable=False)
    scraping_enabled = Column(Boolean, nullable=False, default=True)
    scraping_frequency = Column(Integer, nullable=False, default=60)
    last_scraped_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

class ScrapingLog(Base):
    __tablename__ = 'scraping_logs'
    log_id = Column(BigInteger, primary_key=True)
    catalog_id = Column(Integer, ForeignKey('vendor_catalog.catalog_id'), nullable=False)
    scraped_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    price_original = Column(Numeric(18, 4), nullable=False)
    currency_id = Column(SmallInteger, ForeignKey('currencies.currency_id'), nullable=False)
    exchange_rate_id = Column(BigInteger, ForeignKey('exchange_rates.exchange_rate_id'), nullable=False)
    price_usd = Column(Numeric(18, 4), nullable=False)
    stock_status = Column(Enum(StockStatus, name="stock_status_t", create_type=False), nullable=False, default=StockStatus.UNKNOWN)
    stock_quantity = Column(Integer)
    http_status_code = Column(SmallInteger)
    scraping_ms = Column(Integer)
    error_message = Column(Text)
    raw_data = Column(JSONB)

class QuoteProject(Base):
    __tablename__ = 'quote_projects'
    project_id = Column(Integer, primary_key=True, index=True)
    project_name = Column(String(255), nullable=False)
    client_name = Column(String(255), default="Cirion Technologies / Interno")
    status = Column(String(50), default="DRAFT", nullable=False)  # DRAFT, APPROVED, SENT, ARCHIVED
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    items = relationship("QuoteProjectItem", back_populates="project", cascade="all, delete-orphan", lazy="selectin")

class QuoteProjectItem(Base):
    __tablename__ = 'quote_project_items'
    item_id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey('quote_projects.project_id', ondelete='CASCADE'), nullable=False)
    product_id = Column(Integer, ForeignKey('products.product_id'), nullable=True)
    log_id = Column(BigInteger, ForeignKey('scraping_logs.log_id'), nullable=True)
    product_name = Column(String(255), nullable=False)
    offer_title = Column(Text, nullable=True)
    vendor_name = Column(String(100), nullable=True)
    product_url = Column(String(2048), nullable=True)
    image_url = Column(String(2048), nullable=True)
    quantity = Column(Integer, default=1, nullable=False)
    unit_cost_usd = Column(Numeric(18, 4), default=0.0, nullable=False)
    shipping_usd = Column(Numeric(18, 4), default=0.0, nullable=False)
    margin_percentage = Column(Numeric(5, 2), default=15.0, nullable=False) # e.g. 15% por defecto
    unit_price_usd = Column(Numeric(18, 4), default=0.0, nullable=False)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    project = relationship("QuoteProject", back_populates="items")

class B2BImport(Base):
    __tablename__ = 'b2b_imports'
    import_id = Column(Integer, primary_key=True, index=True)
    vendor_id = Column(Integer, ForeignKey('vendors.vendor_id'), nullable=False)
    file_name = Column(String(255), nullable=False)
    file_size = Column(Integer, nullable=True)
    total_rows = Column(Integer, default=0)
    matched_products = Column(Integer, default=0)
    created_products = Column(Integer, default=0)
    status = Column(String(50), default="COMPLETED")
    imported_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    raw_metadata = Column(JSONB, nullable=True)


class AlertConditionType(str, enum.Enum):
    PRICE_BELOW = "PRICE_BELOW"
    PRICE_ABOVE = "PRICE_ABOVE"
    PRICE_DROP_PCT = "PRICE_DROP_PCT"
    STOCK_RECOVERY = "STOCK_RECOVERY"


class AlertRule(Base):
    __tablename__ = "alert_rules"
    rule_id = Column(Integer, primary_key=True, index=True)
    product_id = Column(Integer, ForeignKey("products.product_id", ondelete="CASCADE"), nullable=False, index=True)
    vendor_id = Column(Integer, ForeignKey("vendors.vendor_id", ondelete="SET NULL"), nullable=True)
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
    payload = Column(JSONB, nullable=True)
    delivery_status = Column(String(30), nullable=False, default="SENT")
    error_detail = Column(Text, nullable=True)
    sent_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

