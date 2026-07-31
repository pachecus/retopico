from youtube_transcript_api import YouTubeTranscriptApi

def descargar_texto_yt(video_id):
    try:
        print(f"Conectando con YouTube para el video: {video_id}...")
        
        # Instanciamos y obtenemos la transcripción
        # 'es' es para español, 'en' para inglés
        ytt_api = YouTubeTranscriptApi()
        transcripcion = ytt_api.fetch(video_id, languages=['es', 'en'])
        
        # Unir todo el texto en un solo bloque
        texto_final = ""
        for linea in transcripcion:
            texto_final += linea.text + " "  # .text en vez de ['text']

        # Guardar en archivo
        with open("resultado_transcripcion.txt", "w", encoding="utf-8") as f:
            f.write(texto_final)
            
        print("--------------------------------------------------")
        print("¡LISTO! El texto se guardó en 'resultado_transcripcion.txt'")
        print("Primeros 200 caracteres:", texto_final[:200], "...")
        print("--------------------------------------------------")

    except Exception as e:
        print(f"\nERROR DETALLADO: {e}")
        print("\nPosibles causas:")
        print("1. El video no tiene subtítulos habilitados.")
        print("2. YouTube bloqueó la petición (intenta usar una VPN o espera unos minutos).")
        print("3. Revisa si tienes un archivo llamado youtube_transcript_api.py en tu carpeta.")

if __name__ == "__main__":
    # ID del video: Lis33P0JuD4 (IA en Uruguay)
    id_video = "GpR_xk-DWsQ"
    descargar_texto_yt(id_video)