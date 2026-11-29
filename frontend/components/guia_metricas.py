"""
Componente: los textos de la guía de métricas de la página de Tópicos.

Qué mide cada método de `lib/evaluation`, cómo se calcula y cómo se lee. Sólo
datos, sin Streamlit ni API, igual que `sankey.py`: la página los dibuja.

El contenedor del frontend no tiene el código de `lib/evaluation`, así que
esto repite lo que dicen su README y los docstrings de `methods/`. Si un
método cambia, se actualiza en los dos lados.
"""

# Cómo se leen juntas: va arriba de todo.
INTRO = """
Ningún número tiene un umbral absoluto de «bueno»: sirven para **comparar runs
sobre el mismo corpus** (otro K, otro pipeline, otro modelo), no para aprobar o
descartar uno solo. Las de calidad miran las **top 10 palabras** de cada tópico,
con las frases separadas en palabras sueltas («frente amplio» cuenta dos).

Se leen de a pares, porque cada una se puede inflar sola:

- **Coherencia con diversidad o similitud.** Un modelo puede sacar buena
  coherencia repitiendo las mismas palabras en todos los tópicos.
- **Coherencia con concentración ajustada.** La coherencia mira las palabras del
  tópico; la concentración ajustada, si esas palabras se concentran en los mensajes
  asignados y no en los de otros tópicos. Un tópico puede tener palabras con
  sentido y juntar mensajes que no las usan: por eso la concentración se lee además con
  la cobertura cero.
"""

# Campo de cada entrada → título con el que se muestra, en este orden.
FIELDS = {
    "measures": "Qué mide",
    "how": "Cómo se calcula",
    "scale": "Escala",
    "read": "Cómo leerla",
    "limits": "Límites",
    "reference": "Referencia",
}

# Grupo → métodos (`name_em`), en el orden en que se muestran.
GROUPS = {
    "Palabras de los tópicos: ¿tienen sentido y se distinguen entre sí?": [
        "coherence_npmi", "coherence_cv", "coherence_npmi_weighted",
        "topic_diversity", "topic_similarity",
    ],
    "Asignación de mensajes: ¿los mensajes usan las palabras de su tópico?": [
        "assignment_coverage",
    ],
    "Descriptivas": ["source_flow"],
    # No son métricas: ubican los tópicos para el mapa de Comparar runs.
    "Ubicación de los tópicos: ¿dónde cae cada tema respecto de los de otros runs?": [
        "topic_embedding_minilm", "topic_embedding_mpnet",
    ],
}

