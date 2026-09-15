"""
language_stats_app.py
----------------------
Dashboard de Streamlit para explorar los resultados de la detección de
idioma (`language_m`, `language_probability_m`) sobre la tabla `messages`.

Responde preguntas del tipo:
  - ¿Cuántos mensajes hay por idioma?
  - De los mensajes marcados como español, ¿cuántos tienen probabilidad
    >= 0.9? ¿>= 0.7? ¿>= 0.5?
  - ¿Cómo se ve la distribución completa de confianza, no solo 3 cortes?
  - ¿Qué pinta tienen los mensajes "dudosos" (probabilidad baja) de un
    idioma en particular?

Usa las mismas variables de entorno que detectLanguage.py (DB_USER,
DB_PASSWORD, DB_HOST, DB_PORT), así que corriendo esto desde la raíz del
proyecto con el mismo .env ya debería andar.

Si no hay conexión a la DB disponible (por ejemplo, para probar la UI
sin la base a mano), la app ofrece un modo demo con datos sintéticos.

Uso:
    streamlit run language_stats_app.py
"""

import os

import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st
from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()

# ============================================================
# CONFIGURACIÓN
# ============================================================
DB_USER     = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")
DB_HOST     = os.getenv("DB_HOST")
DB_PORT     = os.getenv("DB_PORT")
DB_NAME     = "social_media_db"

DATABASE_URL = f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"

# Cortes de confianza fijos que pediste (0.9 / 0.7 / 0.5), más un cajón
# para todo lo que quede por debajo. Quedan como referencia rápida en el
# resumen; el histograma y el slider de abajo permiten explorar cualquier
# corte, no solo estos tres.
CONFIDENCE_BINS = [0.0, 0.5, 0.7, 0.9, 1.0 + 1e-9]
CONFIDENCE_LABELS = ["< 0.5", "0.5 – 0.7", "0.7 – 0.9", "≥ 0.9"]

st.set_page_config(
    page_title="Detección de idioma — estadísticas",
    page_icon="🌐",
    layout="wide",
)


# ============================================================
# CARGA DE DATOS
# ============================================================

@st.cache_resource(show_spinner=False)
def get_engine():
    return create_engine(DATABASE_URL)


@st.cache_data(show_spinner="Consultando mensajes en la base…", ttl=600)
def load_data() -> pd.DataFrame:
    """
    Trae id_m, language_m y language_probability_m de los mensajes que
    ya pasaron por detección de idioma (language_m IS NOT NULL).
    """
    engine = get_engine()
    query = text("""
        SELECT id_m, language_m, language_probability_m, message_m
        FROM messages
        WHERE language_m IS NOT NULL
    """)
    with engine.connect() as conn:
        df = pd.read_sql(query, conn)
    return df


@st.cache_data(show_spinner=False)
def make_demo_data(n: int = 8000, seed: int = 0) -> pd.DataFrame:
    """Datos sintéticos con forma parecida a la real, para probar la UI sin DB."""
    rng = np.random.default_rng(seed)
    langs = np.array(["es", "pt", "en", "gl", "an"])
    weights = np.array([0.72, 0.14, 0.08, 0.04, 0.02])
    lang_choice = rng.choice(langs, size=n, p=weights)

    # español y portugués con más confianza en promedio; los raros, menos
    base_conf = {"es": 0.85, "pt": 0.78, "en": 0.9, "gl": 0.55, "an": 0.5}
    probs = np.clip(
        [rng.normal(base_conf[l], 0.18) for l in lang_choice], 0.2, 0.999
    )

    fake_messages = [f"mensaje de ejemplo #{i}" for i in range(n)]
    return pd.DataFrame({
        "id_m": range(1, n + 1),
        "language_m": lang_choice,
        "language_probability_m": probs,
        "message_m": fake_messages,
    })


# ============================================================
# SIDEBAR — fuente de datos y filtros
# ============================================================

st.sidebar.header("Fuente de datos")
use_demo = st.sidebar.toggle(
    "Usar datos demo (sin conectar a la DB)",
    value=False,
    help="Útil para probar el dashboard sin tener la base a mano.",
)

if use_demo:
    df = make_demo_data()
else:
    try:
        df = load_data()
    except Exception as e:
        st.sidebar.error(f"No se pudo conectar a la DB:\n{e}")
        st.warning(
            "No se pudo leer `messages` de la base. Activá **'Usar datos "
            "demo'** en la barra lateral para ver el dashboard igual, o "
            "revisá tu `.env` (DB_USER, DB_PASSWORD, DB_HOST, DB_PORT)."
        )
        st.stop()

if df.empty:
    st.warning("La consulta no trajo mensajes con idioma detectado todavía.")
    st.stop()

df["confidence_bucket"] = pd.cut(
    df["language_probability_m"],
    bins=CONFIDENCE_BINS,
    labels=CONFIDENCE_LABELS,
    include_lowest=True,
)

st.sidebar.header("Filtros")
all_langs = sorted(df["language_m"].dropna().unique().tolist())
selected_langs = st.sidebar.multiselect(
    "Idiomas a incluir", options=all_langs, default=all_langs
)
df_f = df[df["language_m"].isin(selected_langs)]

st.sidebar.caption(f"{len(df_f):,} de {len(df):,} mensajes tras el filtro.")


