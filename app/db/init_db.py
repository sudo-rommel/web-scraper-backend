import logging
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.future import select

from app.core.security import hash_password
from app.db.database import Base, async_session, engine
from app.models.models import (
    Brand,
    Currency,
    ExchangeRate,
    Product,
    ProductCategory,
    User,
    UserRole,
    Vendor,
)

logger = logging.getLogger(__name__)


async def init_db():
    """
    Inicializa el esquema de forma idempotente (compatible con PostgreSQL existente o nuevo)
    y siembra catalogos base + usuarios de demostracion por rol si no existen.
    """
    try:
        is_postgres = engine.dialect.name == "postgresql"
        async with engine.begin() as conn:
            if is_postgres:
                await conn.execute(
                    text(
                        """
                        DO $$
                        BEGIN
                            IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'stock_status_t') THEN
                                CREATE TYPE stock_status_t AS ENUM ('IN_STOCK', 'OUT_OF_STOCK', 'LIMITED', 'UNKNOWN');
                            END IF;
                        END$$;
                        """
                    )
                )

            await conn.run_sync(Base.metadata.create_all)

            if is_postgres:
                # Migraciones seguras no destructivas sobre tablas existentes
                alter_statements = [
                    "ALTER TABLE vendors ADD COLUMN IF NOT EXISTS scraping_interval_hours INTEGER NOT NULL DEFAULT 12",
                    "ALTER TABLE vendors ADD COLUMN IF NOT EXISTS next_run_at TIMESTAMPTZ",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS full_name VARCHAR(255)",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS telegram_chat_id VARCHAR(100)",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_digest_mode VARCHAR(20) NOT NULL DEFAULT 'IMMEDIATE'",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMPTZ",
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE",
                ]
                for stmt in alter_statements:
                    try:
                        await conn.execute(text(stmt))
                    except Exception as alter_err:
                        logger.warning(f"[init_db] Omitiendo alter '{stmt}': {alter_err}")

        await seed_initial_data()
        logger.info("[init_db] Esquema y datos base verificados correctamente.")
    except Exception as exc:
        logger.error(f"[init_db] No se pudo inicializar la BD en startup: {exc}")


async def seed_initial_data():
    async with async_session() as session:
        # 1. Monedas base
        currencies_res = await session.execute(select(Currency))
        existing_currencies = {c.currency_code: c for c in currencies_res.scalars().all()}
        if "USD" not in existing_currencies:
            usd = Currency(currency_id=1, currency_code="USD", currency_name="Dólar Estadounidense", symbol="$")
            session.add(usd)
            await session.flush()
            existing_currencies["USD"] = usd
        if "PEN" not in existing_currencies:
            pen = Currency(currency_id=2, currency_code="PEN", currency_name="Sol Peruano", symbol="S/")
            session.add(pen)
            await session.flush()
            existing_currencies["PEN"] = pen

        # 2. Tipo de cambio base
        er_res = await session.execute(select(ExchangeRate))
        if not er_res.scalars().first():
            now = datetime.now(timezone.utc)
            session.add(
                ExchangeRate(
                    exchange_rate_id=1,
                    currency_id=existing_currencies["USD"].currency_id,
                    rate_to_usd=1.0,
                    rate_date=now,
                    source="BASE_USD",
                )
            )
            session.add(
                ExchangeRate(
                    exchange_rate_id=2,
                    currency_id=existing_currencies["PEN"].currency_id,
                    rate_to_usd=3.75,
                    rate_date=now,
                    source="BCRP_REF",
                )
            )
            await session.flush()

        # 3. Marcas base
        brands_res = await session.execute(select(Brand))
        existing_brands = {b.brand_name: b for b in brands_res.scalars().all()}
        for brand_name in ["Sin Marca", "Cisco", "MikroTik", "Ubiquiti", "Legrand"]:
            if brand_name not in existing_brands:
                b = Brand(brand_name=brand_name)
                session.add(b)
                await session.flush()
                existing_brands[brand_name] = b

        # 4. Categorias base
        cats_res = await session.execute(select(ProductCategory))
        existing_cats = {c.category_name: c for c in cats_res.scalars().all()}
        for cat_name in ["Sin Categoría", "Switches", "Routers", "Racks y Gabinetes", "Cableado Estructurado"]:
            if cat_name not in existing_cats:
                c = ProductCategory(category_name=cat_name)
                session.add(c)
                await session.flush()
                existing_cats[cat_name] = c

        # 5. Proveedores base
        vendors_res = await session.execute(select(Vendor))
        existing_vendors = {v.vendor_name: v for v in vendors_res.scalars().all()}
        default_vendors = [
            ("Amazon", "US", "https://www.amazon.com", existing_currencies["USD"].currency_id, 6),
            ("MercadoLibre", "PE", "https://www.mercadolibre.com.pe", existing_currencies["PEN"].currency_id, 6),
            ("Legrand Perú", "PE", "https://www.legrand.com.pe", existing_currencies["PEN"].currency_id, 12),
            ("Wesco Anixter", "PE", "https://www.anixter.com", existing_currencies["USD"].currency_id, 12),
        ]
        for v_name, cc, web, curr_id, interval_h in default_vendors:
            if v_name not in existing_vendors:
                session.add(
                    Vendor(
                        vendor_name=v_name,
                        country_code=cc,
                        website=web,
                        default_currency_id=curr_id,
                        is_active=True,
                        scraping_interval_hours=interval_h,
                    )
                )

        # 6. Productos de ejemplo (solo si la tabla esta vacia)
        prods_res = await session.execute(select(Product))
        if not prods_res.scalars().first():
            session.add_all(
                [
                    Product(
                        product_name="Switch Cisco Catalyst 48 Puertos PoE+ 1U",
                        brand_id=existing_brands["Cisco"].brand_id,
                        category_id=existing_cats["Switches"].category_id,
                        model_number="C9200L-48P-4X-E",
                        part_number="C9200L-48P-4X-E",
                        description="Switch administrable capa 3, 48 puertos PoE+ y 4 uplinks SFP+ 10G",
                    ),
                    Product(
                        product_name="Router MikroTik hEX Gigabit 5 Puertos",
                        brand_id=existing_brands["MikroTik"].brand_id,
                        category_id=existing_cats["Routers"].category_id,
                        model_number="RB750Gr3",
                        part_number="RB750Gr3",
                        description="RouterBoard hEX 5x Gigabit Ethernet Dual-Core 880MHz RouterOS L4",
                    ),
                ]
            )

        # 7. Usuarios por rol (RBAC en tabla `users`)
        users_res = await session.execute(select(User))
        existing_usernames = {u.username.lower() for u in users_res.scalars().all()}
        default_users = [
            ("admin", "admin@cirion.com", "Administrador Cirion", "Admin123!", UserRole.ADMIN.value),
            ("analista", "analista@cirion.com", "Analista de Compras", "Analista123!", UserRole.ANALYST.value),
            ("viewer", "viewer@cirion.com", "Auditor / Visualizador", "Viewer123!", UserRole.VIEWER.value),
        ]
        for username, email, full_name, raw_pwd, role in default_users:
            if username not in existing_usernames:
                session.add(
                    User(
                        username=username,
                        email=email,
                        full_name=full_name,
                        password_hash=hash_password(raw_pwd),
                        role=role,
                        is_active=True,
                        email_digest_mode="IMMEDIATE",
                    )
                )

        await session.commit()
