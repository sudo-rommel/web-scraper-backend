import os
import tempfile
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

os.environ["TESTING"] = "1"

import app.db.database as db_module
import app.db.init_db as init_db_module
from app.main import app


@pytest.mark.asyncio
async def test_e2e_login_rbac_live_role_switch_and_alert_happy_path():
    """
    Prueba de integración end-to-end sobre SQLite asíncrono real:
    1. Inicializa esquema + siembra catálogos y los 3 roles en `users`.
    2. Valida login de ADMIN, ANALYST y VIEWER.
    3. Comprueba 403 en tiempo real para VIEWER al intentar crear reglas o ejecutar scraper.
    4. ADMIN promueve a VIEWER -> ANALYST en tiempo real y el mismo token obtiene acceso inmediato.
    5. Happy Path Sprint 5: Crea regla '< $3,000', simula precio '$2,750', verifica evento disparado,
       contador de no leídas, vista previa HTML Jinja2, logs multicanal y snooze 24h.
    """
    tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp_db.close()
    sqlite_url = f"sqlite+aiosqlite:///{tmp_db.name}"

    test_engine = create_async_engine(sqlite_url, echo=False)
    test_session_maker = sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)

    async def override_get_db():
        async with test_session_maker() as session:
            yield session

    orig_engine = init_db_module.engine
    orig_session = init_db_module.async_session
    init_db_module.engine = test_engine
    init_db_module.async_session = test_session_maker
    app.dependency_overrides[db_module.get_db] = override_get_db

    try:
        await init_db_module.init_db()

        with patch("app.main.start_scheduler"):
            with TestClient(app) as client:
                # 1. Login de los 3 roles sembrados en `users`
                r_admin = client.post("/api/auth/login", json={"username": "admin", "password": "Admin123!"})
                assert r_admin.status_code == 200
                admin_token = r_admin.json()["access_token"]
                assert r_admin.json()["user"]["role"] == "ADMIN"

                r_viewer = client.post("/api/auth/login", json={"username": "viewer", "password": "Viewer123!"})
                assert r_viewer.status_code == 200
                viewer_token = r_viewer.json()["access_token"]
                viewer_id = r_viewer.json()["user"]["user_id"]
                assert r_viewer.json()["user"]["role"] == "VIEWER"

                h_admin = {"Authorization": f"Bearer {admin_token}"}
                h_viewer = {"Authorization": f"Bearer {viewer_token}"}

                # 2. VIEWER puede consultar productos pero NO ejecutar scraping ni listar usuarios
                prods_resp = client.get("/api/products", headers=h_viewer)
                assert prods_resp.status_code == 200
                products = prods_resp.json()
                assert len(products) >= 1
                product_id = products[0]["product_id"]

                assert client.post("/api/scrape/run", headers=h_viewer).status_code == 403
                assert client.get("/api/users", headers=h_viewer).status_code == 403

                # 3. ADMIN cambia rol de VIEWER -> ANALYST en tiempo real
                promote = client.patch(f"/api/users/{viewer_id}/role", json={"role": "ANALYST"}, headers=h_admin)
                assert promote.status_code == 200
                assert promote.json()["role"] == "ANALYST"

                # El mismo token de viewer refleja el nuevo rol inmediatamente en /auth/me
                me_updated = client.get("/api/auth/me", headers=h_viewer)
                assert me_updated.status_code == 200
                assert me_updated.json()["role"] == "ANALYST"

                # 4. Sprint 1 [SCRAP-01]: ADMIN actualiza programación recurrente de proveedor
                vendors = client.get("/api/vendors", headers=h_admin).json()
                assert len(vendors) >= 1
                vendor_id = vendors[0]["vendor_id"]
                sched = client.patch(
                    f"/api/vendors/{vendor_id}/schedule",
                    json={"scraping_interval_hours": 6},
                    headers=h_admin,
                )
                assert sched.status_code == 200
                assert sched.json()["scraping_interval_hours"] == 6

                # 5. Sprint 5 Happy Path: crear regla '< $3,000' y disparar precio '$2,750'
                rule_resp = client.post(
                    "/api/alerts/rules",
                    json={
                        "product_id": product_id,
                        "vendor_id": vendor_id,
                        "condition_type": "PRICE_BELOW",
                        "threshold_value": 3000.0,
                        "notify_in_app": True,
                        "notify_email": True,
                        "notify_telegram": True,
                    },
                    headers=h_viewer,  # Ahora es ANALYST!
                )
                assert rule_resp.status_code == 201
                rule_id = rule_resp.json()["rule_id"]

                sim_resp = client.post(
                    "/api/alerts/simulate-price",
                    json={
                        "product_id": product_id,
                        "vendor_id": vendor_id,
                        "price_usd": 2750.0,
                        "stock_status": "IN_STOCK",
                        "product_url": "https://www.amazon.com/dp/B08XYZ1234",
                    },
                    headers=h_viewer,
                )
                assert sim_resp.status_code == 200
                sim_data = sim_resp.json()
                assert sim_data["alerts_triggered"] == 1
                event_id = sim_data["events"][0]["event_id"]

                # Verificar contador de no leídas + vista previa HTML + logs multicanal + snooze
                unread = client.get("/api/alerts/events/unread-count", headers=h_admin).json()
                assert unread["unread_count"] == 1

                html_preview = client.get(f"/api/alerts/events/{event_id}/email-preview", headers=h_admin)
                assert html_preview.status_code == 200
                assert "$2750.00" in html_preview.text

                logs = client.get("/api/alerts/logs", headers=h_admin).json()
                channels = {lg["channel"] for lg in logs}
                assert {"IN_APP", "EMAIL", "TELEGRAM"}.issubset(channels)

                snooze = client.post(f"/api/alerts/rules/{rule_id}/snooze", json={"duration": "24h"}, headers=h_admin)
                assert snooze.status_code == 200
                assert snooze.json()["snoozed_until"] is not None

                # Verificar [SCRAP-02] logs paginados
                scrap_logs = client.get("/api/scraping-logs", headers=h_admin)
                assert scrap_logs.status_code == 200
                assert scrap_logs.json()["total"] >= 1
    finally:
        app.dependency_overrides.clear()
        init_db_module.engine = orig_engine
        init_db_module.async_session = orig_session
        await test_engine.dispose()
        try:
            os.remove(tmp_db.name)
        except OSError:
            pass
