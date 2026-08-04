"""
Topic Modeling con bitermplus (BTM) para social_media_db
==========================================================
Conexión via SQLAlchemy + .env (igual que initDB.py).
Extrae mensajes a pandas, entrena un Biterm Topic Model (BTM)
localmente y guarda resultados en run / dynamic_topics / message_dt.

BTM está pensado específicamente para textos cortos (a diferencia de
LDA/BERTopic, que asumen documentos más largos): modela co-ocurrencias
de pares de palabras (biterms) agregadas en todo el corpus en vez de
depender del contenido de cada documento individual.

Uso:
    python topic_modeling_btm.py \
        [--start_date 2024-01-01] [--end_date 2024-06-30] \
        [--n_topics 10] [--max_iter 600] \
        [--desc "Mi primer run BTM"] [--no_save]
"""

import argparse
import datetime
import os
import re
import sys
import warnings
warnings.filterwarnings("ignore")

import threading
import time
import itertools

import pandas as pd
import numpy as np
import nltk
from nltk.corpus import stopwords
from dotenv import load_dotenv
from pathlib import Path
from sqlalchemy import create_engine, text
from tqdm import tqdm

import bitermplus as btm

load_dotenv()

# ─────────────────────────────────────────────
# Spinner  (para pasos donde BERTopic controla el tiempo)
# ─────────────────────────────────────────────
class Spinner:
    """Muestra un spinner animado mientras corre una tarea en background."""
    def __init__(self, label: str):
        self.label   = label
        self._stop   = threading.Event()
        self._thread = threading.Thread(target=self._spin, daemon=True)

    def _spin(self):
        for ch in itertools.cycle("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"):
            if self._stop.is_set():
                break
            print(f"\r  {ch}  {self.label}…", end="", flush=True)
            time.sleep(0.1)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._stop.set()
        self._thread.join()
        print(f"\r  ✓  {self.label}   ")   # limpia la línea

# ─────────────────────────────────────────────
# 1. Conexión  (mismo patrón que initDB.py)
# ─────────────────────────────────────────────
DB_USER     = os.getenv("DB_USER", "root")
DB_PASSWORD = os.getenv("DB_PASSWORD", "tu_password_super_seguro")
DB_HOST     = os.getenv("DB_HOST", "localhost")
DB_PORT     = os.getenv("DB_PORT", "3306")
DB_NAME     = "social_media_db"

DATABASE_URL = f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"


def get_engine():
    return create_engine(DATABASE_URL)


# ─────────────────────────────────────────────
# 2. Extracción → pandas
# ─────────────────────────────────────────────
def load_messages(engine, start_date=None, end_date=None, id_sw=None) -> pd.DataFrame:
    where = ["mc.clean_message_mc IS NOT NULL",
             "TRIM(mc.clean_message_mc) != ''"]
    params = {}

    if id_sw:
        where.append("mc.id_sw = :id_sw")
        params["id_sw"] = id_sw
    if start_date:
        where.append("m.date_m >= :start_date")
        params["start_date"] = start_date
    if end_date:
        where.append("m.date_m <= :end_date")
        params["end_date"] = end_date + " 23:59:59"

    query = text(f"""
        SELECT
            mc.id_m,
            mc.id_sw,
            mc.clean_message_mc,
            m.date_m,
            f.name_f  AS forum,
            t.name_t  AS thread
        FROM messages m
        JOIN messages_clean mc ON mc.id_m = m.id_m
        JOIN thread  t ON t.id_t = m.id_t
        JOIN forum   f ON f.id_f = t.id_f
        WHERE {" AND ".join(where)}
        ORDER BY m.date_m
    """)

    with engine.connect() as conn:
        df = pd.read_sql(query, conn, params=params)

    return df

# ─────────────────────────────────────────────
# 3. Preprocesamiento
# ─────────────────────────────────────────────
def preprocess(df: pd.DataFrame, lang: str) -> pd.DataFrame:
    """Limpieza adicional sobre clean_message_mc."""

    def clean(text):
        text = re.sub(r"http\S+", "", str(text))
        text = re.sub(r"[^a-záéíóúüñA-ZÁÉÍÓÚÜÑ0-9 ]", " ", text)
        text = re.sub(r"\s+", " ", text).strip().lower()
        return text

    df = df.copy()
    tqdm.pandas(desc="  Limpiando mensajes", ncols=80, colour="cyan")
    df["doc"] = df["clean_message_mc"].progress_apply(clean)

    df = df[df["doc"].str.len() > 10].reset_index(drop=True)
    print(f"  → {len(df)} mensajes válidos para modelar")
    return df


# ─────────────────────────────────────────────
# 4. Entrenamiento BTM (bitermplus)
# ─────────────────────────────────────────────
def build_stopwords(lang: str) -> list:
    try:
        nltk.download("stopwords", quiet=True)
        return stopwords.words(lang)
    except Exception:
        return []


