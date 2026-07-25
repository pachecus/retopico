"""
Estado persistente del backfill histórico de YouTube (Fase B de
insertScrap_v2.py). Vive en un JSON local en vez de en la base de datos
porque es puro estado operativo del scraper (en qué página de la playlist
de uploads de cada canal quedamos caminando hacia atrás), no un dato de
dominio que otra herramienta necesite consultar.
"""

import json
import os
from pathlib import Path

STATE_PATH = Path(__file__).parent / "backfill_state.json"


def load_state() -> dict:
    """
    Devuelve {channel_key: {"backfill_page_token": str|None, "backfill_done": bool}}.
    Si el archivo no existe todavía (primera corrida), devuelve {} — cada
    canal se trata como "nunca empezado".
    """
    if not STATE_PATH.exists():
        return {}
    with open(STATE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_state(state: dict) -> None:
    """
    Escritura atómica: escribe a un archivo .tmp y recién después hace
    `os.replace`, que es atómico. Así, si el proceso se corta a mitad de la
    escritura (corte de luz, kill -9, etc.), el peor caso es perder el
    archivo .tmp a medio escribir — el backfill_state.json anterior (válido)
    queda intacto, nunca corrupto a medias.
    """
    tmp_path = STATE_PATH.with_suffix(".json.tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    os.replace(tmp_path, STATE_PATH)
