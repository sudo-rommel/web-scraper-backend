import os
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

os.environ["TESTING"] = "1"

from app.core.security import create_access_token, decode_access_token, hash_password, verify_password
from app.models.models import AlertConditionType, AlertRule
from app.scraper.base_strategy import BaseScraperStrategy, FetchResult
from app.scraper.vendors.amazon import AmazonScraper
from app.scraper.vendors.mercadolibre import MercadoLibreScraper
from app.services.alert_engine import evaluate_rule_condition, is_rate_limited, is_rule_snoozed
from app.services.email_service import render_alert_email_html
from app.services.telegram_service import build_telegram_alert_payload


# ==========================================
# SPRINT 1 [SCRAP-03 / SCRAP-04] TESTS
# ==========================================
@pytest.mark.asyncio
class TestSprint1ResilienceAndEnrichment:
    async def test_exponential_backoff_recovers_after_503_and_429(self):
        scraper = AmazonScraper()
        responses = [
            FetchResult(html="", http_status_code=503, scraping_ms=120, error_message="HTTP 503"),
            FetchResult(html="", http_status_code=429, scraping_ms=140, error_message="HTTP 429"),
            FetchResult(html="<html><body>OK PRODUCT PAGE " + ("x" * 600) + "</body></html>", http_status_code=200, scraping_ms=95),
        ]

        async def fake_aiohttp(url, headers):
            return responses.pop(0)

        with patch.object(scraper, "_fetch_once_aiohttp", side_effect=fake_aiohttp), patch(
            "asyncio.sleep", new_callable=AsyncMock
        ) as mock_sleep:
            result = await scraper.fetch_html_with_meta("https://www.amazon.com/s?k=cisco", use_curl=False)
            assert result.http_status_code == 200
            assert result.retries == 2
            # Verificar backoff exponencial 1s, 2s
            sleep_delays = [call.args[0] for call in mock_sleep.call_args_list]
            assert sleep_delays == [1.0, 2.0]

    async def test_enrichment_extracts_image_stock_and_condition(self):
        html = """
        <div class="ui-search-layout__item">
            <img class="ui-search-result-image__element" data-src="https://http2.mlstatic.com/D_NQ_NP_cisco.webp" />
            <a class="ui-search-link" href="https://articulo.mercadolibre.com.pe/MPE-111-cisco?utm=1">
                <h2 class="ui-search-item__title">Switch Cisco Catalyst C9200L-48P-4X-E 48P Nuevo</h2>
            </a>
            <span>Solo 3 disponibles - Garantía de fábrica 12 meses</span>
            <span class="andes-money-amount__currency-symbol">S/</span>
            <span class="andes-money-amount__fraction">11,250</span>
        </div>
        """
        scraper = MercadoLibreScraper()
        with patch.object(scraper, "fetch_html", new_callable=AsyncMock, return_value=html):
            offers = await scraper.search_offers(
                query="Switch Cisco",
                model_number="C9200L-48P-4X-E",
                part_number="C9200L-48P-4X-E",
                product_name="Switch Cisco Catalyst",
            )
            assert len(offers) == 1
            offer = offers[0]
            assert offer["image_url"] == "https://http2.mlstatic.com/D_NQ_NP_cisco.webp"
            assert offer["stock_quantity"] == 3
            assert offer["stock_status"] == "LIMITED"
            assert offer["condition"] == "NEW"
            assert "Garantía" in offer["warranty"]


