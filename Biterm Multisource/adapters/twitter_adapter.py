import asyncio
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from playwright.async_api import async_playwright

try:
    from langdetect import detect, LangDetectException
    _LANGDETECT_AVAILABLE = True
except ImportError:
    _LANGDETECT_AVAILABLE = False

_SCROLL_PAUSE   = 2.5
_MIN_DETECT_LEN = 20   # textos más cortos no son fiables → se aceptan igual


def _resolve_session_file(session_file: str) -> Path:
    p = Path(session_file)
    if not p.is_absolute():
        p = Path(__file__).resolve().parent.parent / session_file
    return p.resolve()


def _is_spanish(text: str) -> bool:
    if not _LANGDETECT_AVAILABLE or len(text) < _MIN_DETECT_LEN:
        return True
    try:
        return detect(text) == "es"
    except LangDetectException:
        return True


def _in_date_range(ts_raw: str, start_date: date, end_date: date) -> bool:
    if not ts_raw:
        return True
    try:
        post_date = datetime.fromisoformat(
            ts_raw.replace("Z", "+00:00")
        ).astimezone(timezone.utc).date()
        return start_date <= post_date <= end_date
    except ValueError:
        return True


async def _scrape_filtered(url: str, session_path: Path,
                            max_posts: int, max_scrolls: int,
                            start_date: date, end_date: date) -> list[str]:
    docs = []
    seen_ids = set()
    scanned = 0

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"]
        )

        ctx_kwargs = {}
        if session_path.exists():
            ctx_kwargs["storage_state"] = str(session_path)
            print(f"  [Twitter] Sesión cargada desde '{session_path.name}'")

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

        print(f"  [Twitter] Abriendo: {url}")
        await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        await page.wait_for_timeout(3000)

        if "login" in page.url or await page.query_selector('[data-testid="loginButton"]'):
            print("  [Twitter] X requiere login. Corré 'python X/guardar_sesion.py'")
            await browser.close()
            return []

        print(f"  [Twitter] Recolectando hasta {max_posts} posts en español...\n")

        scrolls = 0
        while len(docs) < max_posts and scrolls < max_scrolls:
            tweets = await page.query_selector_all('[data-testid="tweet"]')

            for tweet in tweets:
                try:
                    link_el = await tweet.query_selector('a[href*="/status/"]')
                    if not link_el:
                        continue
                    href = await link_el.get_attribute("href")
                    tweet_id = href.split("/status/")[-1].split("?")[0] if "/status/" in href else None
                    if not tweet_id or tweet_id in seen_ids:
                        continue
                    seen_ids.add(tweet_id)
                    scanned += 1

                    text_el = await tweet.query_selector('[data-testid="tweetText"]')
                    text = (await text_el.inner_text() if text_el else "").strip()
                    if not text:
                        continue

                    time_el = await tweet.query_selector("time")
                    ts_raw = await time_el.get_attribute("datetime") if time_el else ""

                    if not _in_date_range(ts_raw, start_date, end_date):
                        continue

                    if not _is_spanish(text):
                        continue

                    docs.append(text)
                    print(f"  [Twitter] [{len(docs):>3}/{max_posts}] (escaneados: {scanned}) "
                          f"{text[:80].replace(chr(10), ' ')}{'…' if len(text) > 80 else ''}")

                    if len(docs) >= max_posts:
                        break

                except Exception:
                    continue

            await page.evaluate("window.scrollBy(0, 1200)")
            await page.wait_for_timeout(int(_SCROLL_PAUSE * 1000))
            scrolls += 1

        await browser.close()

    print(f"\n  [Twitter] {len(docs)} posts en español de {scanned} escaneados")
    return docs


def fetch(start_date: date, end_date: date, config: dict) -> list[str]:
    session_file_str = config.get("session_file", "../X/x_session.json")
    search_query     = config.get("search_query", "uruguay")
    max_posts        = config.get("max_posts", 200)
    max_scrolls      = config.get("max_scrolls", max_posts * 10)

    if not _LANGDETECT_AVAILABLE:
        print("  [Twitter] Advertencia: langdetect no instalado, no se filtra por idioma")

    session_path = _resolve_session_file(session_file_str)
    if not session_path.exists():
        print(f"  [Twitter] Archivo de sesión no encontrado: {session_path}")
        print("  [Twitter] Corré 'python X/guardar_sesion.py' para autenticarte primero")
        return []

    until_date = end_date + timedelta(days=1)
    url = f"https://x.com/search?q={search_query}+lang:es+-is:retweet+since:{start_date}+until:{until_date}&f=live"

    try:
        return asyncio.run(_scrape_filtered(
            url=url,
            session_path=session_path,
            max_posts=max_posts,
            max_scrolls=max_scrolls,
            start_date=start_date,
            end_date=end_date,
        ))
    except Exception as e:
        print(f"  [Twitter] Error durante scraping: {e}")
        return []
