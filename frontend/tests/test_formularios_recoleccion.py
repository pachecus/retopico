"""La página Recolección: los jobs, la parada del sistema, la ventana del corpus, las
redes y los foros. Todo simulado: cada caso depende de cómo estén los schedules.
"""

from datetime import datetime, time

import pytest

from conftest import boton, textos

pytestmark = pytest.mark.api

PAGINA = "pages/Recoleccion.py"
ID = 700


def _job(**cambios):
    return {"id_schedule": ID, "red_social": "Reddit", "service_s": "recolector_reddit", "enabled_s": True,
            "status_s": "READY", "window_start_time_s": "10:00:00", "last_run_s": None, **cambios}


REDES = [{"id_sm": 3, "name_sm": "Reddit", "enabled_sm": True},
         {"id_sm": 4, "name_sm": "Youtube", "enabled_sm": False}]


def _config(anio=2026, pendientes=3, total=10):
    return {"anio": anio, "anio_inicio": 2019, "cambiada_en": "2026-01-01", "cobertura": {
        "cubiertos": total - pendientes, "total": total, "pendientes": pendientes},
            "ventana_utc": {"desde": f"{anio}-01-01T03:00", "hasta": f"{anio + 1}-01-01T03:00"}}


def _foro(id_f=11, estado="cubierto", hilos=5, external="sub", nombre="Un foro"):
    return {"id_f": id_f, "nombre": nombre, "red": "Reddit", "external_id_f": external, "estado": estado, "hilos": hilos}


@pytest.fixture
def pagina(abrir, api):
    """La página con esos datos. Lo no pasado queda en un estado sin nada que mostrar."""
    def armar(jobs=(), salud=None, config=None, foros=(), redes=REDES):
        for ruta, cuerpo in {"/scheduler/jobs": list(jobs), "/scheduler/solapamientos": [],
                             "/scheduler/logs/huerfanos": [], "/social-media": redes,
                             "/collection/config": config or _config(), "/collection/foros": list(foros)}.items():
            api.respuestas.setdefault(("GET", ruta), (200, cuerpo))
        api.respuestas.setdefault(("GET", "/scheduler/salud"), (200, salud) if salud else (404, {"detail": "no hay"}))
        api.respuestas.setdefault(("GET", f"/scheduler/jobs/{ID}/logs"), (200, []))
        return abrir(PAGINA)
    return armar


def _sin_clave(at, tipo, etiqueta):
    return next(w for w in getattr(at, tipo) if w.label == etiqueta and not w.key)


def _en_dialogo(at, disparador, etiqueta, *tildar):
    """Toca un botón de un `st.dialog`, abierto por el botón con key `disparador`.

    El navegador reejecuta sólo el diálogo, y AppTest siempre corre la página
    entera: para que el diálogo se vuelva a abrir, el botón que lo abre tiene que
    dispararse en la misma pasada. Las casillas van en una pasada antes: el botón
    que habilitan recién está habilitado en la corrida siguiente, y AppTest no
    deja tocar uno deshabilitado. El del diálogo es el que no tiene key: la
    etiqueta puede repetir la del disparador ("Eliminar", "Retirar")."""
    if tildar:
        for casilla in tildar:
            at.checkbox(key=casilla).check()
        at.button(key=disparador).click()
        at.run()
    at.button(key=disparador).click()
    _sin_clave(at, "button", etiqueta).click()
    return at.run()


# ── La lista de jobs ─────────────────────────────────────────────────────────

def _visibles(at):
    return sorted(b.key for b in at.button if (b.key or "").startswith("toggle_"))


