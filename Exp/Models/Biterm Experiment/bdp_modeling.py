"""
Topic Modeling con BDP (Biterm-based Dirichlet Process) para social_media_db
=============================================================================
Conexión via SQLAlchemy + .env (igual que initDB.py).
Extrae mensajes a pandas, entrena un BDP (Biterm-based Dirichlet Process)
localmente y guarda resultados en run / dynamic_topics / message_dt.

BDP es una extensión no-paramétrica de BTM (Biterm Topic Model), pensado
para textos cortos: modela co-ocurrencias de pares de palabras (biterms)
agregadas en todo el corpus, igual que BTM, pero en vez de fijar el
número de tópicos K a mano usa un Chinese Restaurant Process (CRP)
dentro del muestreo de Gibbs colapsado para determinarlo automáticamente
(ver clase BDPBTM más abajo para el algoritmo completo).

Esta es la versión independiente "auto-K". Si necesitás BTM clásico con
K fijo, usá el script separado que ya tenés para eso.

Uso:
    python topic_modeling_bdp.py \
        [--start_date 2024-01-01] [--end_date 2024-06-30] \
        [--gamma0 1.0] [--beta 0.01] [--init_topics 1] \
        [--max_iter 150] [--desc "Mi primer run BDP"] [--no_save] \
        --id_sw 1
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
from sqlalchemy.exc import OperationalError
from tqdm import tqdm
from sklearn.feature_extraction.text import CountVectorizer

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
    return create_engine(
        DATABASE_URL,
        pool_pre_ping=True,   # verifica la conexión antes de usarla; si está
                               # muerta, la descarta y abre una nueva sola
        pool_recycle=3600,    # recicla conexiones cada 1h, por las dudas
    )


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
# 4. Entrenamiento BDP
# ─────────────────────────────────────────────
def build_stopwords(lang: str) -> list:
    try:
        nltk.download("stopwords", quiet=True)
        return stopwords.words(lang)
    except Exception:
        return []


# ─────────────────────────────────────────────
# 4b. BDP (Biterm-based Dirichlet Process)
# ─────────────────────────────────────────────
class BDPBTM:
    """
    Biterm-based Dirichlet Process (BDP).

    A diferencia del BTM clásico (bitermplus, K fijo), este modelo NO
    necesita que le digas cuántos tópicos hay: usa un Chinese Restaurant
    Process (CRP) dentro del muestreo de Gibbs colapsado para decidir K
    de forma automática, creando un tópico nuevo cuando conviene ("mesa
    vacía") con probabilidad proporcional a gamma0.

    Pseudocódigo implementado (el que pasaste):

        Input: biterm set B, hiperparámetros gamma0, beta
        Output: K, phi, theta

        REPEAT
          FOR x in B:
              Draw topic index k from (8)
              IF k es nuevo: K = K + 1
              Update n_z, n_{w_r|z}, n_{w_s|z}
          Compute phi y theta como (10) y (11)
        UNTIL iter > max_iter (u otra condición de parada)
        RETURN K, phi, theta

    Ecuaciones:
      (8)  Para un biterm x=(w_i, w_j) y tópico existente k:
               p(z=k | x, z_-x) ∝ n_k^{-x} * f(x|k)
           donde f(x|k) es la probabilidad predictiva de las dos
           palabras del biterm bajo el tópico k (Dirichlet-multinomial
           con prior beta), aplicada en cadena (primero w_i, luego w_j):
               f(x|k) = [(n_{w_i|k}+beta) / (n_k+W*beta)]
                       * [(n_{w_j|k}+beta+1{w_i=w_j}) / (n_k+1+W*beta)]
           Para un tópico NUEVO (aún sin biterms asignados, CRP):
               p(z=new | x, z_-x) ∝ gamma0 * f(x|k_new)
           con n_{w|k_new}=0, n_{k_new}=0 en las fórmulas de arriba.

      (10) phi_{w|z}  = (n_{w|z} + beta) / (n_z + W*beta)
           → distribución palabra-tópico (multinomial suavizada).

      (11) theta_z    = (n_z + gamma0/K) / (|B| + gamma0)
           → peso/proporción de cada tópico en el corpus (análogo a la
             media posterior de la mezcla CRP).

    Nota de performance: esto es Gibbs sampling colapsado puro en
    Python (no vectorizado como bitermplus, que usa Cython). Para
    corpus grandes puede ser lento; max_iter=100 suele alcanzar para
    corpus de miles de mensajes cortos, pero conviene calibrar.
    """

    def __init__(self, gamma0: float = 1.0, beta: float = 0.01,
                 max_iter: int = 100, init_topics: int = 1,
                 min_df: int = 2, max_features: int = 10_000,
                 stop_words=None, random_state: int = 42):
        self.gamma0 = gamma0
        self.beta = beta
        self.max_iter = max_iter
        self.init_topics = max(1, init_topics)
        self.vectorizer_params = dict(
            min_df=min_df, max_features=max_features, stop_words=stop_words
        )
        self.random_state = random_state
        self.rng = np.random.RandomState(random_state)

    def _extract_biterms(self, token_lists):
        """Biterms = todos los pares de palabras (sin repetir orden)
        dentro de cada documento. Estándar en BTM para texto corto:
        no hace falta ventana deslizante, se usa el documento entero."""
        biterms, biterm_doc = [], []
        for d, toks in enumerate(token_lists):
            n = len(toks)
            for i in range(n):
                for j in range(i + 1, n):
                    biterms.append((toks[i], toks[j]))
                    biterm_doc.append(d)
        return biterms, biterm_doc

    def fit_transform(self, docs: list[str]) -> np.ndarray:
        vec = CountVectorizer(**self.vectorizer_params)
        vec.fit(docs)
        self.vocabulary_ = vec.get_feature_names_out()
        W = len(self.vocabulary_)
        if W == 0:
            raise ValueError(
                "Vocabulario vacío tras filtrar (min_df/stop_words). "
                "Revisá el preprocesamiento."
            )
        vocab_index = {w: i for i, w in enumerate(self.vocabulary_)}
        analyzer = vec.build_analyzer()

        token_lists = [
            [vocab_index[w] for w in analyzer(doc) if w in vocab_index]
            for doc in docs
        ]

        biterms, biterm_doc = self._extract_biterms(token_lists)
        Bn = len(biterms)
        if Bn == 0:
            raise ValueError(
                "No se generaron biterms (documentos con <2 palabras "
                "válidas tras filtrar). Revisá preprocess()/min_df."
            )

        # ── init: todos los biterms arrancan en `init_topics` tópicos ──
        K = self.init_topics
        z = self.rng.randint(0, K, size=Bn)
        n_z = np.zeros(K, dtype=np.int64)
        n_wz = np.zeros((K, W), dtype=np.int64)
        for b in range(Bn):
            k = z[b]
            wi, wj = biterms[b]
            n_z[k] += 1
            n_wz[k, wi] += 1
            n_wz[k, wj] += 1

        # ── Gibbs sampling colapsado con CRP ──
        for _ in tqdm(range(self.max_iter),
                       desc="  Gibbs sampling (BDP / CRP)",
                       ncols=80, colour="magenta"):
            for b in range(Bn):
                wi, wj = biterms[b]
                same = (wi == wj)
                k_old = z[b]

                # -- remover asignación actual --
                n_z[k_old] -= 1
                n_wz[k_old, wi] -= 1
                n_wz[k_old, wj] -= 1

                if n_z[k_old] == 0:
                    # mesa vacía → se elimina el tópico y se relabelan
                    K -= 1
                    n_z = np.delete(n_z, k_old, axis=0)
                    n_wz = np.delete(n_wz, k_old, axis=0)
                    z[z > k_old] -= 1

                # -- ecuación (8): prob. de cada tópico existente + 1 nuevo --
                probs = np.empty(K + 1)
                for k in range(K):
                    f_wi = (n_wz[k, wi] + self.beta) / (n_z[k] + W * self.beta)
                    f_wj = (n_wz[k, wj] + self.beta + (1 if same else 0)) / \
                           (n_z[k] + 1 + W * self.beta)
                    probs[k] = n_z[k] * f_wi * f_wj

                f_wi_new = self.beta / (W * self.beta)
                f_wj_new = (self.beta + (1 if same else 0)) / (1 + W * self.beta)
                probs[K] = self.gamma0 * f_wi_new * f_wj_new

                total = probs.sum()
                if total <= 0 or not np.isfinite(total):
                    probs[:] = 1.0
                    total = probs.sum()
                probs /= total

                k_new = self.rng.choice(K + 1, p=probs)

                if k_new == K:
                    # ── nace un tópico nuevo (CRP) ──
                    K += 1
                    n_z = np.append(n_z, 0)
                    n_wz = np.vstack([n_wz, np.zeros((1, W), dtype=np.int64)])

                z[b] = k_new
                n_z[k_new] += 1
                n_wz[k_new, wi] += 1
                n_wz[k_new, wj] += 1

        self.K_ = K
        self.n_z_ = n_z
        self.n_wz_ = n_wz

        # ── ecuación (10): phi (palabra | tópico) ──
        self.phi_ = (n_wz + self.beta) / (n_z[:, None] + W * self.beta)

        # ── ecuación (11): theta (peso de cada tópico en el corpus) ──
        self.theta_ = (n_z + self.gamma0 / K) / (Bn + self.gamma0)

        # ── distribución tópico|documento, agregando biterms por doc ──
        n_docs = len(docs)
        p_zd = np.zeros((n_docs, K))
        for b in range(Bn):
            p_zd[biterm_doc[b], z[b]] += 1
        row_sums = p_zd.sum(axis=1, keepdims=True)
        row_sums[row_sums == 0] = 1.0
        p_zd = p_zd / row_sums

        self.p_zd_ = p_zd
        self.z_ = z
        self.biterms_ = biterms
        return p_zd

    def get_topic_words(self, n_words: int = 8) -> dict:
        result = {}
        for k in range(self.K_):
            top_idx = np.argsort(self.phi_[k])[::-1][:n_words]
            result[k] = [self.vocabulary_[i] for i in top_idx]
        return result


def train_model(docs: list[str], max_iter: int, lang: str,
                 gamma0: float = 1.0, beta: float = 0.01,
                 init_topics: int = 1):
    """
    Entrena un BDP (Biterm-based Dirichlet Process) sobre biterms
    extraídos del corpus. K NO se fija a mano: se determina solo, vía
    Chinese Restaurant Process dentro del muestreo de Gibbs colapsado
    (ver clase BDPBTM). init_topics es solo el punto de partida del
    muestreo, no el K final.
    """
    sw = build_stopwords(lang)

    print(f"  → BDP (CRP): K se determina automáticamente "
          f"(gamma0={gamma0}, beta={beta}, init_topics={init_topics})")
    model = BDPBTM(
        gamma0=gamma0,
        beta=beta,
        max_iter=max_iter,
        init_topics=init_topics,
        min_df=2,
        max_features=10_000,
        stop_words=sw if sw else None,
        random_state=42,
    )
    p_zd = model.fit_transform(docs)  # (n_docs, K descubierto)
    topics = p_zd.argmax(axis=1)      # tópico dominante por documento
    print(f"  → BDP encontró K={model.K_} tópicos")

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
               "desc_r": args.desc or "BDP run",
               "qty":    n_topics})
        id_r = conn.execute(text("SELECT LAST_INSERT_ID()")).scalar()

        # --- dynamic_topics ---
        # BDP no descarta ningún tópico como "outlier": se guardan todos.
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
    BDP no genera embeddings semánticos por documento (no hay TF-IDF→SVD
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

    # BDP no calcula coherencia (no es parte del algoritmo CRP descrito
    # en el pseudocódigo); si en algún momento se agrega, se puede leer
    # acá de la misma forma que bitermplus (model.coherence_).
    coherence = None

    print("\n── Tópicos encontrados ─────────────────────────────────")
    for t_num, words in topic_words.items():
        top_w = ", ".join(words) if words else "(sin palabras)"
        n_msg = int(counts.get(t_num, 0))
        coh_str = f"  coh={coherence[t_num]:.3f}" if coherence is not None else ""
        print(f"  [{t_num:3d}]  {n_msg:5d} msgs{coh_str}  │  {top_w}")

    # BDP no tiene outliers (-1): todos los mensajes quedan asignados.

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
    p.add_argument("--max_iter",       type=int,   default=150,
                   help="Iteraciones de Gibbs sampling. Cada iteración es "
                        "más cara que en BTM clásico (Python puro, no "
                        "Cython); 100-200 suele alcanzar para corpus de "
                        "texto corto.")
    p.add_argument("--lang",           default="spanish")
    p.add_argument("--desc",           default="")
    p.add_argument("--no_save",        action="store_true")
    p.add_argument(
            "--gamma0",
            type=float,
            default=1.0,
            help="Concentración del CRP (gamma0). Valores más altos "
                 "favorecen crear tópicos nuevos → más K."
        )
    p.add_argument(
            "--beta",
            type=float,
            default=0.01,
            help="Prior Dirichlet sobre palabras|tópico."
        )
    p.add_argument(
            "--init_topics",
            type=int,
            default=1,
            help="Número de tópicos con el que arranca el muestreo CRP "
                 "antes de converger a su propio K."
        )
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
        df["doc"].tolist(), args.max_iter, args.lang,
        gamma0=args.gamma0, beta=args.beta, init_topics=args.init_topics,
    )

    # ── Paso 4: mostrar resumen ───────────────────────────
    print_summary(model, df, topics)

    # ── Paso 5: guardar en la BD ─────────────────────────
    if not args.no_save:
        # El training puede tardar horas. Descartamos el engine viejo
        # (su conexión probablemente esté muerta) y abrimos uno nuevo
        # justo antes de escribir, en vez de confiar en que la conexión
        # original haya sobrevivido todo ese tiempo inactiva.
        engine.dispose()
        engine = get_engine()

        for intento in range(2):
            try:
                save_results(engine, model, df, topics, p_zd, args)
                break
            except OperationalError as e:
                if intento == 0:
                    print(f"  ⚠ Falló el guardado ({e.orig}); "
                          "reintentando con una conexión nueva…")
                    engine.dispose()
                    engine = get_engine()
                else:
                    raise
        #save_embeddings(engine, df, p_zd)

if __name__ == "__main__":
    main()