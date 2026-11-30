import asyncio
import logging
import random
import re
import shutil
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import aiohttp

logger = logging.getLogger(__name__)


@dataclass
class FetchResult:
    html: str
    http_status_code: int
    scraping_ms: int
    retries: int = 0
    error_message: Optional[str] = None
    user_agent: str = ""


class BaseScraperStrategy(ABC):
    """
    Clase base abstracta (Patrón Estrategia) para todos los scrapers de proveedores.
    [SCRAP-03] Incluye:
    - Rotación de User-Agents reales (Chrome, Edge, Firefox) y cabeceras HTTP.
    - Backoff exponencial (1s, 2s, 4s; máximo 3 intentos) ante 429/503/errores de red.
    - Semáforo de concurrencia estricto: máximo 2 peticiones concurrentes por dominio.
    - Cierre limpio de ClientSession sin fugas de sockets.
    """

    USER_AGENTS: List[str] = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) Gecko/20100101 Firefox/126.0",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    ]

    RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}
    MAX_RETRIES = 3
    BACKOFF_BASE_SECONDS = 1.0  # 1s, 2s, 4s
    MAX_CONCURRENT_PER_DOMAIN = 2

    # Registro global de semáforos por dominio (máx 2 peticiones concurrentes por dominio)
    _domain_semaphores: Dict[str, asyncio.Semaphore] = {}

    def __init__(self):
        self.headers = self.build_rotated_headers()
        self.last_fetch_meta: Optional[FetchResult] = None

    @classmethod
    def get_domain_semaphore(cls, url: str) -> asyncio.Semaphore:
        domain = urlparse(url).netloc.lower() or "default"
        if domain not in cls._domain_semaphores:
            cls._domain_semaphores[domain] = asyncio.Semaphore(cls.MAX_CONCURRENT_PER_DOMAIN)
        return cls._domain_semaphores[domain]

    @classmethod
    def build_rotated_headers(cls, url: str = "") -> Dict[str, str]:
        if "mercadolibre" in url.lower():
            ua = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
        else:
            ua = random.choice(cls.USER_AGENTS)
        return {
            "User-Agent": ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": random.choice(
                [
                    "es-PE,es;q=0.9,en-US;q=0.8,en;q=0.7",
                    "en-US,en;q=0.9,es;q=0.8",
                    "es-419,es;q=0.9,en;q=0.8",
                ]
            ),
            "Accept-Encoding": "gzip, deflate",
            "Cache-Control": "no-cache",
            "Upgrade-Insecure-Requests": "1",
        }

    async def _fetch_once_curl(self, url: str, headers: Dict[str, str]) -> Optional[FetchResult]:
        curl_path = shutil.which("curl.exe") or shutil.which("curl") or "C:\\Windows\\System32\\curl.exe"
        if not curl_path or not shutil.which(curl_path):
            return None

        start = time.perf_counter()
        args = [
            curl_path,
            "-s",
            "-L",
            "--compressed",
            "--max-time",
            "15",
            "-w",
            "\n__HTTP_STATUS__:%{http_code}",
            "-A",
            headers["User-Agent"],
            "-H",
            f"Accept: {headers['Accept']}",
            "-H",
            f"Accept-Language: {headers['Accept-Language']}",
            url,
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()
            elapsed_ms = int((time.perf_counter() - start) * 1000)
            decoded = stdout.decode("utf-8", errors="ignore")

            status_code = 200
            html = decoded
            marker = "\n__HTTP_STATUS__:"
            if marker in decoded:
                html, status_part = decoded.rsplit(marker, 1)
                try:
                    status_code = int(status_part.strip())
                except ValueError:
                    status_code = 0

            if "suspicious-traffic-frontend" in html or "Type the characters you see in this image" in html:
                return FetchResult(
                    html=html,
                    http_status_code=503,
                    scraping_ms=elapsed_ms,
                    error_message="WAF / Challenge detectado por el proveedor",
                    user_agent=headers["User-Agent"],
                )

            if status_code == 200 and len(html) > 500:
                return FetchResult(
                    html=html,
                    http_status_code=200,
                    scraping_ms=elapsed_ms,
                    user_agent=headers["User-Agent"],
                )

            return FetchResult(
                html=html,
                http_status_code=status_code or 503,
                scraping_ms=elapsed_ms,
                error_message=stderr.decode("utf-8", errors="ignore").strip() or f"HTTP {status_code}",
                user_agent=headers["User-Agent"],
            )
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - start) * 1000)
            return FetchResult(
                html="",
                http_status_code=0,
                scraping_ms=elapsed_ms,
                error_message=f"curl error: {exc}",
                user_agent=headers["User-Agent"],
            )

    async def _fetch_once_aiohttp(self, url: str, headers: Dict[str, str]) -> FetchResult:
        start = time.perf_counter()
        timeout = aiohttp.ClientTimeout(total=15)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(url, headers=headers) as response:
                    html = await response.text()
                    elapsed_ms = int((time.perf_counter() - start) * 1000)
                    err = None
                    if response.status >= 400:
                        err = f"HTTP {response.status} al consultar {urlparse(url).netloc}"
                    return FetchResult(
                        html=html,
                        http_status_code=response.status,
                        scraping_ms=elapsed_ms,
                        error_message=err,
                        user_agent=headers["User-Agent"],
                    )
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - start) * 1000)
            return FetchResult(
                html="",
                http_status_code=0,
                scraping_ms=elapsed_ms,
                error_message=f"Error de red aiohttp: {exc}",
                user_agent=headers["User-Agent"],
            )

    async def fetch_html_with_meta(self, url: str, use_curl: bool = True) -> FetchResult:
        """
        Obtiene HTML aplicando semáforo por dominio, rotación de cabeceras y
        reintentos con backoff exponencial (1s, 2s, 4s; máx 3 intentos).
        """
        semaphore = self.get_domain_semaphore(url)
        last_result = FetchResult(html="", http_status_code=0, scraping_ms=0, error_message="Sin respuesta")

        async with semaphore:
            for attempt in range(self.MAX_RETRIES):
                headers = self.build_rotated_headers(url)
                self.headers = headers

                result: Optional[FetchResult] = None
                if use_curl:
                    result = await self._fetch_once_curl(url, headers)
                if result is None or (result.http_status_code in self.RETRYABLE_STATUS_CODES or result.http_status_code == 0):
                    aio_result = await self._fetch_once_aiohttp(url, headers)
                    if aio_result.http_status_code == 200 and len(aio_result.html) > len(result.html if result else ""):
                        result = aio_result
                    elif result is None:
                        result = aio_result

                result.retries = attempt
                last_result = result

                if result.http_status_code == 200 and result.html and not result.error_message:
                    self.last_fetch_meta = result
                    return result

                is_retryable = result.http_status_code in self.RETRYABLE_STATUS_CODES or result.http_status_code == 0
                if is_retryable and attempt < self.MAX_RETRIES - 1:
                    delay = self.BACKOFF_BASE_SECONDS * (2 ** attempt)  # 1s, 2s, 4s
                    logger.warning(
                        f"[SCRAP-03 Retry {attempt + 1}/{self.MAX_RETRIES}] "
                        f"Dominio={urlparse(url).netloc} HTTP={result.http_status_code} "
                        f"Motivo='{result.error_message}'. Reintentando en {delay:.1f}s..."
                    )
                    await asyncio.sleep(delay)
                else:
                    logger.error(
                        f"[SCRAP-03 Fallo Final] Dominio={urlparse(url).netloc} "
                        f"HTTP={result.http_status_code} Intentos={attempt + 1} Motivo='{result.error_message}'"
                    )
                    break

        self.last_fetch_meta = last_result
        return last_result

    async def fetch_html(self, url: str) -> str:
        """
        Wrapper retrocompatible que retorna el HTML crudo y almacena la telemetría en `self.last_fetch_meta`.
        """
        result = await self.fetch_html_with_meta(url)
        return result.html

    @staticmethod
    def extract_stock_quantity(text: str) -> Optional[int]:
        """[SCRAP-04] Extrae la cantidad de stock disponible cuando la ficha lo indica."""
        if not text:
            return None
        lower = text.lower()
        if any(phrase in lower for phrase in ["último disponible", "ultimo disponible", "only 1 left"]):
            return 1
        patterns = [
            r"(?:solo|quedan|disponibles?:?|stock:?)\s*(\d+)\s*(?:disponibles?|unidades?|en stock)?",
            r"only\s+(\d+)\s+left\s+in\s+stock",
            r"\((\d+)\s+disponibles?\)",
            r"(\d+)\s+disponibles?",
            r"(\d+)\s+in\s+stock",
        ]
        for pattern in patterns:
            m = re.search(pattern, lower)
            if m:
                try:
                    qty = int(m.group(1))
                    if 0 < qty < 100_000:
                        return qty
                except ValueError:
                    continue
        return None

    @staticmethod
    def extract_warranty(text: str) -> Optional[str]:
        """[SCRAP-04] Extrae menciones de garantía de la tarjeta o ficha."""
        if not text:
            return None
        patterns = [
            r"(garant[íi]a[^.,;\n]{0,60})",
            r"(\d+\s*(?:year|yr|month|a[ñn]os?|meses?)\s*(?:limited\s+)?warranty)",
            r"(manufacturer\s+warranty[^.,;\n]{0,40})",
        ]
        for pattern in patterns:
            m = re.search(pattern, text, re.IGNORECASE)
            if m:
                return m.group(1).strip()
        return None

    @staticmethod
    def is_valid_match(
        title: str,
        product_name: str,
        model_number: str = None,
        part_number: str = None,
    ) -> bool:
        """
        Filtro estricto de coincidencia:
        1. Solo productos NUEVOS (descarta usados, refurbished, reacondicionados).
        2. Coincidencia estricta con el Part Number si existe (ej. C9200L-48P-4X-E).
        3. Coincidencia estricta con el Modelo si existe (ej. C9200-48P o RB750Gr3).
        4. Coincidencia con la especificacion/marca del producto.
        5. Descarta accesorios si se busca un equipo principal.
        """
        if not title:
            return False

        title_lower = title.lower()
        title_clean = re.sub(r"[^a-z0-9]", "", title_lower)

        # 1. Filtro Condicion: DEBE SER NUEVO, NUNCA USADO NI REACONDICIONADO
        negative_conditions = [
            "renewed",
            "refurbished",
            "pre-owned",
            "used",
            "reacondicionado",
            "segunda mano",
            "usado",
            "open box",
            "remanufacturado",
        ]
        if any(neg in title_lower for neg in negative_conditions):
            return False

        # 2. Filtro de Part Number Estricto (si se especifica)
        if part_number and part_number.strip():
            pn_str = part_number.strip().lower()
            pn_clean = re.sub(r"[^a-z0-9]", "", pn_str)
            pn_tokens = [tok for tok in re.split(r"[-_\s/]+", pn_str) if len(tok) >= 2]

            exact_pn_match = pn_clean in title_clean
            tokens_pn_match = (
                all(tok in title_lower or tok in title_clean for tok in pn_tokens) if pn_tokens else False
            )

            if not (exact_pn_match or tokens_pn_match):
                return False

        # 3. Filtro de Modelo Estricto (si se especifica)
        if model_number and model_number.strip():
            model_str = model_number.strip().lower()
            model_clean = re.sub(r"[^a-z0-9]", "", model_str)
            model_tokens = [tok for tok in re.split(r"[-_\s/]+", model_str) if len(tok) >= 2]

            exact_match = model_clean in title_clean
            tokens_match = (
                all(tok in title_lower or tok in title_clean for tok in model_tokens) if model_tokens else False
            )

            if not (exact_match or tokens_match):
                return False

        # 4. Filtro de especificacion del producto (marca / tipo)
        if product_name and product_name.strip():
            name_tokens = [tok.lower() for tok in re.split(r"[-_\s/]+", product_name) if len(tok) >= 3]
            stop_words = {"puertos", "ports", "port", "para", "with", "con", "del", "las", "los", "switch", "router"}
            significant_tokens = [t for t in name_tokens if t not in stop_words]
            if significant_tokens:
                if not any(t in title_lower for t in significant_tokens):
                    return False

        # 5. Filtro de accesorios irrelevantes cuando se busca un equipo principal
        equipment_keywords = ["switch", "router", "firewall", "servidor", "server", "access point"]
        is_equipment_search = any(k in (product_name or "").lower() for k in equipment_keywords)
        if is_equipment_search:
            accessory_keywords = [
                "cable",
                "power cord",
                "power supply",
                "power adapter",
                "fuente",
                "alimentaci",
                "cargador",
                "charger",
                "ventilador",
                "cooling fan",
                "fan",
                "rack mount",
                "funda",
                "soporte",
                "bracket",
                "rail kit",
                "reemplazo",
                "replacement",
            ]
            if any(acc in title_lower for acc in accessory_keywords):
                if not any(acc in (product_name or "").lower() for acc in accessory_keywords):
                    return False

        return True

    @abstractmethod
    async def search_offers(
        self,
        query: str,
        model_number: str = None,
        part_number: str = None,
        product_name: str = None,
    ) -> List[Dict[str, Any]]:
        """
        Cada proveedor hijo DEBE implementar este método y retornar ofertas enriquecidas.
        """
        pass