def test_los_filtros_de_la_lista(pagina):
    at = pagina(jobs=[_job(), _job(id_schedule=701, enabled_s=False, red_social="Youtube", service_s="yt")])
    assert "Mostrando 2 de 2 jobs" in [c.value for c in at.caption]

    at.selectbox(key="filtro_estado").set_value("Activos").run()
    assert _visibles(at) == [f"toggle_{ID}"]
    at.selectbox(key="filtro_estado").set_value("Pausados").run()
    assert _visibles(at) == ["toggle_701"]
    at.selectbox(key="filtro_estado").set_value("Todos")
    at.text_input(key="filtro_texto").set_value("YOUTUBE").run()
    assert _visibles(at) == ["toggle_701"]
    at.text_input(key="filtro_texto").set_value("no existe").run()
    assert any("Ningún job coincide" in i.value for i in at.info)


@pytest.mark.parametrize("activo, etiqueta, nuevo", [(True, "Pausar", False), (False, "Activar", True)])
def test_pausar_y_activar(pagina, api, orden_de_dibujo, activo, etiqueta, nuevo):
    at = pagina(jobs=[_job(enabled_s=activo)])
    assert at.button(key=f"toggle_{ID}").label == etiqueta
    at.button(key=f"toggle_{ID}").click().run()
    assert api.de("PATCH", f"/scheduler/jobs/{ID}") == [{"enabled_s": nuevo}]
    texto = "activado" if nuevo else "pausado"
    assert orden_de_dibujo[-2:] == ["rerun", f"toast: Job {texto} correctamente."]


def test_reactivar_solo_se_ofrece_si_hay_algo_que_rearmar(pagina, api):
    assert f"reactivar_{ID}" not in [b.key for b in pagina(jobs=[_job()]).button]


@pytest.mark.parametrize("clave, cuerpo_pedido", [("toggle", {"enabled_s": False}), ("reactivar", {"status_s": "READY"})])
def test_el_error_de_una_accion_del_job_se_muestra(pagina, api, clave, cuerpo_pedido):
    api.responder("PATCH", f"/scheduler/jobs/{ID}", {"detail": "No se puede"}, 409)
    at = pagina(jobs=[_job(status_s="ERROR")])
    at.button(key=f"{clave}_{ID}").click().run()
    assert api.de("PATCH", f"/scheduler/jobs/{ID}") == [cuerpo_pedido]
    assert "Error 409: No se puede" in [e.value for e in at.error]


def test_reactivar_un_job_caido(pagina, api, orden_de_dibujo):
    at = pagina(jobs=[_job(status_s="ERROR")])
    at.button(key=f"reactivar_{ID}").click().run()
    assert api.de("PATCH", f"/scheduler/jobs/{ID}") == [{"status_s": "READY"}]
    assert not at.exception
    assert orden_de_dibujo[-2:] == ["rerun", "toast: Job reactivado: vuelve a estar en espera."]


def test_no_se_elimina_un_job_que_esta_corriendo(pagina):
    assert pagina(jobs=[_job(status_s="RUNNING")]).button(key=f"borrar_{ID}").disabled


def test_eliminar_avisa_que_las_corridas_quedan(pagina, api):
    api.responder("GET", f"/scheduler/jobs/{ID}/logs", ["a", "b"])
    at = pagina(jobs=[_job()])
    at.button(key=f"borrar_{ID}").click().run()
    assert any("**2** corrida(s)" in i.value for i in at.info)
    assert api.escrituras == []                         # abrir el diálogo no borra

    _en_dialogo(at, f"borrar_{ID}", "Eliminar")
    assert ("DELETE", f"/scheduler/jobs/{ID}", None) in api.escrituras


def test_el_rechazo_al_eliminar_se_muestra(pagina, api):
    api.responder("DELETE", f"/scheduler/jobs/{ID}", {"detail": "Está corriendo"}, 409)
    at = pagina(jobs=[_job()])
    at.button(key=f"borrar_{ID}").click().run()
    _en_dialogo(at, f"borrar_{ID}", "Eliminar")
    assert "Error 409: Está corriendo" in [e.value for e in at.error]


