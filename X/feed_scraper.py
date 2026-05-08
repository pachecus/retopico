#!/usr/bin/env python3
"""
X (Twitter) Feed Scraper
========================
Dado un URL de búsqueda o feed de X, extrae posts con:
- Texto del tweet
- Hora de publicación
- URL del post
- Usuario y handle

Uso:
    python feed_scraper.py
    python feed_scraper.py --url "https://x.com/search?q=uruguay&src=typed_query" --max 20
    python feed_scraper.py --url "https://x.com/elonmusk" --max 10 --output tweets.json

Requisitos:
    pip install playwright
    playwright install chromium
"""

import asyncio
import json
import argparse
import sys
from pathlib import Path
from datetime import datetime
from playwright.async_api import async_playwright

# ── Configuración ──────────────────────────────────────────────────────────────

DEFAULT_URL = "https://x.com/search?q=uruguay&src=typed_query"
DEFAULT_MAX_POSTS = 20
SCROLL_PAUSE = 2.5   # segundos entre scrolls
LOGIN_WAIT   = 60    # segundos para login manual si es necesario
SESSION_FILE = "x_session.json"

# ──────────────────────────────────────────────────────────────────────────────

def parse_args():
    parser = argparse.ArgumentParser(description="Scraper de feed de X/Twitter")
    parser.add_argument("--url",    default=DEFAULT_URL,       help="URL del feed o búsqueda")
    parser.add_argument("--max",    type=int, default=DEFAULT_MAX_POSTS, help="Máximo de posts a extraer")
    parser.add_argument("--output", default=None,              help="Archivo JSON de salida (opcional)")
    parser.add_argument("--headed", action="store_true",       help="Mostrar el navegador (útil para login)")
    return parser.parse_args()


async def scrape_feed(url: str, max_posts: int, headed: bool) -> list[dict]:
    """Navega al feed y extrae los tweets visibles haciendo scroll."""
    posts = []
    seen_ids = set()

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=not headed,
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"]
        )
        # Cargar sesión guardada si existe
        ctx_kwargs = {}
        if Path(SESSION_FILE).exists():
            ctx_kwargs["storage_state"] = SESSION_FILE
            print(f"[✓] Sesión cargada desde '{SESSION_FILE}'")
        else:
            print(f"[!] No se encontró '{SESSION_FILE}'. Corré guardar_sesion.py primero.")

        ctx = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 900},
            locale="es-UY",
            **ctx_kwargs,
        )
        page = await ctx.new_page()

        print(f"[→] Abriendo: {url}")
        await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        await page.wait_for_timeout(3000)

        # Detectar si hay wall de login
        if "login" in page.url or await page.query_selector('[data-testid="loginButton"]'):
            if headed:
                print("\n⚠️  X pide login. Iniciá sesión en el navegador.")
                print(f"   Tenés {LOGIN_WAIT} segundos...\n")
                await page.wait_for_timeout(LOGIN_WAIT * 1000)
            else:
                print("⚠️  X requiere login.")
                print(f"   → Corré primero: python guardar_sesion.py")
                await browser.close()
                return []

        print(f"[✓] Página cargada. Extrayendo hasta {max_posts} posts...\n")

        scroll_attempts = 0
        max_scrolls = max_posts * 3  # límite de seguridad

        while len(posts) < max_posts and scroll_attempts < max_scrolls:
            # Extraer tweets visibles en el DOM
            tweets = await page.query_selector_all('[data-testid="tweet"]')

            for tweet in tweets:
                try:
                    # ── ID único ──────────────────────────────────────────────
                    link_el = await tweet.query_selector('a[href*="/status/"]')
                    if not link_el:
                        continue
                    href = await link_el.get_attribute("href")
                    tweet_id = href.split("/status/")[-1].split("?")[0] if "/status/" in href else None
                    if not tweet_id or tweet_id in seen_ids:
                        continue
                    seen_ids.add(tweet_id)

                    # ── URL completa ──────────────────────────────────────────
                    tweet_url = f"https://x.com{href}" if href.startswith("/") else href

                    # ── Usuario ───────────────────────────────────────────────
                    user_el = await tweet.query_selector('[data-testid="User-Name"]')
                    display_name = ""
                    handle = ""
                    if user_el:
                        spans = await user_el.query_selector_all("span")
                        texts = [await s.inner_text() for s in spans]
                        texts = [t.strip() for t in texts if t.strip() and t.strip() != "·"]
                        display_name = texts[0] if texts else ""
                        handle = next((t for t in texts if t.startswith("@")), "")

                    # ── Texto ─────────────────────────────────────────────────
                    text_el = await tweet.query_selector('[data-testid="tweetText"]')
                    text = await text_el.inner_text() if text_el else ""

                    # ── Hora ──────────────────────────────────────────────────
                    time_el = await tweet.query_selector("time")
                    timestamp_raw = await time_el.get_attribute("datetime") if time_el else ""
                    time_display = await time_el.inner_text() if time_el else ""

                    # ── Métricas (opcional) ───────────────────────────────────
                    metrics = {}
                    for metric in ["reply", "retweet", "like"]:
                        m_el = await tweet.query_selector(f'[data-testid="{metric}"]')
                        if m_el:
                            m_text = await m_el.inner_text()
                            metrics[metric] = m_text.strip()

                    post = {
                        "id":           tweet_id,
                        "url":          tweet_url,
                        "display_name": display_name,
                        "handle":       handle,
                        "text":         text,
                        "time_display": time_display,
                        "timestamp":    timestamp_raw,
                        "metrics":      metrics,
                    }
                    posts.append(post)

                    # Imprimir en tiempo real
                    print(f"  [{len(posts):>3}] {handle or display_name}")
                    print(f"        {timestamp_raw or time_display}")
                    print(f"        {text[:120].replace(chr(10), ' ')}{'…' if len(text) > 120 else ''}")
                    print(f"        🔗 {tweet_url}\n")

                    if len(posts) >= max_posts:
                        break

                except Exception as e:
                    # Tweet con estructura inesperada, se omite
                    continue

            # Scroll hacia abajo
            await page.evaluate("window.scrollBy(0, 1200)")
            await page.wait_for_timeout(int(SCROLL_PAUSE * 1000))
            scroll_attempts += 1

        await browser.close()

    print(f"\n[✓] Total extraídos: {len(posts)} posts")
    return posts


def main():
    args = parse_args()

    posts = asyncio.run(scrape_feed(
        url=args.url,
        max_posts=args.max,
        headed=args.headed,
    ))

    if not posts:
        print("No se extrajeron posts.")
        sys.exit(1)

    # Guardar JSON si se indicó archivo de salida
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(posts, f, ensure_ascii=False, indent=2)
        print(f"[✓] Guardado en: {args.output}")
    else:
        # Imprimir JSON resumido al final
        print("\n── JSON completo ──────────────────────────────────────")
        print(json.dumps(posts, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
