import os
import sys
from dotenv import load_dotenv
from googleapiclient.discovery import build
from youtube_transcript_api import YouTubeTranscriptApi
from dotenv import load_dotenv
load_dotenv()

load_dotenv()

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

API_KEY = os.getenv('YT_API_KEY')
OUTPUT_DIR = 'output'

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


def get_latest_video(youtube, handle):
    response = youtube.channels().list(
        part="contentDetails,snippet",
        forHandle=handle
    ).execute()

    if not response.get('items'):
        print(f"  Canal no encontrado: @{handle}")
        return None, None, None

    channel = response['items'][0]
    channel_title = channel['snippet']['title']
    uploads_playlist = channel['contentDetails']['relatedPlaylists']['uploads']

    playlist_response = youtube.playlistItems().list(
        part="snippet",
        playlistId=uploads_playlist,
        maxResults=1
    ).execute()

    if not playlist_response.get('items'):
        print(f"  No se encontraron videos en @{handle}")
        return channel_title, None, None

    item = playlist_response['items'][0]
    video_id = item['snippet']['resourceId']['videoId']
    video_title = item['snippet']['title']
    return channel_title, video_id, video_title


def get_comments(youtube, video_id):
    comentarios = []
    try:
        response = youtube.commentThreads().list(
            part="snippet",
            videoId=video_id,
            maxResults=100,
            textFormat="plainText"
        ).execute()

        for item in response['items']:
            c = item['snippet']['topLevelComment']['snippet']
            comentarios.append({
                'autor': c['authorDisplayName'],
                'texto': c['textDisplay'],
                'likes': c['likeCount'],
                'fecha': c['publishedAt']
            })
    except Exception as e:
        print(f"  Error al obtener comentarios: {e}")
    return comentarios


def get_transcript(video_id):
    try:
        ytt = YouTubeTranscriptApi()
        transcript = ytt.fetch(video_id, languages=['es', 'en'])
        return " ".join(line.text for line in transcript)
    except Exception as e:
        return f"[No se pudo obtener la transcripción: {e}]"


def save_txt(channel_title, video_id, video_title, transcript, comments):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    safe_title = "".join(c if c.isalnum() or c in " _-" else "_" for c in channel_title)
    filepath = os.path.join(OUTPUT_DIR, f"{safe_title}_{video_id}.txt")

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(f"CANAL: {channel_title}\n")
        f.write(f"VIDEO: {video_title}\n")
        f.write(f"URL: https://www.youtube.com/watch?v={video_id}\n")
        f.write("=" * 60 + "\n\n")

        f.write("TRANSCRIPCIÓN\n")
        f.write("-" * 60 + "\n")
        f.write(transcript + "\n\n")

        f.write("COMENTARIOS\n")
        f.write("-" * 60 + "\n")
        if comments:
            for c in comments:
                f.write(f"[{c['fecha']}] {c['autor']} (likes: {c['likes']})\n")
                f.write(f"{c['texto']}\n\n")
        else:
            f.write("[No se encontraron comentarios o están desactivados]\n")

    return filepath


def main():
    youtube = build('youtube', 'v3', developerKey=API_KEY)

    for handle in CHANNELS:
        print(f"\nProcesando @{handle}...")

        channel_title, video_id, video_title = get_latest_video(youtube, handle)
        if not video_id:
            continue

        print(f"  Video: {video_title}")
        print(f"  URL: https://www.youtube.com/watch?v={video_id}")

        print("  Obteniendo comentarios...")
        comments = get_comments(youtube, video_id)
        print(f"  {len(comments)} comentarios obtenidos")

        print("  Obteniendo transcripción...")
        transcript = get_transcript(video_id)

        filepath = save_txt(channel_title, video_id, video_title, transcript, comments)
        print(f"  Guardado en: {filepath}")

    print("\nListo!")


if __name__ == "__main__":
    main()