# `name_em` → entrada, con un título y los campos de `FIELDS`.
GUIDE = {
    "coherence_npmi": {
        "title": "Coherencia NPMI",
        "measures": "Si las palabras top de cada tópico aparecen juntas en los mensajes del run. "
                    "Mide la calidad de los tópicos, no de la asignación de mensajes.",
        "how": "Promedio de la NPMI entre todos los pares de las top 10 palabras del tópico. La "
               "calcula gensim sobre los mismos textos limpios que vio el modelo (coherencia "
               "intrínseca), contando co-ocurrencias en ventanas de 10 palabras; un mensaje más "
               "corto cuenta entero. El valor global es el promedio simple entre tópicos: uno de "
               "40 mensajes pesa lo mismo que uno de 10.000.",
        "scale": "De -1 (nunca aparecen juntas) a 1 (siempre juntas); 0 es lo que daría el azar. "
                 "Más es mejor.",
        "read": "Es la recomendada para comparar runs. Con mensajes cortos los valores suelen ser "
                "bajos y cercanos a 0: importa la diferencia entre runs y qué tópicos quedan por "
                "debajo de 0, más que el número suelto.",
        "limits": "Las palabras que no están en el vocabulario de los textos se descartan (quedan "
                  "listadas en el detalle) y un tópico con menos de dos palabras no se evalúa. El "
                  "grupo de mensajes sin tópico (el -1 de BERTopic) se mide pero no entra en el "
                  "valor global. Se puede inflar repitiendo las mismas palabras en todos los "
                  "tópicos: leela con la diversidad.",
        "reference": "Bouma (2009), «Normalized (Pointwise) Mutual Information in Collocation "
                     "Extraction»; Aletras y Stevenson (2013), «Evaluating Topic Coherence Using "
                     "Distributional Semantics».",
    },
    "coherence_cv": {
        "title": "Coherencia C_V",
        "measures": "Lo mismo que la NPMI, con otra medida de coherencia. Sirve para contrastar.",
        "how": "La C_V de gensim: compara cada palabra del tópico contra el conjunto de las demás, "
               "con vectores de NPMI y similitud coseno, sobre ventanas de 110 palabras.",
        "scale": "De 0 a 1. Más es mejor.",
        "read": "Es la que mejor correlacionó con el juicio humano en el trabajo que la propone. "
                "Si NPMI y C_V ordenan los runs igual, la conclusión es más firme; si no, conviene "
                "mirar los tópicos uno por uno.",
        "limits": "Más lenta y menos fácil de interpretar que la NPMI: no tiene un valor que "
                  "marque el azar.",
        "reference": "Röder, Both y Hinneburg (2015), «Exploring the Space of Topic Coherence "
                     "Measures».",
    },
    "coherence_npmi_weighted": {
        "title": "Coherencia NPMI ponderada",
        "measures": "La coherencia NPMI, pero dándole más importancia a las palabras que más "
                    "definen al tópico.",
        "how": "La NPMI de cada par de palabras pesa según el producto de los pesos de las dos en "
               "el tópico. Guarda también el promedio sin pesos sobre los mismos tópicos "
               "(`unweighted`), para ver cuánto cambia.",
        "scale": "De -1 a 1; 0 es lo que daría el azar. Más es mejor.",
        "read": "En la NPMI común la décima palabra cuenta igual que la primera. Si la ponderada "
                "da más alta que la común, las palabras principales del tópico son coherentes y el "
                "ruido está en la cola; si da más baja, al revés.",
        "limits": "Saltea el tópico de mensajes sin tópico (el -1 de BERTopic) y los que no tienen "
                  "pesos, así que su promedio sin pesos puede no coincidir con el de "
                  "`coherence_npmi`. Los pesos son lo que da cada modelo (P(w|z) en BTM, c-TF-IDF "
                  "en BERTopic): no se comparan entre modelos.",
        "reference": "Variante propia del proyecto sobre la NPMI.",
    },
    "topic_diversity": {
        "title": "Diversidad de tópicos",
        "measures": "Qué proporción de las palabras top son distintas entre todos los tópicos del "
                    "run. Dice si los tópicos se pisan.",
        "how": "Palabras únicas entre las top 10 de todos los tópicos, sobre el total de palabras "
               "consideradas (K × 10). Por tópico deja cuántas palabras son propias y cuáles "
               "comparte con otros.",
        "scale": "De 1/K (todos los tópicos son iguales) a 1 (ningún tópico comparte palabras con "
                 "otro). Más es mejor.",
        "read": "Baja = los tópicos comparten vocabulario. Es barata (sólo necesita las palabras) "
                "y sirve para comparar el mismo modelo con dos pipelines distintos.",
        "limits": "Cuenta palabras repetidas, no cuánto pesan: compartir la primera palabra vale "
                  "lo mismo que compartir la décima. Para eso está `topic_similarity`. El grupo de "
                  "mensajes sin tópico no entra en la cuenta.",
        "reference": "Dieng, Ruiz y Blei (2020), «Topic Modeling in Embedding Spaces».",
    },
    "topic_similarity": {
        "title": "Similitud entre tópicos",
        "measures": "Cuánto se parecen dos tópicos mirando sus palabras y el peso que cada una "
                    "tiene en ellos. Es la versión con pesos de la diversidad: dice qué tópicos se "
                    "pisan entre sí y cuánto.",
        "how": "Cada tópico es un vector con el peso de sus top 10 palabras, y la similitud de un "
               "par es el coseno entre los dos vectores. El valor global es el promedio de todos "
               "los pares; por tópico, el coseno con el que más se le parece.",
        "scale": "De 0 (no comparten ninguna palabra) a 1 (las mismas palabras con los mismos "
                 "pesos relativos). Menos es mejor.",
        "read": "El promedio global se diluye con muchos tópicos: para ver si hay tópicos "
                "repetidos mirá la similitud con el más parecido y los pares de la pestaña "
                "Tópicos. Sirve para comparar runs del mismo modelo más que modelos entre sí, "
                "porque cada modelo lleva palabras distintas al top.",
        "limits": "Sólo ve las top 10 palabras guardadas: dos tópicos que se parecen en el resto "
                  "de la distribución dan 0. Saltea el tópico de mensajes sin tópico y los que no "
                  "tienen pesos.",
        "reference": "Medida propia del proyecto: similitud coseno sobre los pesos de cada modelo.",
    },
    "assignment_coverage": {
        "title": "Cobertura de la asignación (concentración)",
        "measures": "Si los mensajes asignados a un tópico usan sus palabras top más de lo que lo "
                    "haría un mensaje cualquiera. Mide la asignación, no los tópicos.",
        "how": "La cobertura de un mensaje es la fracción de sus palabras distintas que está entre "
               "las top 10 de su tópico. Se compara contra la base: la cobertura que tendría ese "
               "tópico con mensajes elegidos al azar. La concentración es cobertura / base. Su techo es "
               "mensajes del run / mensajes del tópico (la concentración de un tópico cuyas palabras sólo "
               "aparecen en sus mensajes), y la **concentración ajustada** es (concentración − 1) / "
               "(techo − 1). El global es la ajustada de cada tópico pesada por sus mensajes.",
        "scale": "Concentración ajustada: 1 es el techo y 0 el azar. Negativo es peor que el azar, y "
                 "no tiene piso en -1: un tópico grande puede bajar mucho más (con el 90 % de los "
                 "mensajes, hasta -9), uno chico apenas baja de 0. Más es mejor. La concentración "
                 "sin ajustar va de 0 en adelante, con 1 = azar.",
        "read": "Se mira la ajustada: la concentración sin ajustar crece cuanto más chico es "
                "el tópico (uno con el "
                "0,1 % de los mensajes puede llegar a 1000) y no se compara entre tópicos ni entre "
                "runs con tamaños distintos. La ajustada mide cuánto se concentran sus palabras, "
                "**no cuánto se usan**: un tópico puede "
                "dar alto aunque pocos de sus mensajes usen sus palabras, si casi nadie más las "
                "usa. Por eso va junto con la **cobertura cero** (mensajes que no usan ninguna de "
                "sus palabras top). Trae además **mejor en otro** (mensajes que las palabras de "
                "otro tópico cubrirían mejor, candidatos a estar mal asignados). Los **outliers** "
                "no entran en el global ni en el uso, así que un modelo los puede mejorar "
                "mandándoles los mensajes difíciles: hay que mirar cuántos quedaron ahí y el uso "
                "con outliers, que muestra la tarjeta del resumen.",
        "limits": "Es una medida sobre las mismas palabras del modelo, no un juicio externo: dice "
                  "si la asignación es consistente con los tópicos, no si los tópicos tienen "
                  "sentido. Para eso está la coherencia. Los tópicos con muy pocos mensajes dan "
                  "una ajustada ruidosa (alerta «Marginal»). Los outliers (el -1 de BERTopic, "
                  "ETM, LDA y GSDMM, o «Otros» en un LLM) se miden pero no entran en el valor "
                  "global ni cuentan como «otro tópico»; sí entran en la base y en el techo de "
                  "los demás.",
        "reference": "Medida propia del proyecto.",
    },
    "source_flow": {
        "title": "Flujo de redes y foros a tópicos",
        "measures": "Cuántos mensajes de cada red y de cada foro cayeron en cada tópico. No es una "
                    "medida de calidad: alimenta el Sankey.",
        "how": "Cuenta cada mensaje una vez, en su tópico dominante. Además calcula la entropía "
               "normalizada de cada tópico entre redes, que es el «reparto entre redes» de la "
               "tabla.",
        "scale": "Reparto entre redes: 0 si todos sus mensajes vienen de una sola red, 1 si se "
                 "reparten parejo entre todas las redes del run.",
        "read": "Separa los tópicos transversales de los que son propios de una comunidad. Ni alto "
                "ni bajo es mejor: depende de lo que se busque.",
        "limits": "Con una sola red en el run no hay reparto que medir. No corrige por el tamaño "
                  "de cada red: una con muchos más mensajes pesa más en todos los tópicos.",
        "reference": "Entropía de Shannon, normalizada por la cantidad de redes del run.",
    },
}

