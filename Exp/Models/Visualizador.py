"""
Visualizador 3D de clusters de tópicos
=======================================
Carga embeddings desde messages_clean.embedding, reduce a 3D con UMAP,
colorea por tópico (de message_dt) y genera un HTML interactivo.

Uso:
    python visualize_clusters.py [--run_id 6] [--output clusters.html] [--sample 2000]

Si no se pasa --run_id, el script lista los runs disponibles y pregunta
interactivamente cuál usar.
"""

import argparse
import json
import os
import warnings
warnings.filterwarnings("ignore")

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from umap import UMAP
import plotly.express as px
import plotly.graph_objects as go

load_dotenv()

# ─────────────────────────────────────────────
# Conexión (mismo patrón que topic_modeling.py)
# ─────────────────────────────────────────────
DB_USER     = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")
DB_HOST     = os.getenv("DB_HOST")
DB_PORT     = os.getenv("DB_PORT", "3306")
DB_NAME     = "social_media_db"

DATABASE_URL = f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"

def get_engine():
    return create_engine(DATABASE_URL)


# ─────────────────────────────────────────────
# 0. Listar runs disponibles y elegir uno
# ─────────────────────────────────────────────
def list_runs(engine) -> pd.DataFrame:
    query = text("""
        SELECT r.id_r, r.date_r, r.desc_r, r.topic_qtty_r, r.id_sw, sw.version_sw
        FROM run r
        JOIN stop_words sw ON sw.id_sw = r.id_sw
        ORDER BY r.id_r DESC
    """)
    with engine.connect() as conn:
        return pd.read_sql(query, conn)


def choose_run_id(engine) -> int:
    runs = list_runs(engine)
    if runs.empty:
        raise RuntimeError("No hay runs cargados en la tabla `run`.")

    print("\nRuns disponibles:")
    for _, row in runs.iterrows():
        print(f"  [{row['id_r']}] {row['date_r']} — {row['desc_r']} "
              f"(tópicos: {row['topic_qtty_r']}, stopwords: {row['version_sw']})")

    while True:
        raw = input("\nElegí el id_r del run a visualizar: ").strip()
        if raw.isdigit() and int(raw) in runs["id_r"].values:
            return int(raw)
        print("  → id_r inválido, probá de nuevo.")


# ─────────────────────────────────────────────
# 1. Cargar datos desde la BD
# ─────────────────────────────────────────────
def load_data(engine, run_id: int) -> pd.DataFrame:
    """
    Devuelve DataFrame con:
        id_m | embedding | topic_name | probability | forum | message_preview

    Importante: messages_clean tiene PK compuesta (id_m, id_sw), así que
    el join se hace también por id_sw, tomando el id_sw del propio run
    (run.id_sw es la versión de stopwords que se usó para ese topic modeling).
    Esto evita duplicar filas si un mensaje fue limpiado con más de una
    versión de stopwords a lo largo del tiempo.
    """
    query = text("""
        SELECT
            m.id_m,
            mc.embedding,
            dt.name_dt              AS topic_name,
            md.probability_md       AS probability,
            f.name_f                AS forum,
            LEFT(mc.clean_message_mc, 80) AS message_preview
        FROM run r
        JOIN dynamic_topics dt ON dt.id_r  = r.id_r
        JOIN message_dt     md ON md.id_dt = dt.id_dt
        JOIN messages       m  ON m.id_m   = md.id_m
        JOIN messages_clean mc ON mc.id_m  = m.id_m
                                AND mc.id_sw = r.id_sw
        JOIN thread         t  ON t.id_t   = m.id_t
        JOIN forum          f  ON f.id_f   = t.id_f
        WHERE mc.embedding IS NOT NULL
          AND r.id_r = :run_id
        ORDER BY dt.name_dt
    """)

    with engine.connect() as conn:
        df = pd.read_sql(query, conn, params={"run_id": run_id})

    print(f"  → {len(df)} mensajes cargados (run #{run_id})")
    return df


# ─────────────────────────────────────────────
# 2. Parsear embeddings JSON → matriz numpy
# ─────────────────────────────────────────────
def parse_embeddings(df: pd.DataFrame) -> np.ndarray:
    print("  Parseando embeddings…", end=" ", flush=True)
    matrix = np.array([json.loads(e) for e in df["embedding"]], dtype=np.float32)
    print(f"forma {matrix.shape}")
    return matrix


