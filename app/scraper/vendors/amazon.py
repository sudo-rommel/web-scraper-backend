import re
import urllib.parse
from typing import Any, Dict, List

from bs4 import BeautifulSoup

from app.scraper.base_strategy import BaseScraperStrategy


class AmazonScraper(BaseScraperStrategy):
    """
    Estrategia de Búsqueda Inteligente para Amazon.
    [SCRAP-04] Enriquecimiento de ficha: imagen principal, stock disponible, garantía y condición Nuevo.
    """

    def __init__(self):
        super().__init__()
        self.headers.update(
            {
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Connection": "keep-alive",
                "Upgrade-Insecure-Requests": "1",
            }
        )

    async def search_offers(
        self,
        query: str,
        model_number: str = None,
        part_number: str = None,
        product_name: str = None,
    ) -> List[Dict[str, Any]]:
        query_parts = [product_name or query]
        if model_number and model_number.strip():
            query_parts.append(model_number.strip())
        if part_number and part_number.strip() and part_number.lower() not in (model_number or "").lower():
            query_parts.append(part_number.strip())

        search_term = " ".join(query_parts).strip()
        formatted_query = urllib.parse.quote_plus(search_term)

        # Filtro de condición NUEVO en Amazon
        search_url = f"https://www.amazon.com/s?k={formatted_query}&rh=p_n_condition-type%3A2224371011"

        html = await self.fetch_html(search_url)
        soup = BeautifulSoup(html or "", "html.parser")

        results = []
        items = soup.select('div[data-component-type="s-search-result"]')

        for item in items:
            try:
                title = ""
                for h2 in item.select("h2"):
                    t = h2.text.strip()
                    if len(t) > len(title):
                        title = t

                asin = None
                for a in item.select('a[href*="/dp/"]'):
                    href = a.get("href", "")
                    m = re.search(r"/dp/([A-Z0-9]{10})", href)
                    if m:
                        asin = m.group(1)
                        t_a = a.text.strip()
                        if len(t_a) > len(title) and not t_a.startswith("("):
                            title = t_a
                        break

                if not asin or not title:
                    continue

                direct_url = f"https://www.amazon.com/dp/{asin}"

                if not self.is_valid_match(
                    title, product_name or query, model_number=model_number, part_number=part_number
                ):
                    continue

                # [SCRAP-04] Extraer URL de imagen principal
                img_tag = item.select_one("img.s-image") or item.select_one("img")
                image_url = None
                if img_tag:
                    image_url = img_tag.get("src") or img_tag.get("data-src")

                # [SCRAP-04] Extraer stock disponible y garantía desde el texto de la tarjeta
                card_text = item.get_text(" ", strip=True)
                stock_quantity = self.extract_stock_quantity(card_text)
                warranty = self.extract_warranty(card_text)
                stock_status = "LIMITED" if (stock_quantity is not None and stock_quantity <= 5) else "IN_STOCK"

                # Extraer Precio
                price_tag = item.select_one(".a-price .a-offscreen") or item.select_one(".a-price-whole")
                if not price_tag:
                    try:
                        detail_html = await self.fetch_html(direct_url)
                        detail_soup = BeautifulSoup(detail_html or "", "html.parser")
                        price_tag = (
                            detail_soup.select_one(".a-price .a-offscreen")
                            or detail_soup.select_one("#priceblock_ourprice")
                            or detail_soup.select_one(".a-price")
                        )
                        if stock_quantity is None:
                            avail_tag = detail_soup.select_one("#availability")
                            if avail_tag:
                                stock_quantity = self.extract_stock_quantity(avail_tag.get_text(" ", strip=True))
                        if not image_url:
                            detail_img = detail_soup.select_one("#landingImage")
                            if detail_img:
                                image_url = detail_img.get("src")
                    except Exception:
                        pass

                if not price_tag:
                    continue

                raw_price_str = price_tag.text
                currency_code = "PEN" if ("PEN" in raw_price_str or "S/" in raw_price_str) else "USD"
                clean_num_str = (
                    raw_price_str.replace(",", "").replace("$", "").replace("PEN", "").replace("S/", "").strip()
                )
                match = re.search(r"(\d+\.?\d*)", clean_num_str)
                if not match:
                    continue
                price = float(match.group(1))
                if price <= 0:
                    continue

                rating_tag = item.select_one(".a-icon-star-small .a-icon-alt") or item.select_one(".a-icon-alt")
                rating = 0.0
                if rating_tag:
                    rating_match = re.search(r"([\d.]+)", rating_tag.text)
                    if rating_match:
                        rating = float(rating_match.group(1))

                results.append(
                    {
                        "name": title,
                        "url": direct_url,
                        "price_original": price,
                        "currency_code": currency_code,
                        "stock_status": stock_status,
                        "stock_quantity": stock_quantity,
                        "image_url": image_url,
                        "condition": "NEW",
                        "warranty": warranty or "Garantía estándar del fabricante",
                        "rating": rating,
                    }
                )
            except Exception:
                continue

        if not results:
            return []

        results.sort(key=lambda x: (x["price_original"], -x["rating"]))

        if len(results) > 2:
            avg_price = sum(r["price_original"] for r in results) / len(results)
            results = [r for r in results if r["price_original"] >= avg_price * 0.2]

        return results[:5]
