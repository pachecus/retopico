"""
Topic Modeling con BERTopic para social_media_db
================================================
Conexión via SQLAlchemy + .env (igual que initDB.py).
Extrae mensajes a pandas, entrena BERTopic localmente
y guarda resultados en run / dynamic_topics / message_dt.

Uso:
    python topic_modeling.py \
        [--start_date 2024-01-01] [--end_date 2024-06-30] \
        [--n_topics 10] [--min_topic_size 5] \
        [--desc "Mi primer run"] [--no_save]
"""

import argparse
import datetime
import os
import re
import sys
import warnings
warnings.filterwarnings("ignore")

import logging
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

from bertopic import BERTopic
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer, CountVectorizer
from sklearn.pipeline import make_pipeline
from umap import UMAP
from hdbscan import HDBSCAN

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
# 4. Entrenamiento BERTopic
# ─────────────────────────────────────────────
def build_vectorizer(lang: str) -> CountVectorizer:
    try:
        nltk.download("stopwords", quiet=True)
        sw = stopwords.words(lang)
    except Exception:
        sw = []
    return CountVectorizer(
        stop_words=sw,
        min_df=2,
        ngram_range=(1, 2),
        max_features=10_000
    )


def train_model(docs: list[str], n_topics, min_topic_size: int, lang: str):
    """
    Pipeline liviano: TF-IDF → SVD → UMAP → HDBSCAN
    No requiere GPU ni sentence-transformers.
    """
    # Silenciar el logger verboso de BERTopic
    logging.getLogger("BERTopic").setLevel(logging.WARNING)

    with tqdm(total=4, desc="  Entrenando", ncols=80, colour="green",
              bar_format="{l_bar}{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}]") as pbar:

        # Paso 1: embeddings
        pbar.set_postfix_str("TF-IDF / LSA")
        embedding_pipe = make_pipeline(
            TfidfVectorizer(max_features=8_000, ngram_range=(1, 2)),
            TruncatedSVD(n_components=min(100, len(docs) - 1), random_state=42)
        )
        embeddings = embedding_pipe.fit_transform(docs).astype(np.float64)
        pbar.update(1)

        # Paso 2: UMAP
        pbar.set_postfix_str("UMAP")
        umap_model = UMAP(
            n_neighbors=min(15, len(docs) - 1),
            n_components=5,
            min_dist=0.0,
            metric="cosine",
            random_state=42,
            low_memory=True
        )
        reduced = umap_model.fit_transform(embeddings)
        pbar.update(1)

        # Paso 3: HDBSCAN (clustering)
        pbar.set_postfix_str("Clustering")
        hdbscan_model = HDBSCAN(
            min_cluster_size=min_topic_size,
            metric="euclidean",
            cluster_selection_method="eom",
            prediction_data=True
        )
        hdbscan_model.fit(reduced)
        pbar.update(1)

        # Paso 4: BERTopic (representación y probabilidades)
        pbar.set_postfix_str("Representación")
        topic_model = BERTopic(
            umap_model=umap_model,
            hdbscan_model=hdbscan_model,
            vectorizer_model=build_vectorizer(lang),
            nr_topics=n_topics if n_topics else "auto",
            calculate_probabilities=True,
            verbose=False
        )
        topics, probs = topic_model.fit_transform(docs, embeddings=embeddings)
        pbar.update(1)

    return topic_model, topics, probs, embeddings


