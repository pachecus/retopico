import os
import re
import sys
from dotenv import load_dotenv
from googleapiclient.discovery import build
import nltk
from nltk.corpus import stopwords
import bitermplus as btm

load_dotenv()

nltk.download('stopwords', quiet=True)
STOPWORDS = set(stopwords.words('spanish'))

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

API_KEY = os.getenv('YT_API_KEY')
VIDEOS_PER_CHANNEL = 10
N_TOPICS = 10
N_COMMENTS_PER_VIDEO = 1000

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


def preprocess(text):
    text = text.lower()
    text = re.sub(r'http\S+', '', text)       # URLs
    text = re.sub(r'@\w+', '', text)          # menciones
    text = re.sub(r'#\w+', '', text)          # hashtags
    text = re.sub(r'[^\w\s]', '', text)       # puntuación
    text = re.sub(r'\d+', '', text)           # números
    tokens = [t for t in text.split() if t not in STOPWORDS and len(t) > 2]
    return ' '.join(tokens)


def get_latest_videos(youtube, handle, n=VIDEOS_PER_CHANNEL):
    response = youtube.channels().list(
        part="contentDetails,snippet",
        forHandle=handle
    ).execute()

    if not response.get('items'):
        print(f"  Canal no encontrado: @{handle}")
        return []

    channel = response['items'][0]
    channel_title = channel['snippet']['title']
    uploads_playlist = channel['contentDetails']['relatedPlaylists']['uploads']

    playlist_response = youtube.playlistItems().list(
        part="snippet",
        playlistId=uploads_playlist,
        maxResults=n
    ).execute()

    videos = []
    for item in playlist_response.get('items', []):
        video_id = item['snippet']['resourceId']['videoId']
        video_title = item['snippet']['title']
        videos.append((channel_title, video_id, video_title))

    return videos


def get_comments(youtube, video_id):
    comments = []
    next_page_token = None
    try:
        while len(comments) < N_COMMENTS_PER_VIDEO:
            response = youtube.commentThreads().list(
                part="snippet",
                videoId=video_id,
                maxResults=min(100, N_COMMENTS_PER_VIDEO - len(comments)),
                textFormat="plainText",
                pageToken=next_page_token
            ).execute()

            for item in response['items']:
                c = item['snippet']['topLevelComment']['snippet']
                comments.append(c['textDisplay'])

            next_page_token = response.get('nextPageToken')
            if not next_page_token:
                break
    except Exception as e:
        print(f"  Error al obtener comentarios: {e}")
    return comments


def main():
    youtube = build('youtube', 'v3', developerKey=API_KEY)

    all_comments = []

    for handle in CHANNELS:
        print(f"\nProcesando @{handle}...")
        videos = get_latest_videos(youtube, handle)

        for channel_title, video_id, video_title in videos:
            print(f"  [{channel_title}] {video_title}")
            comments = get_comments(youtube, video_id)
            print(f"    → {len(comments)} comentarios")
            all_comments.extend(comments)

    print(f"\nTotal de comentarios recolectados: {len(all_comments)}")

    print("Preprocesando comentarios...")
    clean_comments = [preprocess(c) for c in all_comments]
    clean_comments = [c for c in clean_comments if c.strip()]
    print(f"Comentarios tras preprocesado: {len(clean_comments)}")

    if len(clean_comments) < 10:
        print("Muy pocos comentarios para entrenar el modelo. Abortando.")
        return

    print(f"\nEntrenando modelo BTM con {N_TOPICS} tópicos...")
    model = btm.BTMClassifier(n_topics=N_TOPICS, random_state=42)
    model.fit_transform(clean_comments)

    print("\n=== TÓPICOS ENCONTRADOS ===")
    topic_words = model.get_topic_words(n_words=10)
    for topic_id, words in topic_words.items():
        print(f"Tópico {topic_id + 1}: {', '.join(words)}")

    try:
        coherence = model.score(all_comments)
        print(f"\nCoherencia del modelo: {coherence:.4f}")
    except ValueError:
        print("\n[Coherencia no disponible — bug de dtype en bitermplus/Windows]")


if __name__ == "__main__":
    main()