def test_cancelar_el_borrado_no_manda_nada(pagina, api):
    at = pagina(jobs=[_job()])
    at.button(key=f"borrar_{ID}").click().run()
    _en_dialogo(at, f"borrar_{ID}", "Cancelar")
    assert api.escrituras == []


# ── Editar un job ────────────────────────────────────────────────────────────

def test_editar_un_job(pagina, api, orden_de_dibujo):
    at = pagina(jobs=[_job()])
    assert at.time_input(key=f"edit_window_{ID}").value == time(10, 0)
    at.text_input(key=f"edit_service_{ID}").set_value("otro")
    at.time_input(key=f"edit_window_{ID}").set_value(time(14, 30))
    boton(at, "Guardar cambios").click().run()
    assert api.de("PATCH", f"/scheduler/jobs/{ID}") == [{"service_s": "otro", "window_start_time_s": "14:30:00"}]
    assert orden_de_dibujo[-2:] == ["rerun", "toast: Job actualizado."]


@pytest.mark.parametrize("hora, esperada", [("10:15", time(10, 15)), (None, None), ("cualquiera", None)])
def test_la_hora_guardada_se_interpreta(pagina, hora, esperada):
    assert pagina(jobs=[_job(window_start_time_s=hora)]).time_input(key=f"edit_window_{ID}").value == esperada


def test_el_rechazo_al_editar_se_muestra(pagina, api):
    api.responder("PATCH", f"/scheduler/jobs/{ID}", {"detail": "Ventana muy tardía"}, 422)
    at = pagina(jobs=[_job()])
    boton(at, "Guardar cambios").click().run()
    assert "Error 422: Ventana muy tardía" in [e.value for e in at.error]


# ── Logs ─────────────────────────────────────────────────────────────────────

def test_los_logs_de_un_job(pagina, api):
    api.responder("GET", f"/scheduler/jobs/{ID}/logs", ["2026-01-02.jsonl", "2026-01-01.jsonl"])
    api.responder("GET", f"/scheduler/jobs/{ID}/logs/2026-01-02.jsonl", {"lineas": [{"event": "uno"}]})
    api.responder("GET", f"/scheduler/jobs/{ID}/logs/2026-01-01.jsonl", {"lineas": [{"event": "dos"}]})
    at = pagina(jobs=[_job()])
    assert "uno" in textos(at)
    at.selectbox(key=f"corrida_{ID}").set_value("2026-01-01.jsonl").run()
    assert "dos" in textos(at)


def test_job_sin_corridas(pagina):
    assert "Este job todavía no registró ninguna corrida." in [c.value for c in pagina(jobs=[_job()]).caption]


@pytest.mark.parametrize("ruta", [f"/scheduler/jobs/{ID}/logs", f"/scheduler/jobs/{ID}/logs/a.jsonl"])
def test_si_los_logs_fallan_se_muestra_el_error(pagina, api, ruta):
    api.responder("GET", f"/scheduler/jobs/{ID}/logs", ["a.jsonl"])
    api.responder("GET", ruta, {"detail": "se rompió"}, 500)
    assert "Error 500: se rompió" in [e.value for e in pagina(jobs=[_job()]).error]


def test_las_corridas_de_jobs_eliminados_siguen_a_la_vista(pagina, api):
    api.responder("GET", "/scheduler/logs/huerfanos", [{"id_schedule": 55, "corridas": ["viejo.jsonl"]}])
    api.responder("GET", "/scheduler/jobs/55/logs/viejo.jsonl", {"lineas": [{"event": "de antes"}]})
    at = pagina()
    assert ":gray[:material/inventory_2:] Corridas de jobs eliminados" in [s.value for s in at.subheader]
    assert "de antes" in textos(at)


def test_si_el_log_de_un_job_eliminado_falla_se_muestra_el_error(pagina, api):
    api.responder("GET", "/scheduler/logs/huerfanos", [{"id_schedule": 55, "corridas": ["viejo.jsonl"]}])
    api.responder("GET", "/scheduler/jobs/55/logs/viejo.jsonl", {"detail": "No está"}, 500)
    assert "Error 500: No está" in [e.value for e in pagina().error]