def train_model(docs: list[str], n_topics: int, max_iter: int, lang: str):
    """
    Entrena un Biterm Topic Model con la API sklearn-style de bitermplus
    (BTMClassifier). A diferencia de BERTopic, BTM no arma embeddings
    densos por documento: trabaja directamente sobre biterms (pares de
    palabras) extraídos de todo el corpus, pensado para textos cortos.

    n_topics es obligatorio en BTM (no existe el modo "auto" de BERTopic).
    Tampoco hay tópico -1 de outliers: todo documento queda asignado al
    tópico con mayor probabilidad.
    """
    n_topics = n_topics or 10  # BTM no soporta "auto", necesitamos un valor fijo

    sw = build_stopwords(lang)

    with tqdm(total=2, desc="  Entrenando", ncols=80, colour="green",
              bar_format="{l_bar}{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}]") as pbar:

        pbar.set_postfix_str("Fit BTM (Gibbs sampling)")
        model = btm.BTMClassifier(
            n_topics=n_topics,
            max_iter=max_iter,
            random_state=42,
            vectorizer_params={
                "stop_words": sw if sw else None,
                "min_df": 2,
                "max_features": 10_000,
            },
        )
        # Nota: no pasamos verbose= acá a propósito. Algunas versiones de
        # bitermplus publicadas en PyPI todavía no exponen ese kwarg en
        # BTMClassifier.fit_transform() (los docs de "latest" en RTD se
        # generan desde la rama main, que puede ir adelantada). Si tenés
        # bitermplus >= 0.9 podés agregar verbose=False sin problema.
        p_zd = model.fit_transform(docs)  # (n_docs, n_topics)
        pbar.update(1)

        pbar.set_postfix_str("Asignando tópicos dominantes")
        topics = p_zd.argmax(axis=1)  # tópico dominante por documento
        pbar.update(1)

    return model, topics, p_zd


# ─────────────────────────────────────────────
# 5. Guardar en la BD
# ─────────────────────────────────────────────
def save_results(engine, model, df: pd.DataFrame,
                 topics: list, p_zd: np.ndarray, args) -> int:

    n_topics = p_zd.shape[1]
    topic_words = model.get_topic_words(n_words=5)  # dict {topic_id: [palabras]}

    with engine.begin() as conn:

        # --- run ---
        conn.execute(text("""
            INSERT INTO run (id_sw, date_r, desc_r, topic_qtty_r)
            VALUES (:id_sw, :date_r, :desc_r, :qty)
        """), {"id_sw": args.id_sw,
               "date_r": datetime.datetime.now(),
               "desc_r": args.desc or "BTM run",
               "qty":    n_topics})
        id_r = conn.execute(text("SELECT LAST_INSERT_ID()")).scalar()

        # --- dynamic_topics ---
        # BTM no descarta ningún tópico como "outlier": se guardan todos.
        topic_id_map = {}
        for t_num in range(n_topics):
            words = topic_words.get(t_num, [])
            name  = "_".join(words) if words else f"topic_{t_num}"
            conn.execute(text("""
                INSERT INTO dynamic_topics (id_r, name_dt) VALUES (:id_r, :name)
            """), {"id_r": id_r, "name": name[:100]})
            topic_id_map[t_num] = conn.execute(
                text("SELECT LAST_INSERT_ID()")
            ).scalar()

        # --- message_dt ---
        rows_to_insert = []
        for i, (_, msg_row) in enumerate(tqdm(df.iterrows(), total=len(df),
                                              desc="  Preparando asignaciones",
                                              ncols=80, colour="yellow")):
            t_num = int(topics[i])
            id_dt = topic_id_map[t_num]
            prob  = float(p_zd[i, t_num])

            rows_to_insert.append({
                "id_m":  int(msg_row["id_m"]),
                "id_dt": id_dt,
                "prob":  prob
            })

        if rows_to_insert:
            with Spinner("Insertando en BD"):
                conn.execute(text("""
                    INSERT INTO message_dt (id_m, id_dt, probability_md)
                    VALUES (:id_m, :id_dt, :prob)
                    ON DUPLICATE KEY UPDATE probability_md = VALUES(probability_md)
                """), rows_to_insert)

    print(f"\n✓ Run #{id_r} guardado — {n_topics} tópicos, "
          f"{len(rows_to_insert)} asignaciones.")
    return id_r


