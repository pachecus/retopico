"""Pasos de preprocesamiento y el pipeline que los encadena.

Son funciones puras `(text, params) -> str`, así que no necesitan base. Los
casos salen de lo que promete el docstring de cada paso.
"""

from pathlib import Path

import pytest

from lib.preprocessing import pipeline
from lib.preprocessing.steps import available, get

HARDWARE = Path(__file__).resolve().parents[2] / "lib" / "preprocessing" / "hardware"

# hardware/ no se versiona: sin esos archivos, los pasos que los leen no se prueban.
requiere_hardware = pytest.mark.skipif(
    not (HARDWARE / "spanish.txt").is_file(),
    reason="falta lib/preprocessing/hardware/ (no se versiona)",
)


def paso(clave, texto, **params):
    return get(clave)(texto, {"modulo": clave, **params})


# ── Registro ─────────────────────────────────────────────────────────────────

def test_registro_tiene_todos_los_pasos():
    assert set(available()) >= {
        "identity", "clean_noise", "delete_stopwords", "dictionary_filter",
        "expand_slang", "lemmatize", "normalize_orthography", "normalize_repetitions",
    }


def test_modulo_inexistente_da_error_claro():
    with pytest.raises(KeyError, match="no_existe"):
        get("no_existe")


def test_no_se_puede_registrar_dos_veces_la_misma_clave():
    from lib.preprocessing.steps import step

    with pytest.raises(ValueError, match="identity"):
        step("identity")(lambda texto, params: texto)


# ── identity y dictionary_filter ─────────────────────────────────────────────

@pytest.mark.parametrize("clave", ["identity", "dictionary_filter"])
def test_pasos_identidad_no_cambian_el_texto(clave):
    texto = "  Hola, ¿qué tal? 😀 https://x.com  "
    assert paso(clave, texto) == texto


# ── clean_noise ──────────────────────────────────────────────────────────────

def test_clean_noise_por_defecto_saca_urls_menciones_puntuacion_y_emojis():
    texto = "Hola @juan!!! Mirá https://ejemplo.com/a?b=1 😀 ¿viste?"
    assert paso("clean_noise", texto) == "Hola Mirá viste"


def test_clean_noise_sin_params_no_toca_fechas_ni_digitos():
    assert paso("clean_noise", "el 20/09/2026 fueron 300") == "el 20 09 2026 fueron 300"


def test_clean_noise_protege_fechas_y_horas():
    texto = "Nos vemos el 20/09/2026 a las 14:30."
    resultado = paso("clean_noise", texto, fecha_hora="proteger")
    assert resultado == "Nos vemos el 20/09/2026 a las 14:30"


def test_clean_noise_etiqueta_fechas_horas_y_numeros():
    texto = "El 20 de setiembre a las 9am vinieron 300 personas"
    resultado = paso("clean_noise", texto, fecha_hora="etiquetar", digitos="etiquetar")
    assert resultado == "El etq_fecha a las etq_hora vinieron etq_num personas"


def test_clean_noise_las_etiquetas_sobreviven_a_las_minusculas():
    resultado = paso("clean_noise", "FECHA 2026-09-20", fecha_hora="etiquetar", minusculas=True)
    assert resultado == "fecha etq_fecha"


def test_clean_noise_dos_de_ellos_no_es_una_fecha():
    assert paso("clean_noise", "2 de ellos", fecha_hora="etiquetar") == "2 de ellos"


def test_clean_noise_borra_digitos():
    assert paso("clean_noise", "covid19 y 3,5 millones", digitos="borrar") == "covid y millones"


def test_clean_noise_segmenta_hashtags_en_camelcase():
    resultado = paso("clean_noise", "#TodoEstaBien #ONUMujeres", hashtags_libreria="camelcase")
    assert resultado == "Todo Esta Bien ONU Mujeres"


def test_clean_noise_hashtag_en_minusculas_queda_entero_con_camelcase():
    assert paso("clean_noise", "#todoestabien", hashtags_libreria="camelcase") == "todoestabien"


