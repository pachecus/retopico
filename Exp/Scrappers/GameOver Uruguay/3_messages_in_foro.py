import requests
from bs4 import BeautifulSoup
import time
import re

headers = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
}

# 1. URL base del hilo que quieres scrapear por completo
url_hilo_recibida = "https://www.gameover.uy/archive/index.php/t-7754.html"

# 2. Extraer el identificador del hilo (ej: t-7754)
match = re.search(r'(t-\d+)', url_hilo_recibida)

if match:
    id_hilo = match.group(1) # Esto guardará "t-7754"
    print(f"=== Iniciando extracción multipágina para el hilo: {id_hilo} ===")
    
    pagina_actual = 1
    continuar_scraping = True
    contador_mensajes_total = 0

    while continuar_scraping:
        # 3. Construimos la URL incremental para las páginas del hilo
        url_dinamica = f"https://www.gameover.uy/archive/index.php/{id_hilo}-p-{pagina_actual}.html"
        print(f"\n📄 Leyendo respuestas en: {url_dinamica}")
        
        try:
            response = requests.get(url_dinamica, headers=headers, timeout=10)
            
            if response.status_code == 200:
                soup = BeautifulSoup(response.text, 'html.parser')
                
                # Buscamos los bloques de mensajes en la página actual
                posts = soup.find_all('div', class_='post')
                
                # Si vBulletin no usa 'post', intentamos la alternativa 'posttext'
                if not posts:
                    posts = soup.find_all('div', class_='posttext')
                
                mensajes_en_pagina = len(posts)
                
                # 4. CONDICIÓN DE PARADA: Si la página no tiene mensajes, terminamos
                if mensajes_en_pagina == 0:
                    print(f"\n🏁 La página {pagina_actual} no contiene mensajes. ¡Llegamos al final del hilo!")
                    continuar_scraping = False
                else:
                    # Procesamos los mensajes encontrados en esta página
                    for post in posts:
                        contador_mensajes_total += 1
                        
                        # Extraer Autor y Fecha
                        post_top = post.find('div', class_='posttop')
                        info_cabecera = post_top.text.strip() if post_top else "Autor/Fecha no encontrados"
                        
                        # Extraer el Texto del mensaje
                        post_text = post.find('div', class_='posttext')
                        texto_mensaje = post_text.text.strip() if post_text else "Contenido vacío"
                        
                        # Imprimir el resultado en consola
                        print(f"=== MENSAJE #{contador_mensajes_total} (Pág. {pagina_actual}) ===")
                        print(f"Cabecera: {info_cabecera}")
                        print(f"Mensaje:\n{texto_mensaje}")
                        print("=" * 40 + "\n")
                    
                    print(f"✅ Página {pagina_actual} procesada ({mensajes_en_pagina} mensajes extraídos).")
                    pagina_actual += 1
                    time.sleep(2) # Pausa de cortesía para el servidor de GameOver
                    
            elif response.status_code == 404:
                print(f"🏁 Se recibió un error 404 (Página no encontrada). Asumiendo el fin del hilo.")
                continuar_scraping = False
            else:
                print(f"🛑 El servidor respondió con código {response.status_code}. Deteniendo por seguridad.")
                continuar_scraping = False
                
        except Exception as e:
            print(f"❌ Ocurrió un error al procesar la página: {e}")
            continuar_scraping = False

    print(f"\n[FIN] Proceso terminado. Mensajes totales extraídos de todo el hilo: {contador_mensajes_total}")

else:
    print("❌ No se pudo extraer un ID de hilo válido (formato t-XX) de la URL proporcionada.")