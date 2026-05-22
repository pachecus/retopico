import requests
from bs4 import BeautifulSoup
import time
import re

headers = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
}

# 1. URL base del hilo que quieres scrapear por completo
url_hilo_recibida = "http://www.uruguaymilitaria.com/Foro/archive/index.php?thread-193.html"

# 2. Extraer el identificador del hilo (ej: thread-560)
match = re.search(r'(thread-\d+)', url_hilo_recibida)

if match:
    id_hilo = match.group(1) # Esto guardará "thread-560"
    print(f"=== Iniciando extracción multipágina para el hilo: {id_hilo} ===")
    
    pagina_actual = 1
    continuar_scraping = True
    contador_mensajes_total = 0

    while continuar_scraping:
        # 3. Construimos la URL incremental para las páginas del hilo
        if pagina_actual == 1:
            url_dinamica = f"http://www.uruguaymilitaria.com/Foro/archive/index.php?{id_hilo}.html"
        else:
            url_dinamica = f"http://www.uruguaymilitaria.com/Foro/archive/index.php?{id_hilo}-{pagina_actual}.html"
            
        print(f"\n📄 Leyendo respuestas en: {url_dinamica}")
        
        try:
            response = requests.get(url_dinamica, headers=headers, timeout=10)
            
            if response.status_code == 200:
                soup = BeautifulSoup(response.text, 'html.parser')
                
                # Buscamos los bloques de mensajes en la página actual para MyBB
                posts = soup.find_all('div', class_='post')
                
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
                        autor_div = post.find('div', class_='author')
                        autor = autor_div.text.strip() if autor_div else "Autor desconocido"
                        
                        fecha_div = post.find('div', class_='dateline')
                        fecha = fecha_div.text.strip() if fecha_div else "Fecha no encontrada"
                        
                        # Extraer el Texto del mensaje
                        post_text = post.find('div', class_='message')
                        texto_mensaje = post_text.text.strip() if post_text else "Contenido vacío"
                        
                        # Imprimir el resultado en consola
                        print(f"=== MENSAJE #{contador_mensajes_total} (Pág. {pagina_actual}) ===")
                        print(f"Autor: {autor} | Fecha: {fecha}")
                        print(f"Mensaje:\n{texto_mensaje}")
                        print("=" * 40 + "\n")
                    
                    print(f"✅ Página {pagina_actual} procesada ({mensajes_en_pagina} mensajes extraídos).")
                    
                    # Verificamos si existe paginación o si ya llegamos al final del string the páginas
                    if "<div class=\"multipage\">" in response.text:
                        next_page_str = f"-[page].html".replace("[page]", str(pagina_actual + 1))
                        if next_page_str not in response.text:
                            print(f"\n🏁 No se detectó siguiente página en el paginador. ¡Final del hilo!")
                            continuar_scraping = False
                    else:
                        print(f"\n🏁 No hay múltiple paginación. ¡Final del hilo!")
                        continuar_scraping = False

                    if continuar_scraping:
                        pagina_actual += 1
                        time.sleep(2) # Pausa de cortesía
                    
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
    print("❌ No se pudo extraer un ID de hilo válido (formato thread-XX) de la URL proporcionada.")