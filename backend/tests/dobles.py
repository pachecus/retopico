"""Dobles de prueba para los modelos pesados: un encoder de embeddings y un LLM
que no bajan nada de HuggingFace ni le hablan a Gemini.

El corpus de prueba tiene dos temas que no comparten palabras (fútbol y clima),
así que un encoder de bolsa de palabras ya los separa y el LLM falso puede
decidir el tema de cada mensaje contando palabras.
"""

import hashlib
import json
import re

import numpy as np

FUTBOL = "gol partido cuadro hinchada clásico estadio jugador técnico".split()
CLIMA = "lluvia frío invierno paraguas temporal viento nube pronóstico".split()

TOPICOS = {
    "Fútbol": {"name": "Fútbol", "description": "Partidos y cuadros", "keywords": ["gol", "partido"]},
    "Clima": {"name": "Clima", "description": "El tiempo", "keywords": ["lluvia", "frío"]},
}


def corpus(n=40, palabras=5, semilla=0):
    """`n` mensajes, uno de cada tema alternados (pares fútbol, impares clima)."""
    rng = np.random.default_rng(semilla)
    return [" ".join(rng.choice(FUTBOL if i % 2 == 0 else CLIMA, palabras, replace=False))
            for i in range(n)]


def tema(texto):
    """El tema de un mensaje, por mayoría de palabras. None si no tiene ninguna."""
    palabras = texto.lower().split()
    futbol = sum(p in FUTBOL for p in palabras)
    clima = sum(p in CLIMA for p in palabras)
    if not futbol and not clima:
        return None
    return "Fútbol" if futbol >= clima else "Clima"


# ── Embeddings ───────────────────────────────────────────────────────────────

class EncoderFalso:
    """Cumple `embeddings.Encoder`: cada palabra suma un vector fijo (sacado de un
    hash) y el resultado se normaliza. Cuenta cuántos textos embebió."""

    def __init__(self, nombre="falso/encoder", dim=16, falla_despues_de=None):
        self.nombre = nombre
        self.dim = dim
        self.embebidos = 0
        self.falla_despues_de = falla_despues_de

    @staticmethod
    def _vector(palabra, dim):
        semilla = int(hashlib.sha256(palabra.encode("utf-8")).hexdigest()[:8], 16)
        return np.random.default_rng(semilla).normal(size=dim)

    def encode(self, textos):
        if self.falla_despues_de is not None and self.embebidos >= self.falla_despues_de:
            raise KeyboardInterrupt  # como un corte del nodo a mitad del cálculo
        filas = []
        for texto in textos:
            v = sum((self._vector(p, self.dim) for p in texto.lower().split()), np.zeros(self.dim))
            norma = np.linalg.norm(v)
            filas.append(v / norma if norma else v)
        self.embebidos += len(textos)
        return np.asarray(filas, dtype=np.float32)

    def describir(self):
        return {"nombre": self.nombre, "dim": self.dim, "normalizar": True, "max_seq_length": None}


# ── LLM ──────────────────────────────────────────────────────────────────────

_MENSAJE = re.compile(r"^\[(\d+)\] (.*)$", re.MULTILINE)
_TOPICO_LISTADO = re.compile(r"^(\d+)\. ([^:\n]+):", re.MULTILINE)
_FASE = re.compile(r"FASE=(\w+)")


class LLMFalso:
    """Responde cada fase de cada estrategia como lo haría un LLM obediente.

    La fase la lee de la marca `FASE=<nombre>` que `prompt_de` pone en cada
    consigna; los mensajes y los tópicos, de cómo los formatea `LLMTopicModel`.
    Guarda cada pedido en `pedidos` y puede responder basura a propósito.
    """

    def __init__(self, *args, respuestas_rotas=0, **kwargs):
        self.pedidos = []
        self.respuestas_rotas = respuestas_rotas
        self.cargado = False

    def load(self):
        self.cargado = True

    def __call__(self, prompt, examples, max_new_tokens=None):
        self.pedidos.append(prompt)
        if self.respuestas_rotas:
            self.respuestas_rotas -= 1
            return "Perdón, no entendí la consigna."
        fase = _FASE.search(prompt).group(1)
        mensajes = {int(n): texto for n, texto in _MENSAJE.findall(prompt)}
        temas = {n: tema(t) for n, t in mensajes.items()}
        presentes = [TOPICOS[t] for t in TOPICOS if t in temas.values()]
        listados = {nombre.strip(): int(n) for n, nombre in _TOPICO_LISTADO.findall(prompt)}

        if fase == "descubrimiento":
            respuesta = {"topics": presentes}
        elif fase in ("consolidacion", "agrupacion"):
            respuesta = {"topics": [{**t, "etiquetas": [t["name"].lower()]} for t in TOPICOS.values()]}
        elif fase == "refinamiento":
            respuesta = {"topics": [{**t, "reemplaza": [t["name"]]} for t in TOPICOS.values()]}
        elif fase == "descubrir_y_asignar":
            respuesta = {"topics": presentes,
                         "asignaciones": {str(n): t or "Otros" for n, t in temas.items()}}
        elif fase == "asignacion":
            respuesta = {"asignaciones": {str(n): listados.get(t, 0) for n, t in temas.items()}}
        elif fase == "etiquetado":
            respuesta = {"etiquetas": {str(n): (t or "nada").lower() for n, t in temas.items()}}
        elif fase == "nombrar":
            mayoria = max(set(temas.values()), key=list(temas.values()).count)
            respuesta = {"topics": [TOPICOS[mayoria]]}
        else:
            raise AssertionError(f"fase desconocida: {fase}")
        # Como un modelo chico: el JSON envuelto en un bloque de código.
        return "```json\n" + json.dumps(respuesta, ensure_ascii=False) + "\n```"


def prompt_de(estrategia):
    """Un prompt mínimo (sin ejemplos) que cumple el contrato de `estrategia`."""
    from lib.prompts_llm import ESTRATEGIAS

    fases = {}
    for fase, variables in ESTRATEGIAS[estrategia].items():
        if fase == "temas":  # lista_fija: la consigna es la lista, sin variables
            consigna = "Fútbol: partidos y cuadros\nClima: el tiempo"
        else:
            consigna = f"FASE={fase}\n" + "\n".join(f"{v}:\n{{{v}}}" for v in variables)
        fases[fase] = {"consigna": consigna, "ejemplos": []}
    return {"nombre": f"Prueba {estrategia}", "estrategia": estrategia, "fases": fases}