# ─────────────────────────────────────────────
# 3. Reducir a 3D con UMAP
# ─────────────────────────────────────────────
def reduce_to_3d(matrix: np.ndarray) -> np.ndarray:
    print("  Reduciendo a 3D con UMAP…", end=" ", flush=True)
    reducer = UMAP(
        n_components=3,
        n_neighbors=min(15, len(matrix) - 1),
        min_dist=0.1,
        metric="cosine",
        random_state=42,
        low_memory=True,
    )
    coords = reducer.fit_transform(matrix).astype(np.float32)
    print("listo")
    return coords


# ─────────────────────────────────────────────
# 4. Visualizar con Plotly
# ─────────────────────────────────────────────
def build_figure(df: pd.DataFrame, coords: np.ndarray) -> go.Figure:
    df = df.copy()
    df["x"] = coords[:, 0]
    df["y"] = coords[:, 1]
    df["z"] = coords[:, 2]

    # Abreviar nombre del tópico para la leyenda (máx 40 chars)
    df["topic_label"] = df["topic_name"].str[:40]

    # Número de tópico para ordenar colores
    topics_ordered = df["topic_label"].value_counts().index.tolist()

    fig = px.scatter_3d(
        df,
        x="x", y="y", z="z",
        color="topic_label",
        category_orders={"topic_label": topics_ordered},
        hover_data={
            "x": False, "y": False, "z": False,
            "forum":           True,
            "probability":     ":.2f",
            "message_preview": True,
            "topic_label":     True,
        },
        labels={"topic_label": "Tópico"},
        title="Clusters de Tópicos — Embeddings 3D (UMAP)",
        opacity=0.75,
        color_discrete_sequence=px.colors.qualitative.Alphabet
        + px.colors.qualitative.Dark24,
    )

    fig.update_traces(marker=dict(size=3))
    fig.update_layout(
        legend_title_text="Tópico",
        legend=dict(itemsizing="constant", font=dict(size=10)),
        scene=dict(
            xaxis=dict(showbackground=False, showgrid=True, gridcolor="#333"),
            yaxis=dict(showbackground=False, showgrid=True, gridcolor="#333"),
            zaxis=dict(showbackground=False, showgrid=True, gridcolor="#333"),
            bgcolor="#0f0f0f",
        ),
        paper_bgcolor="#0f0f0f",
        font_color="#e0e0e0",
        margin=dict(l=0, r=0, b=0, t=40),
    )
    return fig


# ─────────────────────────────────────────────
# 5. Args y main
# ─────────────────────────────────────────────
def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--run_id",  type=int, default=None,
                   help="ID del run a visualizar (si no se pasa, se pregunta interactivamente)")
    p.add_argument("--output",  default="clusters.html",
                   help="Archivo HTML de salida")
    p.add_argument("--sample",  type=int, default=None,
                   help="Muestra aleatoria de N mensajes (útil si hay miles)")
    return p.parse_args()


def main():
    args   = parse_args()
    engine = get_engine()

    # Determinar run_id: si vino por CLI se usa ese, si no se pregunta
    run_id = args.run_id if args.run_id is not None else choose_run_id(engine)
    print(f"\nVisualizando run #{run_id}")

    # 1. Cargar
    df = load_data(engine, run_id)
    if df.empty:
        print("No hay datos para este run. ¿Corriste topic_modeling.py primero?")
        return

    # 2. Sample opcional
    if args.sample and args.sample < len(df):
        df = df.sample(args.sample, random_state=42).reset_index(drop=True)
        print(f"  → Muestra reducida a {len(df)} mensajes")

    # 3. Embeddings → matriz
    matrix = parse_embeddings(df)

    # 4. UMAP 3D
    coords = reduce_to_3d(matrix)

    # 5. Figura
    print("  Construyendo figura…", end=" ", flush=True)
    fig = build_figure(df, coords)
    print("lista")

    # 6. Guardar HTML
    fig.write_html(args.output, include_plotlyjs="cdn")
    print(f"\n✓ Visualización guardada en: {args.output}")
    print("  Abrila en cualquier navegador — es completamente interactiva.")


if __name__ == "__main__":
    main()