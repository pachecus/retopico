"""
Visualizador 3D de clusters de tópicos
=======================================
Carga embeddings desde messages.embedding, reduce a 3D con UMAP,
colorea por tópico (de message_dt) y genera un HTML interactivo.

Uso:
    python visualize_clusters.py [--run_id 6] [--output clusters.html] [--sample 2000]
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
# 1. Cargar datos desde la BD
# ─────────────────────────────────────────────
def load_data(engine, run_id: int) -> pd.DataFrame:
    """
    Devuelve DataFrame con:
        id_m | embedding | topic_name | probability | forum | message_preview
    Solo mensajes que tengan embedding y estén asignados al run indicado.
    """
    query = text("""
        SELECT
            m.id_m,
            m.embedding,
            dt.name_dt          AS topic_name,
            md.probability_md   AS probability,
            f.name_f            AS forum,
            LEFT(m.clean_message_m, 80) AS message_preview
        FROM messages m
        JOIN message_dt   md  ON md.id_m  = m.id_m
        JOIN dynamic_topics dt ON dt.id_dt = md.id_dt
        JOIN thread        t   ON t.id_t  = m.id_t
        JOIN forum         f   ON f.id_f  = t.id_f
        WHERE m.embedding IS NOT NULL
          AND dt.id_r = :run_id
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
                   help="ID del run a visualizar (default: el más reciente)")
    p.add_argument("--output",  default="clusters.html",
                   help="Archivo HTML de salida")
    p.add_argument("--sample",  type=int, default=None,
                   help="Muestra aleatoria de N mensajes (útil si hay miles)")
    return p.parse_args()


def get_latest_run(engine) -> int:
    with engine.connect() as conn:
        run_id = conn.execute(text("SELECT MAX(id_r) FROM run")).scalar()
    return int(run_id)


def main():
    args   = parse_args()
    engine = get_engine()

    # Determinar run_id
    run_id = args.run_id or get_latest_run(engine)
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