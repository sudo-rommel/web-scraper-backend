import pytest
import io
from openpyxl import load_workbook
from unittest.mock import MagicMock
from app.services.excel_exporter import build_excel_quote
from app.api.quotes import compute_project_totals

class TestQuotesAndExcel:
    def test_excel_generator_creates_valid_file_with_formulas(self):
        # Mock de proyecto
        project = MagicMock()
        project.project_id = 42
        project.project_name = "Implementacion Switch Core Sede Sur"
        project.client_name = "Cirion Technologies"
        project.status = "DRAFT"

        # Mock de ítems
        item1 = MagicMock()
        item1.product_name = "Switch Cisco Catalyst 48P"
        item1.offer_title = "Cisco C9200L-48P-4X-E Nuevo"
        item1.vendor_name = "Amazon"
        item1.quantity = 2
        item1.unit_cost_usd = 2500.0
        item1.shipping_usd = 50.0
        item1.margin_percentage = 20.0

        item2 = MagicMock()
        item2.product_name = "Router Mikrotik RB750Gr3"
        item2.offer_title = "Mikrotik hEX Gigabit"
        item2.vendor_name = "MercadoLibre"
        item2.quantity = 4
        item2.unit_cost_usd = 60.0
        item2.shipping_usd = 10.0
        item2.margin_percentage = 15.0

        items = [item1, item2]

        buffer = build_excel_quote(project, items)
        assert isinstance(buffer, io.BytesIO)
        assert buffer.getbuffer().nbytes > 1000

        # Validamos que openpyxl pueda recargar el archivo sin errores
        wb = load_workbook(buffer, data_only=False)
        ws = wb.active
        assert ws.title == "COT-0042"

        # Verificamos título y metadatos
        assert "SPIDERWEB" in ws["A1"].value
        assert ws["B4"].value == "Implementacion Switch Core Sede Sur"

        # Verificamos que las celdas de fórmulas existan
        # Fila 9 es el primer ítem: col 8 es Precio Unitario, col 9 es Subtotal
        assert ws["H9"].value == "=(E9+F9)*(1+G9)"
        assert ws["I9"].value == "=D9*H9"

        # Fila 10 es el segundo ítem
        assert ws["H10"].value == "=(E10+F10)*(1+G10)"
        assert ws["I10"].value == "=D10*H10"

    def test_compute_project_totals_calculates_correct_subtotal_and_tax(self):
        project = MagicMock()
        project.project_id = 1
        project.project_name = "Prueba Totales"
        project.client_name = "Cliente Demo"
        project.status = "DRAFT"
        project.notes = "Notas"
        project.created_at = None
        project.updated_at = None

        item = MagicMock()
        item.item_id = 10
        item.project_id = 1
        item.product_id = 2
        item.log_id = 55
        item.product_name = "Router Demo"
        item.offer_title = "Router Demo Gig"
        item.vendor_name = "Amazon"
        item.product_url = "http://example.com"
        item.image_url = "http://example.com/img.jpg"
        item.quantity = 2
        item.unit_cost_usd = 100.0
        item.shipping_usd = 10.0
        item.margin_percentage = 20.0
        item.created_at = None

        # Unit price = (100 + 10) * 1.20 = 132.00
        # Subtotal = 132 * 2 = 264.00
        # Tax = 264 * 0.18 = 47.52
        # Total = 311.52
        project.items = [item]

        res = compute_project_totals(project)
        assert res["total_cost_usd"] == 200.0
        assert res["total_shipping_usd"] == 20.0
        assert res["subtotal_usd"] == 264.0
        assert res["tax_usd"] == 47.52
        assert res["total_usd"] == 311.52