_EMBEDDING = {
    "measures": "No mide calidad: ubica cada tópico en un espacio de embeddings que comparten "
                "todos los runs y todos los modelos, para el mapa de tópicos de Comparar runs.",
    "how": "Cada tópico es el promedio de los embeddings de sus top 10 palabras, ponderado por "
           "el peso de cada una y normalizado. La página de comparación proyecta juntos los "
           "tópicos de los runs elegidos a 2D o 3D (PCA).",
    "scale": "Un vector por tópico ({dim} dimensiones). No hay un valor global que comparar.",
    "read": "Dos tópicos cerca hablan de lo mismo, aunque sean de modelos distintos. Las "
            "posiciones dependen de qué runs se proyectan juntos: si cambia la selección, "
            "cambia el mapa.",
    "limits": "Las palabras se embeben sueltas, sin contexto: «banco» es el mismo vector en un "
              "tópico de finanzas y en uno de plazas. Saltea el tópico de mensajes sin tópico.",
    "reference": "{reference}",
}

for _key, _title, _dim, _ref in (
    ("topic_embedding_minilm", "Ubicación de los tópicos (MiniLM)", 384,
     "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2, el mismo de BERTopic."),
    ("topic_embedding_mpnet", "Ubicación de los tópicos (mpnet)", 768,
     "sentence-transformers/paraphrase-multilingual-mpnet-base-v2: más lento, en general "
     "separa mejor."),
):
    GUIDE[_key] = {"title": _title,
                   **{field: text.format(dim=_dim, reference=_ref) for field, text in _EMBEDDING.items()}}
