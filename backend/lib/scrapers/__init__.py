"""Scrapers por red social. Pendiente.

Librería, no contenedor: la importa `orchestrators/scraping`. Va acá para que el
código de scraping sea testeable sin levantar el ciclo entero.

Lo que viene acá se porta, no se reescribe: `insertScrap_v2.py` (branch
`add-youtube-db`) ya resuelve rotación de API keys, reintentos y la semántica de
"esto quedó incompleto".

Redes sociales a incluir: Youtube, Reddit, Forobolso y GameOver Uruguay, X y
UruguayMilitaria.

El orquestador va a pedir el scraper por `service_s` y no por red social: desde
que `id_sm` dejó de ser única, una red puede tener varios jobs con servicios
distintos. **Un `service_s` sin scraper tiene que lanzar**, no pasar de largo:
así el job cierra en ERROR y se ve, en vez de dar por terminado algo que nunca
corrió.
"""
