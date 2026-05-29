# pip install bertopic transformers torch scikit-learn umap-learn hdbscan nltk google-api-python-client python-dotenv

import os
import re
import sys

import numpy as np
import torch
import nltk
from dotenv import load_dotenv
from googleapiclient.discovery import build
from transformers import AutoTokenizer, AutoModel
from bertopic import BERTopic
from umap import UMAP
from hdbscan import HDBSCAN
from nltk.corpus import stopwords

# ── Setup ─────────────────────────────────────────────────────────────────────
load_dotenv()
nltk.download('stopwords', quiet=True)
sys.stdout.reconfigure(encoding='utf-8', errors='replace')

API_KEY = os.getenv('YT_API_KEY')

CHANNELS = [
    "fedevigevani",
    "elbananerooficial",
    "Aqumadre",
    "uruguaynaturaltv",
    "GekkoH",
    "KAMIKAZES",
    "tibsonm",
    "alaskkag",
    "TrippieSB",
    "CheloBuzz",
]

VIDEOS_PER_CHANNEL = 10
COMMENTS_PER_VIDEO = 1000
MODEL_NAME         = "guillermoruiz/bilmaLAT"

STOP_WORDS = set(stopwords.words('spanish'))


# ── YouTube fetching ──────────────────────────────────────────────────────────
def get_video_ids(youtube, handle, max_videos=VIDEOS_PER_CHANNEL):
    try:
        response = youtube.channels().list(
            part="contentDetails",
            forHandle=handle
        ).execute()
    except Exception as e:
        print(f"  Error consultando canal @{handle}: {e}")
        return []

    if not response.get('items'):
        print(f"  Canal no encontrado: @{handle}")
        return []

    uploads_playlist = (
        response['items'][0]['contentDetails']['relatedPlaylists']['uploads']
    )

    try:
        playlist_response = youtube.playlistItems().list(
            part="snippet",
            playlistId=uploads_playlist,
            maxResults=max_videos
        ).execute()
    except Exception as e:
        print(f"  Error consultando playlist de @{handle}: {e}")
        return []

    return [
        item['snippet']['resourceId']['videoId']
        for item in playlist_response.get('items', [])
    ]


def get_comments_for_video(youtube, video_id, max_comments=COMMENTS_PER_VIDEO):
    comentarios = []
    next_page_token = None

    while len(comentarios) < max_comments:
        kwargs = dict(
            part="snippet",
            videoId=video_id,
            maxResults=100,
            textFormat="plainText"
        )
        if next_page_token:
            kwargs['pageToken'] = next_page_token

        try:
            response = youtube.commentThreads().list(**kwargs).execute()
        except Exception as e:
            print(f"    Error al obtener comentarios del video {video_id}: {e}")
            break

        for item in response.get('items', []):
            text = item['snippet']['topLevelComment']['snippet']['textDisplay']
            comentarios.append(text)

        next_page_token = response.get('nextPageToken')
        if not next_page_token:
            break

    return comentarios[:max_comments]


def collect_all_comments(youtube):
    all_comments = []

    for handle in CHANNELS:
        print(f"\nProcesando @{handle}...")
        video_ids = get_video_ids(youtube, handle)
        print(f"  {len(video_ids)} video(s) encontrado(s)")

        for video_id in video_ids:
            comments = get_comments_for_video(youtube, video_id)
            print(f"  Video {video_id}: {len(comments)} comentarios")
            all_comments.extend(comments)

    return all_comments


# ── Preprocessing ─────────────────────────────────────────────────────────────
def preprocess(texts):
    cleaned = []
    for text in texts:
        text = text.lower()
        text = re.sub(r'[^a-záéíóúüñ\s]', ' ', text)
        tokens = [
            tok for tok in text.split()
            if tok not in STOP_WORDS and len(tok) >= 3
        ]
        cleaned.append(' '.join(tokens))
    return cleaned


# ── Embeddings ────────────────────────────────────────────────────────────────
def crear_embeddings(textos, tokenizer, model):
    embeddings = []
    with torch.no_grad():
        for texto in textos:
            inputs = tokenizer(
                texto,
                return_tensors="pt",
                truncation=True,
                padding=True,
                max_length=126
            )
            outputs = model(**inputs)
            embedding = outputs.last_hidden_state.mean(dim=1)
            embeddings.append(embedding.squeeze().numpy())
    return np.array(embeddings)


# ── Main pipeline ─────────────────────────────────────────────────────────────
def main():
    # 1. Build YouTube client
    youtube = build('youtube', 'v3', developerKey=API_KEY)

    # 2. Collect comments
    print("Recolectando comentarios de YouTube...")
    raw_comments = collect_all_comments(youtube)
    print(f"\nTotal de comentarios recolectados: {len(raw_comments)}")

    if len(raw_comments) < 5:
        print("Muy pocos comentarios para modelar tópicos. Abortando.")
        return

    # 3. Preprocess
    print("\nPreprocesando comentarios...")
    docs = preprocess(raw_comments)
    docs = [d for d in docs if len(d.strip()) > 0]
    print(f"Documentos tras preprocesamiento: {len(docs)}")

    # 4. Load model and generate embeddings
    print(f"\nCargando modelo {MODEL_NAME}...")
    tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)
    bert_model = AutoModel.from_pretrained(MODEL_NAME)
    bert_model.eval()

    print("Generando embeddings...")
    embeddings = crear_embeddings(docs, tokenizer, bert_model)

    # 5. Configure BERTopic adaptively based on corpus size
    n_docs = len(docs)
    print(f"\nConfigurando BERTopic para {n_docs} documentos...")
    if n_docs < 50:
        umap_model = UMAP(
            n_neighbors=min(5, n_docs - 1),
            n_components=2,
            min_dist=0.0,
            metric='cosine',
            random_state=42
        )
        hdbscan_model = HDBSCAN(
            min_cluster_size=2,
            min_samples=1,
            metric='euclidean',
            prediction_data=True
        )
    else:
        umap_model = UMAP(
            n_neighbors=15,
            n_components=5,
            min_dist=0.0,
            metric='cosine',
            random_state=42
        )
        hdbscan_model = HDBSCAN(
            min_cluster_size=10,
            min_samples=5,
            metric='euclidean',
            prediction_data=True
        )

    # 6. Fit BERTopic
    print("Ejecutando BERTopic...")
    topic_model = BERTopic(
        umap_model=umap_model,
        hdbscan_model=hdbscan_model,
        language='multilingual',
        calculate_probabilities=True,
        verbose=True
    )
    topics, probs = topic_model.fit_transform(docs, embeddings)

    # 7. Generate human-readable topic labels and apply them
    topic_labels = topic_model.generate_topic_labels(nr_words=4, separator=" | ")
    topic_model.set_topic_labels(topic_labels)

    # 8. Print results
    topic_info = topic_model.get_topic_info()
    print("\n=== TOPIC RESULTS ===")
    print(topic_info[['Topic', 'Count', 'Name']])

    print("\n=== TOP WORDS PER TOPIC ===")
    for topic_id in topic_model.get_topics():
        if topic_id == -1:
            continue
        name = topic_info.loc[topic_info['Topic'] == topic_id, 'Name'].values[0]
        words = [word for word, _ in topic_model.get_topic(topic_id)]
        print(f"Topic {topic_id} ({name}): {', '.join(words[:10])}")


if __name__ == "__main__":
    main()