def test_avisa_de_las_ventanas_que_se_pisan(pagina, api):
    api.responder("GET", "/scheduler/solapamientos", [{"mensaje": "Reddit y Youtube se pisan"}])
    assert any("Reddit y Youtube se pisan" in w.value for w in pagina().warning)


def test_sin_jobs_lo_dice(pagina):
    assert any("No hay jobs registrados todavía" in i.value for i in pagina().info)


def test_si_los_jobs_no_cargan_se_muestra_el_error(pagina, api):
    api.responder("GET", "/scheduler/jobs", {"detail": "se rompió"}, 500)
    assert "Error 500: se rompió" in [e.value for e in pagina().error]


# ── La parada del sistema ────────────────────────────────────────────────────

SALUD = {"motivo": "Corrida colgada", "colgados": ["Reddit", "Youtube"], "ts": "2026-01-01T10:00:00",
         "conteos": {"mensajes_nuevos": 1500}, "ultimo_mensaje_por_foro": {"Un foro": "2026-01-01T09:00:00"},
         "chequeos": {"integridad_bien": {"estado": "OK", "valor": 0}, "duplicados": {"estado": "MAL", "valor": 7}}}


def test_el_banner_de_parada_muestra_el_analisis(pagina):
    at = pagina(jobs=[_job(status_s="ERROR")], salud=SALUD)
    errores = [e.value for e in at.error]
    assert "**Sistema detenido.** Corrida colgada — Reddit, Youtube" in errores
    assert "duplicados: 7" in errores
    assert "integridad bien: 0" in [s.value for s in at.success]
    assert {m.label: m.value for m in at.metric}["Mensajes nuevos"] == "1.500"
    assert at.dataframe[0].value["Foro"].tolist() == ["Un foro"]


def test_un_reporte_viejo_sin_jobs_caidos_no_muestra_el_banner(pagina):
    # El reporte queda como historial: lo que dice que sigue vigente es el ERROR.
    at = pagina(jobs=[_job()], salud=SALUD)
    assert not any("Sistema detenido" in e.value for e in at.error)
    assert "btn_reactivar_todos" not in [b.key for b in at.button]


def test_reactivar_todos(pagina, api, orden_de_dibujo):
    api.responder("POST", "/scheduler/reactivar", {"reactivados": 3})
    at = pagina(jobs=[_job(status_s="ERROR")], salud=SALUD)
    at.button(key="btn_reactivar_todos").click().run()
    assert len(api.de("POST", "/scheduler/reactivar")) == 1
    assert not at.exception
    # Sólo el orden: esta página sigue dibujando el banner de parada después del toast.
    toast = "toast: 3 schedule(s) en READY. El orquestador retoma en menos de un minuto."
    assert orden_de_dibujo.index("rerun") < orden_de_dibujo.index(toast)


def test_el_error_al_reactivar_todos_se_muestra(pagina, api):
    api.responder("POST", "/scheduler/reactivar", {"detail": "No se pudo"}, 500)
    at = pagina(jobs=[_job(status_s="ERROR")], salud=SALUD)
    at.button(key="btn_reactivar_todos").click().run()
    assert "Error 500: No se pudo" in [e.value for e in at.error]


# ── Crear un job ─────────────────────────────────────────────────────────────

def _crear(at, servicio="recolector_nuevo"):
    _sin_clave(at, "text_input", "Nombre del servicio").set_value(servicio)
    return boton(at, "Crear job").click().run()