def test_clean_noise_emoji_como_token():
    resultado = paso("clean_noise", "genial 😀", emoji_accion="etiquetar", emoji_formato="token")
    tokens = resultado.split()
    assert tokens[0] == "genial"
    assert len(tokens) == 2 and tokens[1].startswith("emoji_")


def test_clean_noise_emoji_como_texto_deja_palabras_sueltas():
    resultado = paso("clean_noise", "genial 😀", emoji_accion="etiquetar", emoji_formato="texto")
    assert resultado.startswith("genial ")
    assert "_" not in resultado and len(resultado.split()) > 1


def test_clean_noise_conserva_urls_y_menciones_si_se_pide():
    texto = "Leé https://sitio.com/2026/09/20 @Juan_Perez"
    resultado = paso("clean_noise", texto, quitar_urls=False, quitar_menciones=False,
                     digitos="etiquetar", minusculas=True)
    assert resultado == "leé https://sitio.com/2026/09/20 @Juan_Perez"


def test_clean_noise_quitar_simbolos_decodifica_html_y_arregla_tildes():
    texto = "Tom &amp; Jerry: m´ás oposici´on • 20°"
    resultado = paso("clean_noise", texto, quitar_simbolos=True)
    assert resultado == "Tom Jerry más oposicion 20"


def test_clean_noise_no_rompe_parametros_de_url_parecidos_a_entidades():
    texto = "ver ?a=1&region=uy"
    resultado = paso("clean_noise", texto, quitar_simbolos=True)
    assert "region" in resultado


@pytest.mark.parametrize("params", [
    {"fecha_hora": "tachar"},
    {"digitos": True},
    {"emoji_accion": None},
    {"emoji_libreria": "otra"},
    {"hashtags_libreria": "spacy"},
])
def test_clean_noise_rechaza_opciones_invalidas_aunque_el_texto_no_las_use(params):
    with pytest.raises(ValueError, match="clean_noise"):
        paso("clean_noise", "texto sin nada raro", **params)


# ── normalize_repetitions ────────────────────────────────────────────────────

def test_repeticiones_colapsa_letras_estiradas():
    assert paso("normalize_repetitions", "noooo holaaa NOOoo") == "no hola NO"


def test_repeticiones_no_toca_letras_dobles_numeros_ni_romanos():
    texto = "llegar leer acción 1000000 siglo xviii"
    assert paso("normalize_repetitions", texto) == texto


@pytest.mark.parametrize("risa", ["jajaja", "jaaaja", "ajajaja", "jeje", "jaj", "haha",
                                  "xd", "xdxd", "jsjs", "lol", "JAJAJA"])
def test_repeticiones_unifica_risas(risa):
    assert paso("normalize_repetitions", f"que {risa} bueno", risas="unificar") == "que jaja bueno"


@pytest.mark.parametrize("palabra", ["hijo", "caja", "ojo", "jefe", "joya"])
def test_repeticiones_no_confunde_palabras_con_risas(palabra):
    assert paso("normalize_repetitions", palabra, risas="borrar") == palabra


def test_repeticiones_borra_risas_y_colapsa_espacios():
    assert paso("normalize_repetitions", "dale jajaja xd nos vemos", risas="borrar") == "dale nos vemos"


def test_repeticiones_no_toca_etiquetas():
    assert paso("normalize_repetitions", "etq_fechaaa", risas="borrar") == "etq_fechaaa"


def test_repeticiones_rechaza_opcion_invalida():
    with pytest.raises(ValueError, match="risas"):
        paso("normalize_repetitions", "jaja", risas="reir")


# ── delete_stopwords y expand_slang ──────────────────────────────────────────

@requiere_hardware
def test_stopwords_saca_palabras_vacias_sin_importar_mayusculas():
    assert paso("delete_stopwords", "El perro, el gato y LA casa", archivo="spanish.txt") == "perro, gato casa"


@requiere_hardware
def test_stopwords_no_acepta_rutas():
    # Sólo se usa el nombre del archivo: el ../ se descarta y lee hardware/spanish.txt.
    assert paso("delete_stopwords", "el perro", archivo="../../spanish.txt") == "perro"


def test_stopwords_sin_archivo_da_error():
    with pytest.raises(ValueError, match="archivo"):
        paso("delete_stopwords", "el perro")


