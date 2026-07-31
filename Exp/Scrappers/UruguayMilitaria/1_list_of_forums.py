import requests
from bs4 import BeautifulSoup

headers = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
}

# Principal URL of the UruguayMilitaria archive
url_subforo = "http://www.uruguaymilitaria.com/Foro/archive/index.php" 

try:
    print(f"Conectando a {url_subforo}...")
    response = requests.get(url_subforo, headers=headers, timeout=10)
    print(f"Código de respuesta del servidor: {response.status_code}")
    
    if response.status_code == 200:
        soup = BeautifulSoup(response.text, 'html.parser')
        links = soup.find_all('a')
        
        print(f"Se encontraron {len(links)} enlaces en total. Filtrando...")
        print("-" * 50)
        
        enlaces_encontrados = 0
        for link in links:
            href = link.get('href')
            
            if href is not None:
                # In UruguayMilitaria, forums use 'forum-' and threads use 'thread-'
                if 'forum-' in href or 'thread-' in href:
                    enlaces_encontrados += 1
                    url_completa = f"http://www.uruguaymilitaria.com/Foro/archive/{href}" if not href.startswith('http') else href
                    titulo = link.text.strip()
                    
                    print(f"[{enlaces_encontrados}] {titulo}")
                    print(f"URL: {url_completa}")
                    print("-" * 50)
                    
        if enlaces_encontrados == 0:
            print("No se encontró ningún enlace que coincida con los criterios 'forum-' o 'thread-'.")
                
    else:
        print(f"Error al acceder a la página: Código {response.status_code}")

except Exception as e:
    print(f"Ocurrió un error inesperado: {e}")