def test_crear_un_job_solo_ofrece_las_redes_activas(pagina, api):
    api.responder("POST", "/scheduler/jobs", {"id_schedule": 900, "advertencias": ["Se pisa con Reddit"]}, 201)
    at = pagina()
    selector = _sin_clave(at, "selectbox", "Red social")
    assert selector.options == ["Reddit"]               # Youtube está retirada
    _sin_clave(at, "time_input", "Hora de inicio de ventana (Default: 00:00:00)").set_value(time(8, 0))
    _sin_clave(at, "toggle", "Activar inmediatamente").set_value(False)
    _crear(at)
    assert api.de("POST", "/scheduler/jobs") == [
        {"id_sm": 3, "service_s": "recolector_nuevo", "enabled_s": False, "window_start_time_s": "08:00:00"}]
    assert any("`900`" in s.value for s in at.success)
    assert any("Se pisa con Reddit" in w.value for w in at.warning)


def test_crear_sin_servicio_no_se_manda(pagina, api):
    at = _crear(pagina(), "")
    assert "El nombre del servicio es obligatorio." in [e.value for e in at.error]
    assert api.de("POST", "/scheduler/jobs") == []


def test_crear_sin_redes_activas_no_se_manda(pagina, api):
    at = _crear(pagina(redes=[REDES[1]]))
    assert "No hay una red social disponible para asignar." in [e.value for e in at.error]
    assert api.de("POST", "/scheduler/jobs") == []


def test_el_rechazo_al_crear_se_muestra(pagina, api):
    api.responder("POST", "/scheduler/jobs", {"detail": "Ventana inválida"}, 422)
    at = _crear(pagina())
    assert "Error 422: Ventana inválida" in [e.value for e in at.error]


def test_sin_el_catalogo_de_redes_se_carga_el_id_a_mano(pagina, api):
    api.responder("GET", "/social-media", {"detail": "no está"}, 500)
    at = pagina()
    at.number_input[0].set_value(9)
    _crear(at)
    assert api.de("POST", "/scheduler/jobs")[0]["id_sm"] == 9
    assert any("usando ingreso manual" in c.value for c in at.caption)


# ── La ventana del corpus ────────────────────────────────────────────────────

def test_con_foros_pendientes_no_se_puede_avanzar(pagina):
    at = pagina(config=_config(pendientes=3))
    assert at.button(key="corpus_btn").disabled
    assert any("Faltan **3** foros para cerrar 2026" in i.value for i in at.info)
    assert {m.label: m.value for m in at.metric}["Foros cubiertos"] == "7 / 10"


def test_con_el_anio_cerrado_se_avanza(pagina, api):
    api.responder("PUT", "/collection/config/anio", {"mensaje": "Ventana movida a 2027"})
    at = pagina(config=_config(pendientes=0))
    assert any("**2026 está cerrado.**" in s.value for s in at.success)
    assert at.button(key="corpus_btn").label == "Avanzar a 2027"
    at.button(key="corpus_btn").click().run()
    assert api.de("PUT", "/collection/config/anio") == [{"anio": 2027}]
    at.run()
    assert not at.exception


def test_el_mensaje_de_mover_la_ventana_sobrevive_al_refresco(pagina, api):
    api.responder("PUT", "/collection/config/anio", {"mensaje": "Ventana movida a 2027"})
    at = pagina(config=_config(pendientes=0))
    at.button(key="corpus_btn").click().run()
    assert "Ventana movida a 2027" in [s.value for s in at.success]


def test_el_rechazo_al_avanzar_se_muestra(pagina, api):
    api.responder("PUT", "/collection/config/anio", {"detail": "Quedan foros"}, 409)
    at = pagina(config=_config(pendientes=0))
    at.button(key="corpus_btn").click().run()
    assert "Error 409: Quedan foros" in [e.value for e in at.error]


def test_si_la_configuracion_no_carga_se_muestra_el_error(pagina, api):
    api.responder("GET", "/collection/config", {"detail": "se rompió"}, 500)
    assert "Error 500: se rompió" in [e.value for e in pagina().error]


def _abrir_cambio_de_anio(pagina, destino, anio=2023):
    at = pagina(config=_config(anio=anio))
    at.number_input(key="anio_manual").set_value(destino)
    at.button(key="anio_manual_btn").click().run()
    return at


