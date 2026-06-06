"""
Scraper de comentarios de montevideo.com.uy
Salida: CSV con columnas  text, date, article_url

Los comentarios se renderizan con JavaScript, se usa Playwright.
La paginación de comentarios se navega via MVD.CMS.ComPag.pag(N).

Uso:
    python MvdeoPortal/scraper.py --start 2025-01-01 --end 2026-05-30
    python MvdeoPortal/scraper.py --start 2025-01-01 --end 2026-05-30 --debug-url https://www.montevideo.com.uy/Noticias/...-uc963673
"""

import re
import csv
import sys
import time
import asyncio
import argparse
import requests
from datetime import date, datetime
from pathlib import Path
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

BASE_URL   = "https://www.montevideo.com.uy"
ARTICLE_RE = re.compile(r"-uc(\d+)$")

# Formato de fecha real en el DOM: DD/MM/YYYY HH:MM:SS
DATE_RE  = re.compile(r"\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2}")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-UY,es;q=0.9",
}

SECTIONS = {
    "/acategoria.aspx?310":      "Noticias",
    "/acategoria.aspx?94":       "Fútbol.uy",
    "/categoria/Pantallazo-756": "Pantallazo",
    "/acategoria.aspx?762":      "Negocios & Tendencias",
    "/acategoria.aspx?412":      "Ciencia y tecnología",
    "/acategoria.aspx?311":      "Tiempo libre",
    "/acategoria.aspx?1218":     "Modo saludable",
    "/acategoria.aspx?1699":     "Columnistas",
}

COMMENTS_LOAD_WAIT_MS = 4_000
PAGE_TURN_WAIT_MS     = 2_000


# ── HTTP (descubrimiento de artículos, sin JS) ───────────────────────────────

