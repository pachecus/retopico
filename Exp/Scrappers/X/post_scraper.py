#!/usr/bin/env python3
"""
X (Twitter) Post & Comments Scraper
=====================================
Dado un URL de un tweet, extrae:
- Tweet principal (texto, hora, usuario, métricas)
- Comentarios/replies (texto, hora, usuario, URL)

Uso:
    python post_scraper.py --url "https://x.com/usuario/status/1234567890"
    python post_scraper.py --url "https://x.com/usuario/status/1234567890" --max 50
    python post_scraper.py --url "https://x.com/usuario/status/1234567890" --output comentarios.json

Requisitos:
    pip install playwright
    playwright install chromium
"""

import asyncio
import json
import argparse
import sys
from pathlib import Path
from playwright.async_api import async_playwright

# ── Configuración ──────────────────────────────────────────────────────────────

DEFAULT_MAX_COMMENTS = 30
SCROLL_PAUSE = 2.5
LOGIN_WAIT   = 60
SESSION_FILE = "x_session.json"

# ──────────────────────────────────────────────────────────────────────────────

def parse_args():
    parser = argparse.ArgumentParser(description="Scraper de post y comentarios de X")
    parser.add_argument("--url",    required=True,             help="URL del tweet a scrapear")
    parser.add_argument("--max",    type=int, default=DEFAULT_MAX_COMMENTS, help="Máximo de comentarios")
    parser.add_argument("--output", default=None,              help="Archivo JSON de salida")
    parser.add_argument("--headed", action="store_true",       help="Mostrar el navegador (útil para login)")
    return parser.parse_args()


async def extract_tweet_data(tweet_el, page) -> dict | None:
    """Extrae los datos de un elemento tweet del DOM."""
    try:
        link_el = await tweet_el.query_selector('a[href*="/status/"]')
        if not link_el:
            return None
        href = await link_el.get_attribute("href")
        tweet_id = href.split("/status/")[-1].split("?")[0] if "/status/" in href else None
        if not tweet_id:
            return None

        tweet_url = f"https://x.com{href}" if href.startswith("/") else href

        # Usuario
        user_el = await tweet_el.query_selector('[data-testid="User-Name"]')
        display_name = ""
        handle = ""
        if user_el:
            spans = await user_el.query_selector_all("span")
            texts = [await s.inner_text() for s in spans]
            texts = [t.strip() for t in texts if t.strip() and t.strip() != "·"]
            display_name = texts[0] if texts else ""
            handle = next((t for t in texts if t.startswith("@")), "")

        # Texto
        text_el = await tweet_el.query_selector('[data-testid="tweetText"]')
        text = await text_el.inner_text() if text_el else ""

        # Hora
        time_el = await tweet_el.query_selector("time")
        timestamp_raw = await time_el.get_attribute("datetime") if time_el else ""
        time_display  = await time_el.inner_text() if time_el else ""

        # Métricas
        metrics = {}
        for metric in ["reply", "retweet", "like", "bookmark"]:
            m_el = await tweet_el.query_selector(f'[data-testid="{metric}"]')
            if m_el:
                metrics[metric] = (await m_el.inner_text()).strip()

        return {
            "id":           tweet_id,
            "url":          tweet_url,
            "display_name": display_name,
            "handle":       handle,
            "text":         text,
            "time_display": time_display,
            "timestamp":    timestamp_raw,
            "metrics":      metrics,
        }
    except Exception:
        return None


async def scrape_post(url: str, max_comments: int, headed: bool) -> dict:
    """Extrae el tweet principal y sus comentarios."""
    result = {
        "main_tweet": None,
        "comments":   [],
        "url":        url,
    }

    # Extraer el ID del tweet principal de la URL
    main_tweet_id = url.split("/status/")[-1].split("?")[0] if "/status/" in url else None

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

        # Detectar login wall
        if "login" in page.url or await page.query_selector('[data-testid="loginButton"]'):
            if headed:
                print(f"\n⚠️  X pide login. Iniciá sesión en el navegador.")
                print(f"   Tenés {LOGIN_WAIT} segundos...\n")
                await page.wait_for_timeout(LOGIN_WAIT * 1000)
            else:
                print("⚠️  X requiere login.")
                print(f"   → Corré primero: python guardar_sesion.py")
                await browser.close()
                return result

        print("[✓] Página cargada. Extrayendo tweet principal y comentarios...\n")

        seen_ids = set()
        scroll_attempts = 0
        max_scrolls = max_comments * 3

        while len(result["comments"]) < max_comments and scroll_attempts < max_scrolls:
            tweets = await page.query_selector_all('[data-testid="tweet"]')

            for tweet_el in tweets:
                data = await extract_tweet_data(tweet_el, page)
                if not data:
                    continue
                if data["id"] in seen_ids:
                    continue
                seen_ids.add(data["id"])

                # ¿Es el tweet principal?
                if main_tweet_id and data["id"] == main_tweet_id:
                    result["main_tweet"] = data
                    print("📌 TWEET PRINCIPAL:")
                    print(f"   {data['handle']} · {data['timestamp'] or data['time_display']}")
                    print(f"   {data['text'][:200].replace(chr(10), ' ')}")
                    print(f"   💬 {data['metrics'].get('reply','')}  🔁 {data['metrics'].get('retweet','')}  ❤️  {data['metrics'].get('like','')}")
                    print(f"   🔗 {data['url']}\n")
                    print("── COMENTARIOS " + "─" * 50)
                else:
                    # Es un comentario/reply
                    result["comments"].append(data)
                    n = len(result["comments"])
                    print(f"  [{n:>3}] {data['handle'] or data['display_name']} · {data['timestamp'] or data['time_display']}")
                    print(f"        {data['text'][:120].replace(chr(10), ' ')}{'…' if len(data['text']) > 120 else ''}")
                    print(f"        🔗 {data['url']}\n")

                    if len(result["comments"]) >= max_comments:
                        break

            await page.evaluate("window.scrollBy(0, 1000)")
            await page.wait_for_timeout(int(SCROLL_PAUSE * 1000))
            scroll_attempts += 1

            # Si ya tenemos el principal y suficientes comentarios, parar
            if result["main_tweet"] and len(result["comments"]) >= max_comments:
                break

        await browser.close()

    print(f"\n[✓] Comentarios extraídos: {len(result['comments'])}")
    return result


def main():
    args = parse_args()

    data = asyncio.run(scrape_post(
        url=args.url,
        max_comments=args.max,
        headed=args.headed,
    ))

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print(f"[✓] Guardado en: {args.output}")
    else:
        print("\n── JSON completo ──────────────────────────────────────")
        print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
