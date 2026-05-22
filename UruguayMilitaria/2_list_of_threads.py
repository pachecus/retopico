import requests
from bs4 import BeautifulSoup
import time
import re

headers = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
}

# 1. URL que recibes originalmente
url_recibida = "http://www.uruguaymilitaria.com/Foro/archive/index.php?forum-29.html"

# 2. Extraer el identificador del foro (ej: forum-29) usando Expresiones Regulares
match = re.search(r'(forum-\d+)', url_recibida)

if match:
    id_foro = match.group(1) # Esto guardará "forum-29"
    print(f"=== Detectado foro: {id_foro} ===")
    
    pagina_actual = 1
    continuar_scraping = True
    contador_hilos_total = 0

    while continuar_scraping:
        # 3. Construimos dinámicamente la URL
        # MyBB pages are appended differently: forum-29-2.html for page 2
        if pagina_actual == 1:
            url_dinamica = f"http://www.uruguaymilitaria.com/Foro/archive/index.php?{id_foro}.html"
        else:
            url_dinamica = f"http://www.uruguaymilitaria.com/Foro/archive/index.php?{id_foro}-{pagina_actual}.html"
            
        print(f"\n📄 Solicitando: {url_dinamica}")
        
        try:
            response = requests.get(url_dinamica, headers=headers, timeout=10)
            
            # Si el servidor responde bien, analizamos el contenido
            if response.status_code == 200:
                soup = BeautifulSoup(response.text, 'html.parser')
                links = soup.find_all('a')
                
                # Contamos cuántos hilos reales ('thread-') hay en esta página
                hilos_en_pagina = 0
                
                for link in links:
                    href = link.get('href')
                    if href and 'thread-' in href:
                        hilos_en_pagina += 1
                        contador_hilos_total += 1
                        url_completa = f"http://www.uruguaymilitaria.com/Foro/archive/{href}" if not href.startswith('http') else href
                        titulo_hilo = link.text.strip()
                        
                        print(f"[{contador_hilos_total}] Tema: {titulo_hilo}")
                        print(f"    URL del Hilo: {url_completa}")
                        print("-" * 50)
                
                # 4. CONDICIÓN DE PARADA: Si la página no contenía ningún hilo, asumimos que llegamos al final
                if hilos_en_pagina == 0:
                    print(f"\n🏁 La página {pagina_actual} no contiene hilos. ¡Llegamos al final del foro!")
                    continuar_scraping = False
                else:
                    print(f"✅ Página {pagina_actual} procesada con éxito ({hilos_en_pagina} hilos encontrados).")
                    
                    # MyBB no siempre devuelve 404 al exceder las páginas. Tenemos que chequear si existe el link a la página siguiente.
                    # Si no hay paginación y estamos en pagina 1, igual tenemos que parar en la 1.
                    if "<div class=\"multipage\">" in response.text:
                        # Si hay paginacion, chequeamos que exista el link para la proxima pagina
                        next_page_str = f"-[page].html".replace("[page]", str(pagina_actual + 1))
                        if next_page_str not in response.text:
                            print(f"\n🏁 No se detectó siguiente página en el paginador. ¡Final del foro!")
                            continuar_scraping = False
                    else:
                        print(f"\n🏁 No hay múltiple paginación. ¡Final del foro!")
                        continuar_scraping = False
                        
                    pagina_actual += 1 # Avanzamos a la siguiente página numérica
                    time.sleep(2) # Pausa de cortesía para el servidor
                    
            else:
                # Si devuelve un error 404 u otro, también paramos
                print(f"🛑 El servidor respondió con código {response.status_code}. Deteniendo scraping.")
                continuar_scraping = False
                
        except Exception as e:
            print(f"❌ Error al conectar a la página: {e}")
            continuar_scraping = False

    print(f"\n[FIN] Proceso terminado. Hilos totales extraídos: {contador_hilos_total}")

else:
    print("❌ No se pudo extraer un ID de foro válido (formato forum-XX) de la URL proporcionada.")