def _get(url: str, retries: int = 3) -> requests.Response | None:
    for attempt in range(retries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code == 200:
                return r
            print(f"  [HTTP {r.status_code}] {url}")
            return None
        except Exception as e:
            if attempt < retries - 1:
                time.sleep(3 * (attempt + 1))
            else:
                print(f"  [Error] {url}: {e}")
    return None


def _hrefs_con_uc(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    urls = set()
    for a in soup.find_all("a", href=ARTICLE_RE):
        href = a["href"]
        if href.startswith("/"):
            urls.add(BASE_URL + href)
        elif "montevideo.com.uy" in href:
            urls.add(href)
    return list(urls)


def get_article_urls(sections: dict[str, str] = SECTIONS, delay: float = 1.0) -> dict[str, str]:
    """Recolecta URLs de artículos; devuelve {url: nombre_sección}."""
    collected: dict[str, tuple[str, str]] = {}  # article_id -> (url, section)

    def _add(urls: list[str], section: str):
        for u in urls:
            m = ARTICLE_RE.search(u)
            if m:
                collected[m.group(1)] = (u, section)

    r = _get(BASE_URL)
    if r:
        _add(_hrefs_con_uc(r.text), "Portada")
    time.sleep(delay)

    for section_path, section_name in sections.items():
        for pg in range(1, 4):
            url = BASE_URL + section_path if pg == 1 else f"{BASE_URL}{section_path}?page={pg}"
            r = _get(url)
            if not r:
                break
            urls = _hrefs_con_uc(r.text)
            if not urls:
                break
            before = len(collected)
            _add(urls, section_name)
            print(f"  {section_path} p{pg}: {len(urls)} links, {len(collected)-before} nuevos")
            time.sleep(delay)

    return {url: section for url, section in collected.values()}


# ── Playwright ────────────────────────────────────────────────────────────────

async def _make_browser_context(playwright):
    browser = await playwright.chromium.launch(
        headless=True,
        args=["--no-sandbox", "--disable-blink-features=AutomationControlled"],
    )
    ctx = await browser.new_context(
        user_agent=HEADERS["User-Agent"],
        locale="es-UY",
        viewport={"width": 1280, "height": 900},
    )
    return browser, ctx


# ── Parsing ───────────────────────────────────────────────────────────────────

def _parse_date(raw: str) -> date | None:
    s = raw.strip()
    try:
        return datetime.strptime(s, "%d/%m/%Y %H:%M:%S").date()
    except ValueError:
        pass
    try:
        return datetime.strptime(s[:10], "%d/%m/%Y").date()
    except ValueError:
        pass
    return None


def _extract_comments_from_soup(soup: BeautifulSoup, article_url: str,
                                  start_date: date, end_date: date,
                                  section: str = "", article_title: str = "") -> list[dict]:
    results = []
    for div in soup.select("div.comment"):
        fecha_el = div.select_one("span.fechahora")
        texto_el = div.select_one("div.commentText")
        if not fecha_el or not texto_el:
            continue

        comment_date = _parse_date(fecha_el.get_text(strip=True))
        if comment_date and not (start_date <= comment_date <= end_date):
            continue

        text = texto_el.get_text(separator=" ", strip=True)
        text = re.sub(r"\s{2,}", " ", text)
        if len(text) < 5:
            continue

        results.append({
            "text":          text,
            "date":          str(comment_date) if comment_date else "",
            "section":       section,
            "article_title": article_title,
            "article_url":   article_url,
        })
    return results


# ── Scraping por artículo (con paginación de comentarios) ────────────────────

async def _get_comments_for_article(page, article_url: str,
                                     start_date: date, end_date: date,
                                     section: str = "") -> list[dict]:
    await page.goto(article_url, wait_until="domcontentloaded", timeout=30_000)

    # Título del artículo
    try:
        article_title = (await page.inner_text("h1")).strip()
        article_title = re.sub(r"\s{2,}", " ", article_title)
    except Exception:
        article_title = ""

    # Esperar a que aparezca el primer comentario
    try:
        await page.wait_for_selector("div.comment", timeout=COMMENTS_LOAD_WAIT_MS)
    except Exception:
        return []  # Sin comentarios

    # Leer total de páginas de comentarios
    try:
        cant_pag_text = await page.inner_text("#com_cant_pag2")
        total_pages = int(cant_pag_text.strip())
    except Exception:
        total_pages = 1

    all_comments: list[dict] = []

    for pg in range(1, total_pages + 1):
        if pg > 1:
            try:
                await page.evaluate(f"MVD.CMS.ComPag.pag({pg})")
                await page.wait_for_timeout(PAGE_TURN_WAIT_MS)
            except Exception:
                break

        html = await page.content()
        soup = BeautifulSoup(html, "html.parser")
        batch = _extract_comments_from_soup(soup, article_url, start_date, end_date,
                                             section=section, article_title=article_title)
        all_comments.extend(batch)

    return all_comments


async def _scrape_comments_batch(url_section_map: dict[str, str],
                                  start_date: date, end_date: date,
                                  delay_ms: int = 1500) -> list[dict]:
    all_comments = []
    items = list(url_section_map.items())
    total = len(items)

    async with async_playwright() as p:
        browser, ctx = await _make_browser_context(p)
        page = await ctx.new_page()

        for i, (url, section) in enumerate(items, 1):
            try:
                comments = await _get_comments_for_article(page, url, start_date, end_date,
                                                            section=section)
                slug = url.split("/")[-1][:60]
                print(f"[{i}/{total}] {len(comments):>3} comentarios → {slug}")
                all_comments.extend(comments)
            except Exception as e:
                print(f"[{i}/{total}] Error: {e}")
            await page.wait_for_timeout(delay_ms)

        await browser.close()

    return all_comments


# ── Debug ─────────────────────────────────────────────────────────────────────

async def _debug_article(url: str) -> None:
    print(f"\n{'='*60}")
    print(f"URL: {url}")
    print(f"{'='*60}")

    async with async_playwright() as p:
        browser, ctx = await _make_browser_context(p)
        page = await ctx.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=30_000)

        try:
            await page.wait_for_selector("div.comment", timeout=COMMENTS_LOAD_WAIT_MS)
        except Exception:
            print("\n[Sin comentarios o timeout esperando div.comment]")

        try:
            cant = await page.inner_text("#NNotCantCom")
            pags = await page.inner_text("#com_cant_pag2")
            print(f"\n[Comentarios totales]: {cant.strip()}")
            print(f"[Páginas de comentarios]: {pags.strip()}")
        except Exception:
            pass

        html = await page.content()
        await browser.close()

    soup = BeautifulSoup(html, "html.parser")
    comments = _extract_comments_from_soup(
        soup, url, date(2000, 1, 1), date(2100, 1, 1)
    )
    print(f"\n[Comentarios extraídos en página 1]: {len(comments)}")
    for c in comments[:3]:
        print(f"  fecha={c['date']} | texto={c['text'][:80]!r}")


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Scraper de comentarios montevideo.com.uy")
    parser.add_argument("--start",     required=True,  help="Fecha inicio YYYY-MM-DD")
    parser.add_argument("--end",       required=True,  help="Fecha fin   YYYY-MM-DD")
    parser.add_argument("--delay",     type=float, default=1.5, help="Segundos entre artículos (default 1.5)")
    parser.add_argument("--output",    default="",     help="Ruta del CSV (default: auto)")
    parser.add_argument("--debug-url", default="",     help="Inspeccionar una URL y salir")
    args = parser.parse_args()

    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    start_date = date.fromisoformat(args.start)
    end_date   = date.fromisoformat(args.end)

    if args.debug_url:
        asyncio.run(_debug_article(args.debug_url))
        return

    print(f"Rango: {start_date} → {end_date}\n")

    print("Descubriendo artículos...")
    url_section_map = get_article_urls(delay=args.delay)
    print(f"\nTotal artículos: {len(url_section_map)}\n")

    all_comments = asyncio.run(
        _scrape_comments_batch(
            url_section_map, start_date, end_date,
            delay_ms=int(args.delay * 1000),
        )
    )

    print(f"\nTotal comentarios recolectados: {len(all_comments)}")

    if not all_comments:
        print("Sin comentarios. Probá --debug-url para ver el DOM renderizado.")
        return

    out_path = args.output or str(
        Path(__file__).parent / f"comentarios_{start_date}_{end_date}.csv"
    )
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["text", "date", "section", "article_title", "article_url"])
        writer.writeheader()
        writer.writerows(all_comments)

    print(f"Guardado en: {out_path}")


if __name__ == "__main__":
    main()
