import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

os.environ["TESTING"] = "1"

from app.core.security import get_current_user
from app.db.database import get_db
from app.main import app
from app.models.models import User, UserRole


def _make_user(role: str = UserRole.ADMIN.value, user_id: int = 1, username: str = "admin") -> User:
    u = MagicMock(spec=User)
    u.user_id = user_id
    u.username = username
    u.email = f"{username}@cirion.com"
    u.full_name = f"Usuario {role}"
    u.role = role
    u.is_active = True
    u.telegram_chat_id = None
    u.email_digest_mode = "IMMEDIATE"
    u.last_login_at = None
    u.created_at = None
    return u


@pytest.fixture
def client():
    with patch("app.main.start_scheduler"):
        with TestClient(app) as test_client:
            yield test_client
    app.dependency_overrides.clear()


class TestApiEndpoints:
    def test_root_endpoint_returns_welcome_message(self, client):
        response = client.get("/")
        assert response.status_code == 200
        data = response.json()
        assert "message" in data
        assert "correctamente" in data["message"]

    def test_trigger_scraper_requires_authentication(self, client):
        response = client.post("/api/scrape/run")
        assert response.status_code == 401

    def test_trigger_scraper_forbidden_for_viewer_role(self, client):
        app.dependency_overrides[get_current_user] = lambda: _make_user(UserRole.VIEWER.value, 3, "viewer")
        response = client.post("/api/scrape/run")
        assert response.status_code == 403
        assert "VIEWER" in response.json()["detail"]

    def test_trigger_scraper_returns_background_confirmation_for_analyst(self, client):
        app.dependency_overrides[get_current_user] = lambda: _make_user(UserRole.ANALYST.value, 2, "analista")
        with patch("app.api.endpoints.run_automated_scraping_cycle"):
            response = client.post("/api/scrape/run")
            assert response.status_code == 200
            data = response.json()
            assert "Cazador de Ofertas" in data["message"]
            assert "job_id" in data

    def test_get_products_with_mocked_db(self, client):
        app.dependency_overrides[get_current_user] = lambda: _make_user(UserRole.VIEWER.value, 3, "viewer")
        mock_session = AsyncMock()
        mock_result = MagicMock()

        mock_prod_1 = MagicMock()
        mock_prod_1.product_id = 1
        mock_prod_1.product_name = "Switch Cisco Catalyst"
        mock_prod_1.brand_id = 1
        mock_prod_1.category_id = 1
        mock_prod_1.model_number = "C9200L-48P-4X-E"
        mock_prod_1.part_number = "C9200L-48P-4X-E"
        mock_prod_1.description = "Switch 48P"
        mock_prod_1.brand = None
        mock_prod_1.category = None

        mock_result.scalars.return_value.all.return_value = [mock_prod_1]
        mock_session.execute.return_value = mock_result

        async def override_get_db():
            yield mock_session

        app.dependency_overrides[get_db] = override_get_db

        response = client.get("/api/products")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 1
        assert data[0]["product_id"] == 1
        assert data[0]["model_number"] == "C9200L-48P-4X-E"
