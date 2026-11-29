"""
Reglas del dominio que comparten todos los procesos
===================================================
Lo que tienen que entender igual la API, `db_manager`, los orquestadores y los
ejecutores del cluster: los estados de una tarea (`estados`), las claves de
`params_r` (`params_run`) y las reglas de ejecución de una instancia
(`ejecucion`).

Solo usa la librería estándar, a propósito: lo importan procesos que no tienen
SQLAlchemy (el ejecutor de modelos del cluster) y procesos que no tienen numpy
(los orquestadores). Por eso vive en su propio paquete y no dentro de
`db_manager` ni de `nlp_processor`.
"""
