#!/usr/bin/env python3
"""
X (Twitter) — Guardar Sesión
==============================
Abre tu Chrome/Edge real, iniciás sesión normalmente,
y las cookies se guardan en 'x_session.json' para los scrapers.

Uso:
    python guardar_sesion.py

Requisitos:
    pip install DrissionPage
"""

import json
import sys
import subprocess
from pathlib import Path

SESSION_FILE = "x_session.json"

# Rutas comunes de Chrome/Edge en Windows
RUTAS_NAVEGADOR = [
    # Chrome
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Users\{usuario}\AppData\Local\Google\Chrome\Application\chrome.exe",
    # Edge
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

# ──────────────────────────────────────────────────────────────────────────────

def encontrar_navegador() -> str | None:
    """Busca el ejecutable de Chrome o Edge en rutas comunes de Windows."""
    import os
    usuario = os.environ.get("USERNAME", "")
    for ruta in RUTAS_NAVEGADOR:
        ruta = ruta.replace("{usuario}", usuario)
        if Path(ruta).exists():
            return ruta
    return None


def cookies_a_playwright(cookies: list) -> dict:
    """Convierte cookies de DrissionPage al formato storage_state de Playwright."""
    pw_cookies = []
    for c in cookies:
        pw_cookies.append({
            "name":     c.get("name", ""),
            "value":    c.get("value", ""),
            "domain":   c.get("domain", ".x.com"),
            "path":     c.get("path", "/"),
            "secure":   c.get("secure", False),
            "httpOnly": c.get("httpOnly", False),
            "sameSite": "Lax",
            "expires":  int(c["expiry"]) if c.get("expiry") else -1,
        })
    return {"cookies": pw_cookies, "origins": []}


def main():
    print("=" * 55)
    print("  X / Twitter — Guardador de sesión")
    print("=" * 55)

    if Path(SESSION_FILE).exists():
        r = input(f"\n⚠️  Ya existe '{SESSION_FILE}'. ¿Sobreescribir? [s/N]: ").strip().lower()
        if r != "s":
            print("Cancelado.")
            return

    from DrissionPage import ChromiumPage, ChromiumOptions

    # Buscar navegador automáticamente
    ruta_nav = encontrar_navegador()

    if not ruta_nav:
        print("\n⚠️  No se encontró Chrome ni Edge en rutas comunes.")
        print("   Ingresá la ruta completa al ejecutable:")
        print("   Ejemplo: C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe")
        ruta_nav = input("\n   Ruta: ").strip().strip('"')
        if not Path(ruta_nav).exists():
            print(f"\n❌ No existe el archivo: {ruta_nav}")
            sys.exit(1)

    print(f"\n[✓] Navegador encontrado: {ruta_nav}")
    print("[→] Abriendo el navegador...")

    opts = ChromiumOptions()
    opts.set_browser_path(ruta_nav)
    opts.set_argument("--window-size=1280,900")
    opts.set_argument("--lang=es-UY")
    opts.set_argument("--no-first-run")
    opts.set_argument("--no-default-browser-check")

    try:
        page = ChromiumPage(addr_or_opts=opts)
    except Exception as e:
        print(f"\n❌ Error al abrir el navegador: {e}")
        sys.exit(1)

    print("[✓] Navegador abierto.")
    page.get("https://x.com/login")

    print("\n" + "=" * 55)
    print("  INSTRUCCIONES")
    print("=" * 55)
    print("  1. Iniciá sesión con tu usuario y contraseña.")
    print("  2. Completá 2FA o captcha si aparece.")
    print("  3. Esperá a ver tu feed (x.com/home).")
    print("  4. Volvé acá y presioná Enter.")
    print("=" * 55)
    input("\n▶  Presioná Enter cuando estés en el feed... ")

    url_actual = page.url
    print(f"\n[i] URL actual: {url_actual}")

    if "login" in url_actual or "i/flow" in url_actual:
        print("\n⚠️  Parece que el login no se completó todavía.")
        input("   Terminá el login y presioná Enter de nuevo... ")

    # Extraer cookies
    print("\n[→] Extrayendo cookies...")
    raw_cookies = page.cookies()
    page.close()

    if not raw_cookies:
        print("\n❌ No se obtuvieron cookies. Intentá de nuevo.")
        sys.exit(1)

    # Guardar en formato Playwright
    storage_state = cookies_a_playwright(raw_cookies)
    with open(SESSION_FILE, "w", encoding="utf-8") as f:
        json.dump(storage_state, f, ensure_ascii=False, indent=2)

    n    = len(storage_state["cookies"])
    size = Path(SESSION_FILE).stat().st_size
    print(f"\n✅  Sesión guardada en '{SESSION_FILE}'")
    print(f"    Cookies: {n}  |  Tamaño: {size:,} bytes")

    if n < 3:
        print("\n⚠️  Pocas cookies — el login puede no haber sido completo.")
        print("    Intentá correr el script de nuevo.")
    else:
        print("\n    Ya podés usar feed_scraper.py y post_scraper.py normalmente.\n")


if __name__ == "__main__":
    main()