# ─────────────────────────────────────────────
# 5b. Guardar distribución doc-tópico en messages.embedding
# ─────────────────────────────────────────────
def save_embeddings(engine, df: pd.DataFrame, p_zd: np.ndarray):
    """
    BTM no genera embeddings semánticos por documento (no hay TF-IDF→SVD
    como en la versión BERTopic). Lo que sí tenemos es p_zd: la
    distribución de probabilidad de cada documento sobre los tópicos.
    La guardamos en la misma columna como una representación vectorial
    alternativa (dimensión = n_topics en vez de n_components de SVD).
    Si preferís no pisar `embedding` con esto, comentá la llamada en main().
    """
    import json
    n_dims = p_zd.shape[1]
    rows   = []
    for i, row in df.iterrows():
        vec     = p_zd[i].astype(np.float32)
        vec_str = json.dumps(vec.tolist())
        rows.append({"id_m": int(row["id_m"]), "id_sw": int(row["id_sw"]), "emb": vec_str})

    with engine.begin() as conn:
        with Spinner(f"Guardando {len(rows)} distribuciones doc-tópico ({n_dims}d) en BD"):
            conn.execute(
                text("""UPDATE messages_clean
                        SET embedding = :emb
                        WHERE id_m = :id_m AND id_sw = :id_sw"""),
                rows
            )
    print(f"  → {len(rows)} vectores doc-tópico ({n_dims} dimensiones) guardados en messages_clean.embedding")

# ─────────────────────────────────────────────
# 6. Resumen en consola
# ─────────────────────────────────────────────
def print_summary(model, df: pd.DataFrame, topics: list):
    topic_words = model.get_topic_words(n_words=8)
    counts = pd.Series(topics).value_counts().sort_index()

    # bitermplus tiene un bug conocido de dtype en Windows (long vs long long)
    # dentro del cálculo de coherencia en Cython. Si falla, seguimos sin ella.
    try:
        coherence = model.coherence_
    except ValueError:
        coherence = None
        print("  [Coherencia no disponible — bug de dtype en bitermplus/Windows]")

    print("\n── Tópicos encontrados ─────────────────────────────────")
    for t_num, words in topic_words.items():
        top_w = ", ".join(words) if words else "(sin palabras)"
        n_msg = int(counts.get(t_num, 0))
        coh_str = f"  coh={coherence[t_num]:.3f}" if coherence is not None else ""
        print(f"  [{t_num:3d}]  {n_msg:5d} msgs{coh_str}  │  {top_w}")

    # BTM no tiene outliers (-1): todos los mensajes quedan asignados.

    # Distribución por foro
    df_res = df.copy()
    df_res["topic"] = topics
    dist = (df_res[df_res["topic"] != -1]
            .groupby(["forum", "topic"])
            .size()
            .reset_index(name="count")
            .sort_values(["topic", "count"], ascending=[True, False]))
    print("\n── Distribución por foro ───────────────────────────────")
    print(dist.to_string(index=False))
    print("────────────────────────────────────────────────────────\n")


# ─────────────────────────────────────────────
# 7. Args y main
# ─────────────────────────────────────────────
def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--start_date",     default=None, help="YYYY-MM-DD")
    p.add_argument("--end_date",       default=None, help="YYYY-MM-DD")
    p.add_argument("--n_topics",       type=int,   default=10,
                   help="BTM no soporta 'auto': hay que fijar un número")
    p.add_argument("--max_iter",       type=int,   default=600,
                   help="Iteraciones de Gibbs sampling (default bitermplus: 600)")
    p.add_argument("--lang",           default="spanish")
    p.add_argument("--desc",           default="")
    p.add_argument("--no_save",        action="store_true")
    p.add_argument(
            "--id_sw",
            type=int,
            required=True,
            help="ID de la versión de stop_words a usar (debe existir en la tabla stop_words)"
        )
    return p.parse_args()


def main():
    args   = parse_args()
    engine = get_engine()

    # ── Paso 1: extraer a pandas ──────────────────────────
    with Spinner("Extrayendo mensajes de la BD"):
        df = load_messages(engine, args.start_date, args.end_date, id_sw=args.id_sw)
    print(f"  → {len(df)} filas cargadas")

    if df.empty:
        print("No hay mensajes para el rango indicado.")
        sys.exit(0)

    # ── Paso 2: preprocesar localmente ───────────────────
    print("Preprocesando…")
    df = preprocess(df, args.lang)

    if len(df) < 10:
        print("Se necesitan al menos 10 mensajes. Abortando.")
        sys.exit(1)

    # ── Paso 3: entrenar ─────────────────────────────────
    model, topics, p_zd = train_model(
        df["doc"].tolist(), args.n_topics, args.max_iter, args.lang
    )

    # ── Paso 4: mostrar resumen ───────────────────────────
    print_summary(model, df, topics)

    # ── Paso 5: guardar en la BD ─────────────────────────
    if not args.no_save:
        save_results(engine, model, df, topics, p_zd, args)
        #save_embeddings(engine, df, p_zd)

if __name__ == "__main__":
    main()