# ============================================================
# ENCABEZADO + KPIs
# ============================================================

st.title("🌐 Detección de idioma — panel estadístico")
st.caption("uy-social-topic-modeling · tabla `messages`")

top_lang = df_f["language_m"].value_counts().idxmax() if not df_f.empty else "—"
mean_conf = df_f["language_probability_m"].mean() if not df_f.empty else 0.0

col1, col2, col3, col4 = st.columns(4)
col1.metric("Mensajes analizados", f"{len(df_f):,}")
col2.metric("Idiomas distintos", df_f["language_m"].nunique())
col3.metric("Idioma más frecuente", top_lang)
col4.metric("Confianza promedio", f"{mean_conf:.2f}")

st.divider()


# ============================================================
# DISTRIBUCIÓN POR IDIOMA
# ============================================================

st.subheader("Mensajes por idioma")

lang_counts = (
    df_f["language_m"].value_counts().rename_axis("idioma").reset_index(name="mensajes")
)
lang_counts["porcentaje"] = 100 * lang_counts["mensajes"] / lang_counts["mensajes"].sum()

fig_bar = px.bar(
    lang_counts.sort_values("mensajes", ascending=False),
    x="idioma", y="mensajes", text="mensajes",
    labels={"idioma": "Idioma", "mensajes": "Mensajes"},
)
fig_bar.update_traces(textposition="outside")
st.plotly_chart(fig_bar, use_container_width=True)


# ============================================================
# CORTES DE CONFIANZA (0.9 / 0.7 / 0.5) POR IDIOMA
# ============================================================

st.subheader("Mensajes por idioma según nivel de confianza")
st.caption(
    "Cortes fijos de referencia: < 0.5, 0.5–0.7, 0.7–0.9, ≥ 0.9. "
    "Más abajo hay un explorador con umbral libre."
)

pivot = (
    df_f.groupby(["language_m", "confidence_bucket"], observed=True)
    .size()
    .reset_index(name="mensajes")
)

fig_stack = px.bar(
    pivot,
    x="language_m", y="mensajes", color="confidence_bucket",
    category_orders={"confidence_bucket": CONFIDENCE_LABELS},
    labels={"language_m": "Idioma", "mensajes": "Mensajes", "confidence_bucket": "Confianza"},
    barmode="stack",
)
st.plotly_chart(fig_stack, use_container_width=True)

with st.expander("Ver tabla (idioma × nivel de confianza)"):
    table = pivot.pivot(index="language_m", columns="confidence_bucket", values="mensajes").fillna(0).astype(int)
    table = table.reindex(columns=CONFIDENCE_LABELS)
    table["total"] = table.sum(axis=1)
    st.dataframe(table, use_container_width=True)


# ============================================================
# HISTOGRAMA DE PROBABILIDAD
# ============================================================

st.subheader("Distribución de la probabilidad de detección")

hist_lang = st.selectbox(
    "Ver distribución para:", options=["(todos los idiomas)"] + all_langs
)
df_hist = df_f if hist_lang == "(todos los idiomas)" else df_f[df_f["language_m"] == hist_lang]

fig_hist = px.histogram(
    df_hist, x="language_probability_m", nbins=40,
    labels={"language_probability_m": "Probabilidad"},
)
fig_hist.add_vline(x=0.9, line_dash="dash", line_color="green", annotation_text="0.9")
fig_hist.add_vline(x=0.7, line_dash="dash", line_color="orange", annotation_text="0.7")
fig_hist.add_vline(x=0.5, line_dash="dash", line_color="red", annotation_text="0.5")
st.plotly_chart(fig_hist, use_container_width=True)


# ============================================================
# EXPLORADOR DE UMBRAL LIBRE
# ============================================================

st.subheader("Explorador de umbral")

exp_col1, exp_col2 = st.columns([2, 1])
with exp_col1:
    threshold = st.slider("Umbral de probabilidad mínima", 0.0, 1.0, 0.9, 0.01)
with exp_col2:
    exp_lang = st.selectbox("Idioma", options=["(todos)"] + all_langs, key="exp_lang")

df_exp = df_f if exp_lang == "(todos)" else df_f[df_f["language_m"] == exp_lang]
n_total = len(df_exp)
n_above = (df_exp["language_probability_m"] >= threshold).sum()
pct_above = 100 * n_above / n_total if n_total else 0.0

st.metric(
    f"Mensajes con probabilidad ≥ {threshold:.2f}",
    f"{n_above:,} / {n_total:,}",
    delta=f"{pct_above:.1f}%",
)

with st.expander("Ver una muestra de mensajes en ese umbral"):
    sample_cols = [c for c in ["id_m", "language_m", "language_probability_m", "message_m"] if c in df_exp.columns]
    st.dataframe(
        df_exp[df_exp["language_probability_m"] >= threshold][sample_cols].head(50),
        use_container_width=True,
    )

with st.expander("Ver una muestra de mensajes *debajo* de ese umbral (los dudosos)"):
    sample_cols = [c for c in ["id_m", "language_m", "language_probability_m", "message_m"] if c in df_exp.columns]
    st.dataframe(
        df_exp[df_exp["language_probability_m"] < threshold][sample_cols].head(50),
        use_container_width=True,
    )