# ─────────────────────────────────────────────
# 5. Guardar en la BD
# ─────────────────────────────────────────────
def save_results(engine, topic_model, df: pd.DataFrame,
                 topics: list, probs, args) -> int:

    topic_info  = topic_model.get_topic_info()
    real_topics = topic_info[topic_info["Topic"] != -1]

    with engine.begin() as conn:

        # --- run ---
        conn.execute(text("""
            INSERT INTO run (id_sw, date_r, desc_r, topic_qtty_r)
            VALUES (:id_sw, :date_r, :desc_r, :qty)
        """), {"id_sw": args.id_sw,
               "date_r": datetime.datetime.now(),
               "desc_r": args.desc or "BERTopic run",
               "qty":    len(real_topics)})
        id_r = conn.execute(text("SELECT LAST_INSERT_ID()")).scalar()

        # --- dynamic_topics ---
        topic_id_map = {}
        for _, row in real_topics.iterrows():
            t_num = row["Topic"]
            words = topic_model.get_topic(t_num)
            name  = "_".join([w for w, _ in words[:5]]) if words else f"topic_{t_num}"
            conn.execute(text("""
                INSERT INTO dynamic_topics (id_r, name_dt) VALUES (:id_r, :name)
            """), {"id_r": id_r, "name": name[:100]})
            topic_id_map[t_num] = conn.execute(
                text("SELECT LAST_INSERT_ID()")
            ).scalar()

        # --- message_dt ---
        probs_arr = np.array(probs) if probs is not None else None
        rows_to_insert = []
        for i, (_, msg_row) in enumerate(tqdm(df.iterrows(), total=len(df),
                                              desc="  Preparando asignaciones",
                                              ncols=80, colour="yellow")):
            t_num = topics[i]
            if t_num == -1 or t_num not in topic_id_map:
                continue
            id_dt = topic_id_map[t_num]

            if probs_arr is not None and probs_arr.ndim == 2:
                prob = float(probs_arr[i, t_num]) if t_num < probs_arr.shape[1] else 0.0
            elif probs_arr is not None and probs_arr.ndim == 1:
                prob = float(probs_arr[i])
            else:
                prob = 1.0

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

    print(f"\n✓ Run #{id_r} guardado — {len(real_topics)} tópicos, "
          f"{len(rows_to_insert)} asignaciones.")
    return id_r


# ─────────────────────────────────────────────
# 5b. Guardar embeddings en messages.embedding
# ─────────────────────────────────────────────
def save_embeddings(engine, df: pd.DataFrame, embeddings: np.ndarray):
    import json
    n_dims = embeddings.shape[1]
    rows   = []
    for i, row in df.iterrows():
        vec     = embeddings[i].astype(np.float32)
        vec_str = json.dumps(vec.tolist())
        rows.append({"id_m": int(row["id_m"]), "id_sw": int(row["id_sw"]), "emb": vec_str})

    with engine.begin() as conn:
        with Spinner(f"Guardando {len(rows)} embeddings ({n_dims}d) en BD"):
            conn.execute(
                text("""UPDATE messages_clean
                        SET embedding = :emb
                        WHERE id_m = :id_m AND id_sw = :id_sw"""),
                rows
            )
    print(f"  → {len(rows)} embeddings ({n_dims} dimensiones) guardados en messages_clean.embedding")

# ─────────────────────────────────────────────
# 6. Resumen en consola
# ─────────────────────────────────────────────
def print_summary(topic_model, df: pd.DataFrame, topics: list):
    info = topic_model.get_topic_info()
    print("\n── Tópicos encontrados ─────────────────────────────────")
    for _, row in info.iterrows():
        if row["Topic"] == -1:
            continue
        words    = topic_model.get_topic(row["Topic"])
        top_w    = ", ".join([w for w, _ in words[:8]]) if words else "(sin palabras)"
        print(f"  [{row['Topic']:3d}]  {row['Count']:5d} msgs  │  {top_w}")

    outliers = info[info["Topic"] == -1]["Count"].values
    if outliers.size > 0:
        print(f"\n  Outliers (-1): {outliers[0]} mensajes no asignados")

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
    p.add_argument("--n_topics",       type=int,   default=None)
    p.add_argument("--min_topic_size", type=int,   default=5)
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
    topic_model, topics, probs, embeddings = train_model(
        df["doc"].tolist(), args.n_topics, args.min_topic_size, args.lang
    )

    # ── Paso 4: mostrar resumen ───────────────────────────
    print_summary(topic_model, df, topics)

    # ── Paso 5: guardar en la BD ─────────────────────────
    if not args.no_save:
        save_results(engine, topic_model, df, topics, probs, args)
        save_embeddings(engine, df, embeddings)

if __name__ == "__main__":
    main()