@pytest.mark.parametrize("destino, aviso", [
    (2024, "Es el avance normal"),
    (2023, "Volvés a recorrer el año en curso."),
    (2025, "2024 queda sin recolectar"),
    (2026, "2024 a 2025 quedan sin recolectar"),
    (2020, "Volvés a un año ya cerrado."),
])
def test_cambiar_el_anio_a_mano_explica_que_implica(pagina, destino, aviso):
    at = _abrir_cambio_de_anio(pagina, destino)
    assert aviso in " ".join(str(w.value) for w in [*at.warning, *at.info])
    assert any("marcas de completitud" in c.value for c in at.caption)


def test_bajar_del_piso_lo_avisa(pagina):
    at = _abrir_cambio_de_anio(pagina, 2010)
    assert any("baja de **2019** a **2010**" in i.value for i in at.info)


def test_mover_la_ventana_a_mano_exige_tildar_y_fuerza(pagina, api):
    api.responder("PUT", "/collection/config/anio", {"mensaje": "Volvimos a 2020"})
    at = _abrir_cambio_de_anio(pagina, 2020)
    assert boton(at, "Mover la ventana").disabled
    _en_dialogo(at, "anio_manual_btn", "Mover la ventana", "anio_entendido")
    assert api.de("PUT", "/collection/config/anio") == [{"anio": 2020, "forzar": True}]
    assert "Volvimos a 2020" in [s.value for s in at.success]


def test_el_rechazo_al_mover_a_mano_se_muestra(pagina, api):
    api.responder("PUT", "/collection/config/anio", {"detail": "No se puede"}, 409)
    at = _abrir_cambio_de_anio(pagina, 2020)
    _en_dialogo(at, "anio_manual_btn", "Mover la ventana", "anio_entendido")
    assert "Error 409: No se puede" in [e.value for e in at.error]


def test_cancelar_el_cambio_de_anio_no_manda_nada(pagina, api):
    at = _abrir_cambio_de_anio(pagina, 2020)
    _en_dialogo(at, "anio_manual_btn", "Cancelar")
    assert api.escrituras == []


def test_el_anio_a_mano_no_puede_ser_futuro(pagina):
    assert pagina().number_input(key="anio_manual").max == datetime.now().year


# ── Redes ────────────────────────────────────────────────────────────────────

def test_retirar_una_red_pide_confirmacion(pagina, api, orden_de_dibujo):
    api.responder("PATCH", "/social-media/3", {"mensaje": "Listo"})
    at = pagina()
    assert at.button(key="red_3").label == "Retirar"
    at.button(key="red_3").click().run()
    assert any("Sus mensajes **no se borran**" in i.value for i in at.info)
    assert api.escrituras == []                         # abrir el diálogo no retira

    _en_dialogo(at, "red_3", "Retirar")
    assert api.de("PATCH", "/social-media/3") == [{"enabled_sm": False}]
    assert orden_de_dibujo[-2:] == ["rerun", "success: Listo"]   # antes del rerun no se vería


def test_cancelar_el_retiro_no_manda_nada(pagina, api):
    at = pagina()
    at.button(key="red_3").click().run()
    _en_dialogo(at, "red_3", "Cancelar")
    assert api.escrituras == []


def test_reactivar_una_red_no_pide_confirmacion(pagina, api, orden_de_dibujo):
    api.responder("PATCH", "/social-media/4", {"mensaje": "Listo"})
    at = pagina()
    assert at.button(key="red_4").label == "Reactivar"
    at.button(key="red_4").click().run()
    assert api.de("PATCH", "/social-media/4") == [{"enabled_sm": True}]
    assert orden_de_dibujo[-2:] == ["rerun", "success: Listo"]