@requiere_hardware
def test_stopwords_archivo_inexistente_lista_los_disponibles():
    with pytest.raises(FileNotFoundError, match="spanish.txt"):
        paso("delete_stopwords", "el perro", archivo="klingon.txt")


@requiere_hardware
def test_slang_expande_y_respeta_mayusculas():
    assert paso("expand_slang", "xq no", archivo="jergas_es.csv") == "porque no"
    assert paso("expand_slang", "Xq no", archivo="jergas_es.csv") == "Porque no"
    assert paso("expand_slang", "XQ no", archivo="jergas_es.csv") == "PORQUE no"


@requiere_hardware
def test_slang_no_cambia_espacios_ni_lo_que_no_conoce():
    texto = "hola,\n  qe   tal"
    assert paso("expand_slang", texto, archivo="jergas_es.csv") == "hola,\n  que   tal"


def test_slang_sin_archivo_da_error():
    with pytest.raises(ValueError, match="archivo"):
        paso("expand_slang", "xq")


# ── lemmatize y normalize_orthography ────────────────────────────────────────

def test_lemmatize_con_simplemma():
    assert paso("lemmatize", "los perros corrían", libreria="simplemma") == "el perro correr"


def test_lemmatize_no_toca_etiquetas():
    assert paso("lemmatize", "perros etq_fecha", libreria="simplemma") == "perro etq_fecha"


@pytest.mark.parametrize("libreria", [None, "spacy", "stanza"])
def test_lemmatize_rechaza_librerias_que_no_estan(libreria):
    with pytest.raises(ValueError, match="simplemma"):
        paso("lemmatize", "perros", libreria=libreria)


def test_ortografia_corrige_y_respeta_mayusculas():
    resultado = paso("normalize_orthography", "Perrro y TRABAJJO", libreria="spellchecker", distancia=1)
    assert resultado == "Perro y TRABAJO"


def test_ortografia_no_toca_numeros_ni_etiquetas():
    texto = "2026 etq_num"
    assert paso("normalize_orthography", texto, libreria="spellchecker", distancia=1) == texto


def test_ortografia_rechaza_distancia_invalida():
    with pytest.raises(ValueError, match="distancia"):
        paso("normalize_orthography", "hola", libreria="spellchecker", distancia=3)


def test_ortografia_rechaza_libreria_desconocida():
    with pytest.raises(ValueError, match="libreria"):
        paso("normalize_orthography", "hola", libreria="hunspell")


# ── pipeline ─────────────────────────────────────────────────────────────────

def test_pipeline_vacio_es_la_identidad():
    assert pipeline.apply("Hola!!", []) == "Hola!!"


def test_pipeline_encadena_en_orden():
    pasos = [
        ("clean_noise", {"minusculas": True}),
        ("normalize_repetitions", {"risas": "unificar"}),
    ]
    assert pipeline.apply("JAJAJA buenísimooo!!!", pasos) == "jaja buenísimo"


def test_pipeline_desde_filas_de_la_base():
    class Fila:
        def __init__(self, id_p, name_p, params_p):
            self.id_p, self.name_p, self.params_p = id_p, name_p, params_p

    filas = [Fila(1, "Limpieza", {"modulo": "clean_noise", "minusculas": True})]
    assert pipeline.from_db_steps(filas) == [("clean_noise", {"modulo": "clean_noise", "minusculas": True})]

    with pytest.raises(ValueError, match="id_p=2"):
        pipeline.from_db_steps([Fila(2, "Sin módulo", {})])


def test_pipeline_desde_archivo_valida_antes_de_devolver():
    config = {"pipeline": {"name": "p", "steps": [{"modulo": "identity"}, {"modulo": "clean_noise"}]}}
    assert [clave for clave, _ in pipeline.from_file_steps(config)] == ["identity", "clean_noise"]

    malos = [
        [],
        {"pipeline": None},
        {"pipeline": {"steps": []}},
        {"pipeline": {"steps": [{"sin": "modulo"}]}},
        {"pipeline": {"steps": [{"modulo": "no_existe"}]}},
    ]
    for config in malos:
        with pytest.raises(ValueError):
            pipeline.from_file_steps(config)
