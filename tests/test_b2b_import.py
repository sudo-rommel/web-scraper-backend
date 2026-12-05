import pytest
import io
import csv
from unittest.mock import patch, MagicMock, AsyncMock
from fastapi.testclient import TestClient
from datetime import datetime, timezone

from app.main import app
from app.db.database import get_db
from app.services.b2b_service import suggest_column_mapping, read_tabular_rows, parse_price_value

@pytest.fixture
def client():
    with patch("app.main.start_scheduler"):
        with TestClient(app) as test_client:
            yield test_client

def test_suggest_column_mapping_heuristic():
    headers = ["P/N", "Descripcion del Producto", "Precio Distribuidor", "Stock", "Marca", "Categoria"]
    mapping = suggest_column_mapping(headers)
    assert mapping["part_number_col"] == "P/N"
    assert mapping["name_col"] == "Descripcion del Producto"
    assert mapping["price_col"] == "Precio Distribuidor"
    assert mapping["stock_col"] == "Stock"
    assert mapping["brand_col"] == "Marca"
    assert mapping["category_col"] == "Categoria"

def test_parse_price_value():
    assert parse_price_value("$ 1,250.00") == 1250.00
    assert parse_price_value("S/. 3,450.50") == 3450.50
    assert parse_price_value("850.75 USD") == 850.75
    assert parse_price_value("0.00") is None
    assert parse_price_value("N/A") is None

def test_read_tabular_rows_csv():
    csv_data = "Part Number,Nombre,Precio\nC9200L-48P-4X-E,Switch Cisco 48P,1450.00\nUAP-AC-PRO,Access Point Ubiquiti,145.00"
    headers, rows = read_tabular_rows(csv_data.encode("utf-8"), "test.csv")
    assert "Part Number" in headers
    assert len(rows) == 2
    assert rows[0]["Part Number"] == "C9200L-48P-4X-E"
    assert rows[0]["Precio"] == "1450.00"

def test_preview_b2b_endpoint(client):
    csv_data = "Part Number,Nombre,Precio,Stock\nC9200L-48P-4X-E,Switch Cisco 48P,1450.00,10"
    files = {"file": ("catalogo_mayorista.csv", io.BytesIO(csv_data.encode("utf-8")), "text/csv")}
    response = client.post("/api/b2b/preview", files=files)
    assert response.status_code == 200
    data = response.json()
    assert data["file_name"] == "catalogo_mayorista.csv"
    assert len(data["columns"]) == 4
    assert data["suggested_mapping"]["part_number_col"] == "Part Number"
    assert data["suggested_mapping"]["price_col"] == "Precio"