def test_el_rechazo_al_retirar_una_red_se_muestra(pagina, api):
    api.responder("PATCH", "/social-media/3", {"detail": "No se puede"}, 409)
    at = pagina()
    at.button(key="red_3").click().run()
    _en_dialogo(at, "red_3", "Retirar")
    assert "Error 409: No se puede" in [e.value for e in at.error]


# ── Foros ────────────────────────────────────────────────────────────────────

def test_agregar_un_foro_manda_el_identificador_recortado(pagina, api, orden_de_dibujo):
    api.responder("POST", "/collection/foros", {"mensaje": "Foro agregado"}, 201)
    at = pagina()
    at.selectbox(key="foro_red").set_value(REDES[1])
    _sin_clave(at, "text_input", "Identificador en la fuente").set_value("  tibsonm ")
    boton(at, "Agregar").click().run()
    assert api.de("POST", "/collection/foros") == [{"id_sm": 4, "external_id_f": "tibsonm"}]
    assert orden_de_dibujo[-2:] == ["rerun", "success: Foro agregado"]   # antes del rerun no se vería


def test_agregar_un_foro_sin_identificador_no_se_manda(pagina, api):
    at = pagina()
    boton(at, "Agregar").click().run()
    assert "Falta el identificador." in [e.value for e in at.error]
    assert api.de("POST", "/collection/foros") == []


def test_el_rechazo_al_agregar_un_foro_se_muestra(pagina, api):
    api.responder("POST", "/collection/foros", {"detail": "Ya existe"}, 409)
    at = pagina()
    _sin_clave(at, "text_input", "Identificador en la fuente").set_value("x")
    boton(at, "Agregar").click().run()
    assert "Error 409: Ya existe" in [e.value for e in at.error]


def test_un_foro_sin_identificador_avisa_y_se_corrige_ahi_mismo(pagina, api):
    at = pagina(foros=[_foro(estado="sin_identificador", external=None, hilos=0)])
    assert any("**1 foro(s) sin identificador.**" in w.value for w in at.warning)
    api.despues_de("PATCH", "/collection/foros/11", lambda: api.responder("GET", "/collection/foros", [_foro()]))
    at.text_input(key="id_11").set_value("  nuevo ").run()
    assert api.de("PATCH", "/collection/foros/11") == [{"external_id_f": "nuevo"}]


def test_el_rechazo_al_corregir_el_identificador_se_muestra(pagina, api):
    api.responder("PATCH", "/collection/foros/11", {"detail": "Repetido"}, 409)
    at = pagina(foros=[_foro(estado="sin_identificador", external=None, hilos=0)])
    at.text_input(key="id_11").set_value("nuevo").run()
    assert "Error 409: Repetido" in [e.value for e in at.error]


def test_solo_se_elimina_un_foro_sin_publicaciones(pagina, api):
    at = pagina(foros=[_foro(11, hilos=0), _foro(12, hilos=1500, estado="pendiente")])
    claves = [b.key for b in at.button]
    assert "del_11" in claves and "del_12" not in claves
    pantalla = textos(at)
    assert "1.500 publicaciones" in pantalla and "no se elimina" in pantalla

    at.button(key="del_11").click().run()
    assert ("DELETE", "/collection/foros/11", None) in api.escrituras


def test_el_rechazo_al_eliminar_un_foro_se_muestra(pagina, api):
    api.responder("DELETE", "/collection/foros/11", {"detail": "Tiene datos"}, 409)
    at = pagina(foros=[_foro(hilos=0)])
    at.button(key="del_11").click().run()
    assert "Error 409: Tiene datos" in [e.value for e in at.error]


def test_sin_foros_lo_dice(pagina):
    assert "Todavía no hay foros cargados." in [i.value for i in pagina().info]


def test_si_los_foros_no_cargan_se_muestra_el_error(pagina, api):
    api.responder("GET", "/collection/foros", {"detail": "se rompió"}, 500)
    assert "Error 500: se rompió" in [e.value for e in pagina().error]