# ==========================================
# SPRINT 5 [ALERT-01..05] TESTS
# ==========================================
class TestSprint5AlertEngine:
    def test_price_below_rule_triggers_and_calculates_savings(self):
        triggered, pct, msg = evaluate_rule_condition(
            condition_type=AlertConditionType.PRICE_BELOW.value,
            threshold_value=3200.0,
            detected_price_usd=2880.0,
        )
        assert triggered is True
        assert pct == 10.0
        assert "2,880.00" in msg

    def test_price_drop_percentage_rule(self):
        triggered, pct, _ = evaluate_rule_condition(
            condition_type=AlertConditionType.PRICE_DROP_PCT.value,
            threshold_value=15.0,
            detected_price_usd=2550.0,
            historical_avg_price_usd=3000.0,
        )
        assert triggered is True
        assert pct == 15.0

    def test_stock_recovery_rule(self):
        triggered, _, msg = evaluate_rule_condition(
            condition_type=AlertConditionType.STOCK_RECOVERY.value,
            threshold_value=0,
            detected_price_usd=2900.0,
            previous_stock_status="OUT_OF_STOCK",
            current_stock_status="IN_STOCK",
        )
        assert triggered is True
        assert "Recuperación de stock" in msg

    def test_rate_limit_24h_with_5_percent_exception(self):
        now = datetime.now(timezone.utc)
        rule = MagicMock(spec=AlertRule)
        rule.last_triggered_at = now - timedelta(hours=3)
        rule.last_triggered_price_usd = 3000.0

        # Caída adicional de solo 2% -> bloqueada por rate limit 24h
        assert is_rate_limited(rule, detected_price_usd=2940.0, now=now) is True
        # Caída adicional de 10% (> 5%) -> permitida
        assert is_rate_limited(rule, detected_price_usd=2700.0, now=now) is False

    def test_snooze_temporal_and_indefinite(self):
        now = datetime.now(timezone.utc)
        rule = MagicMock(spec=AlertRule)
        rule.snooze_indefinite = False
        rule.snoozed_until = now + timedelta(hours=12)
        assert is_rule_snoozed(rule, now=now) is True

        rule.snoozed_until = now - timedelta(hours=1)
        assert is_rule_snoozed(rule, now=now) is False

        rule.snooze_indefinite = True
        assert is_rule_snoozed(rule, now=now) is True

    def test_email_jinja2_template_and_telegram_inline_button(self):
        html = render_alert_email_html(
            {
                "condition_label": "Precio por debajo del umbral",
                "product_name": "Switch Cisco Catalyst C9200L",
                "part_number": "C9200L-48P-4X-E",
                "vendor_name": "Amazon",
                "previous_price_usd": 3500.0,
                "detected_price_usd": 2800.0,
                "savings_pct": 20.0,
                "message": "Oferta detectada",
                "product_url": "https://www.amazon.com/dp/B08XYZ1234",
                "triggered_at": "2026-11-30 10:00:00",
                "snooze_url": "http://127.0.0.1:8000/api/alerts/rules/1/snooze-link?duration=24h",
            }
        )
        assert "C9200L-48P-4X-E" in html
        assert "$2800.00" in html
        assert "VER OFERTA EN TIENDA" in html

        tg = build_telegram_alert_payload(
            chat_id="12345",
            product_name="Switch Cisco",
            part_number="C9200L-48P-4X-E",
            vendor_name="Amazon",
            previous_price_usd=3500.0,
            detected_price_usd=2800.0,
            savings_pct=20.0,
            product_url="https://www.amazon.com/dp/B08XYZ1234",
            message="Bajada de precio",
        )
        assert tg["reply_markup"]["inline_keyboard"][0][0]["url"] == "https://www.amazon.com/dp/B08XYZ1234"


# ==========================================
# SEGURIDAD Y RBAC TESTS
# ==========================================
class TestSecurityJwtAndPasswords:
    def test_password_hashing_and_verification(self):
        hashed = hash_password("Admin123!")
        assert hashed.startswith("pbkdf2_sha256$")
        assert verify_password("Admin123!", hashed) is True
        assert verify_password("WrongPass!", hashed) is False

    def test_jwt_encode_and_decode(self):
        token = create_access_token(user_id=7, username="analista", role="ANALYST")
        decoded = decode_access_token(token)
        assert decoded["sub"] == "7"
        assert decoded["username"] == "analista"
        assert decoded["role"] == "ANALYST"
