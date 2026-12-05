import pytest
from unittest.mock import patch, MagicMock, AsyncMock
from fastapi.testclient import TestClient
from datetime import datetime, timezone
from app.main import app
from app.db.database import get_db

@pytest.fixture
def client():
    with patch("app.main.start_scheduler"):
        with TestClient(app) as test_client:
            yield test_client

def test_get_latest_exchange_rates(client):
    mock_session = AsyncMock()
    with patch("app.api.endpoints.get_all_latest_rates", new_callable=AsyncMock) as mock_rates:
        mock_rates.return_value = [
            {
                "currency_id": 1,
                "currency_code": "USD",
                "currency_name": "US Dollar",
                "symbol": "$",
                "rate_to_usd": 1.0,
                "rate_from_usd": 1.0,
                "rate_date": datetime.now(timezone.utc),
                "source": "Base Oficial USD"
            },
            {
                "currency_id": 2,
                "currency_code": "PEN",
                "currency_name": "Sol Peruano",
                "symbol": "S/",
                "rate_to_usd": 0.2886,
                "rate_from_usd": 3.465,
                "rate_date": datetime.now(timezone.utc),
                "source": "SUNAT Oficial (Perú)"
            }
        ]
        
        async def override_get_db():
            yield mock_session

        app.dependency_overrides[get_db] = override_get_db
        response = client.get("/api/currencies/rates/latest")
        assert response.status_code == 200
        data = response.json()
        assert len(data) == 2
        assert data[1]["currency_code"] == "PEN"
        assert data[1]["rate_from_usd"] == 3.465
        app.dependency_overrides.clear()

def test_trigger_currency_sync_endpoint(client):
    mock_session = AsyncMock()
    with patch("app.api.endpoints.sync_currencies_rates", new_callable=AsyncMock) as mock_sync:
        mock_sync.return_value = [
            {
                "currency_id": 2,
                "currency_code": "PEN",
                "currency_name": "Sol Peruano",
                "symbol": "S/",
                "rate_to_usd": 0.2886,
                "rate_from_usd": 3.465,
                "rate_date": datetime.now(timezone.utc),
                "source": "SUNAT Oficial"
            }
        ]
        async def override_get_db():
            yield mock_session

        app.dependency_overrides[get_db] = override_get_db
        response = client.post("/api/currencies/sync")
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["synced_count"] == 1
        app.dependency_overrides.clear()
