import pandas as pd
import os
from dotenv import load_dotenv
from googleapiclient.discovery import build
from dotenv import load_dotenv
load_dotenv()

load_dotenv()

# --- CONFIGURACIÓN ---
API_KEY = os.getenv('YT_API_KEY')
VIDEO_ID = 'Lis33P0JuD4'

def obtener_comentarios(video_id, api_key):
    youtube = build('youtube', 'v3', developerKey=api_key)
    comentarios = []
    
    try:
        request = youtube.commentThreads().list(
            part="snippet",
            videoId=video_id,
            maxResults=100, # Puedes aumentar esto usando paginación
            textFormat="plainText"
        )
        response = request.execute()

        for item in response['items']:
            comment = item['snippet']['topLevelComment']['snippet']
            comentarios.append({
                'autor': comment['authorDisplayName'],
                'texto': comment['textDisplay'],
                'likes': comment['likeCount'],
                'fecha': comment['publishedAt']
            })
        
        return pd.DataFrame(comentarios)
    except Exception as e:
        print(f"Error al obtener comentarios: {e}")
        return pd.DataFrame()

# --- EJECUCIÓN ---

# 1. Obtener Comentarios
print("Extrayendo comentarios...")
df_comentarios = obtener_comentarios(VIDEO_ID, API_KEY)

# --- MOSTRAR RESULTADOS ---
print("\n--- Vista previa de los Comentarios ---")
print(df_comentarios.head())

# Opcional: Guardar a CSV
# df_texto.to_csv('transcripcion_video.csv', index=False)
# df_comentarios.to_csv('comentarios_video.csv', index=False)