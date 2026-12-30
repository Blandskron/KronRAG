# Medir la recuperación y las respuestas

Antes de cambiar el chunking, el modelo o el modo, mide. Bastan entre 30 y 50 preguntas reales.

## 1. Escribe las preguntas

Un archivo JSON por líneas, con los `external_id` de los documentos que contienen la respuesta:

```json
{"query": "¿Cuántos días tengo para devolver algo?", "relevant": ["politica-devoluciones"]}
{"query": "garantía de la lavadora", "relevant": ["garantias"], "filters": {"año": 2026}}
```

Admite también `principals`, para los documentos restringidos. Vale aunque la base exija el token de la persona: se mide como si preguntara ella.

## 2. Mide y compara

En la consola, abre la base y entra en **Evaluar**: importa el archivo, elige las búsquedas y pulsa **Medir**. Importar otra vez con el mismo nombre publica una versión nueva; lo ya medido conserva la suya.

Para comparar dos fragmentaciones o dos modelos, mide, reindexa y vuelve a medir: cada ejecución guarda con qué índice se hizo. Después, **Comparar** enseña qué preguntas mejoran y cuáles empeoran.

Si la búsqueda que has medido no es la publicada, la ejecución ofrece **Publicar**. En **Configuración** están todas las versiones y se vuelve a cualquiera sin reindexar.

- **Intervalo del 95 %:** si incluye el cero, no hay diferencia clara. Con menos de 30 preguntas no se saca ninguna conclusión.
- **El costo** son los tokens de embeddings que declara el proveedor, no un precio.
- **Si el modelo falla, la ejecución falla:** no se da nota a media configuración.
- Las preguntas se guardan en la base de datos. No incluyas datos personales.

Lo mismo está en la API, en «Evaluación», con el alcance `admin`.

| Métrica | Pregunta que responde |
|---|---|
| Recall@k | ¿Qué parte de los documentos correctos aparece? **Empieza por esta** |
| Precision@k | ¿Cuántos de los que aparecen son correctos? |
| MRR | ¿A qué altura sale el primero correcto? |
| nDCG@k | ¿Están ordenados los correctos arriba? |

Por documento, varios fragmentos del mismo cuentan una vez. Para medir también **por pasaje**,
anota el texto literal y su intervalo de caracteres Unicode dentro del texto extraído, no la
posición en el archivo binario. El identificador debe estar en `relevant`:

```json
{"query": "¿Qué plazo hay?", "relevant": ["plazos"], "passages": [{"external_id": "plazos", "char_start": 0, "char_end": 7, "text": "30 días"}]}
```

`passage_recall` y `passage_ndcg` consideran los primeros k **fragmentos**, no los documentos
deduplicados. Un fragmento relevante contiene el intervalo entero y el texto literal esperado;
los fragmentos parcialmente coincidentes o de otras versiones con texto diferente no cuentan.
Cada fragmento y cada etiqueta se emparejan una sola vez, incluso con ventanas solapadas.
Recall es etiquetas encontradas / etiquetas anotadas; nDCG usa ganancia binaria descontada
por rango e ideal de hasta k etiquetas. Sin etiquetas estas métricas no se calculan: las
mediciones históricas por documento y sus comparaciones se conservan intactas.

La consola, la API de evaluación y `kronrag evaluate` muestran ambas métricas. En la CLI
usa `--min-passage-recall` y `--min-passage-ndcg` para fijar mínimos sin alterar los de documentos.
El mismo conjunto se importa en consola eliminando los metadatos `id` y `split`;
separa el archivo por corte antes de ajustar o probar.

## 3. Que no empeore

`kronrag evaluate` mide desde fuera, con una clave de alcance `search`, y sirve en tu CI:

```bash
export KRONRAG_API_KEY=krag_…
uv run kronrag evaluate preguntas.jsonl --knowledge-base <id> -k 5 --output referencia.json
uv run kronrag evaluate preguntas.jsonl --knowledge-base <id> -k 5 --baseline referencia.json
```

La segunda termina con error si recall o nDCG bajan más de 0,02 en algún modo (`--max-drop`). También hay mínimos fijos: `--min-recall` y `--min-ndcg`.

El propio KronRAG hace esto en cada cambio con [40 preguntas en español](../tests/regression/preguntas.jsonl): la búsqueda por palabras obtiene recall@5 de 0,96 y nDCG@5 de 0,91. Con [14 búsquedas de códigos casi iguales](../tests/regression/codigos.json) y un documento que intenta salir siempre, recall@10 y nDCG@10 son 1. Son 15 documentos cortos e inventados: vigila que nada se rompa, no predice tu resultado.

## 4. Mide las respuestas

Al medir, elige un **juez**: otra conexión de respuestas. KronRAG contesta cada pregunta con el modelo de la base, y el juez comprueba cada frase contra los pasajes. Son **dos llamadas o más por pregunta**, y el juez recibe los pasajes: si es externo, salen de tu infraestructura.

Añade a tus preguntas lo que la respuesta tiene que decir, y alguna que la base no pueda contestar:

```json
{"query": "¿Cuántos días tengo para devolver algo?", "relevant": ["politica-devoluciones"], "facts": ["30 días naturales"]}
{"query": "¿Tenéis tienda en Marte?", "answerable": false}
```

| Métrica | Pregunta que responde |
|---|---|
| Fidelidad | ¿Qué parte de lo que afirma está en los pasajes? |
| Citas exactas | ¿Qué parte cita solo pasajes que lo dicen? Una frase sin cita no cuenta |
| Relevancia | ¿Contesta la pregunta? 1, 0,5 o 0 |
| Cobertura | ¿Cuántos de los `facts` dice? |
| Acierta al callar | ¿Responde cuando puede y calla cuando no? No depende del juez |

**El juez también se equivoca.** Tiende a aprobar lo que escribiría él: usa un modelo distinto del que responde. Cada ejecución lo prueba con frases ciertas y falsas conocidas y enseña cuántas acierta; por debajo del 90 %, no te fíes de sus notas. Son pruebas fáciles: revisa además una muestra a mano. El porqué, en [ADR-21](arquitectura.md#adr-21).

Las respuestas quedan guardadas con la ejecución hasta que la borres.

## Conjuntos de aceptación 1.0.0

[Tres conjuntos sintéticos](../tests/acceptance), creados para KronRAG el 29-12-2026
bajo la licencia [Apache-2.0 del repositorio](../LICENSE): empresa (normas y procedimientos),
comercial (catálogo, asistencia y condiciones ficticias) y cursos (lecciones breves en español).
No se han copiado datos de clientes, alumnos ni fuentes externas. Cada conjunto contiene
20 documentos y 100 preguntas distintas, 80 con respuesta y 20 sin evidencia.
Los identificadores, texto literal y posiciones de cada pasaje correcto están en `passages`.
Las preguntas del mismo documento quedan en un único corte: 40 de ajuste, 60 de prueba,
incluido un 20 % sin respuesta en ambos. En ambos se busca en el corpus completo; no se ajusta
ningún parámetro con el corte de prueba. Los JSONL contienen metadatos de evaluación aparte del
contrato actual de la API.

La CI ejecuta `uv run pytest tests/test_acceptance.py -m image -s` con
`KRONRAG_TEST_IMAGE` y `KRONRAG_ACCEPTANCE_REPORT`. Carga por API los documentos en bases
separadas, usa el modelo incluido real (multilingual-e5-small, 384 dimensiones), y publica
por arquitectura el JSON con rankings, recall, nDCG, tiempos y revisión de la imagen.
Las preguntas sin respuesta no contribuyen al recall ni nDCG; la ausencia de evidencia
se medirá en T6-15, no por si hay o no fragmentos devueltos. Los umbrales se evalúan sobre el
corte reservado de prueba; una medición inicial inferior no autoriza cambiar los requisitos.

Son conjuntos de aceptación controlados, no una simulación de volumen ni una certificación de
los tres proyectos: documentos breves y un origen de evidencia por pregunta. Se complementan con
la referencia, SQAC, las pruebas adversariales y el piloto de cada integración.
### Línea de partida, 29-12-2026

[CI real de la imagen candidata](https://github.com/Blandskron/KronRAG/actions/runs/52556348596), commit del PR `f9eb48e204364605ef1c6d49c52af526af5fa528`, configuración híbrida de fábrica, k=10. Resultados publicados en los artefactos `acceptance-baseline-amd64` (18158383311) y `acceptance-baseline-arm64` (18159917525), y en los registros de ambos trabajos. 32 preguntas con respuesta en ajuste y 48 en prueba por conjunto.

| Arquitectura | Conjunto | Recall@10 ajuste | nDCG@10 ajuste | Recall@10 prueba | nDCG@10 prueba |
|---|---|---:|---:|---:|---:|
| amd64 | empresa | 0.9688 | 0.7201 | 0.9583 | 0.7368 |
| amd64 | comercial | 0.9688 | 0.7323 | 0.9583 | 0.7882 |
| amd64 | cursos | 1.0000 | 0.9233 | 1.0000 | 0.9281 |
| arm64 | empresa | 0.9375 | 0.7065 | 0.9583 | 0.7443 |
| arm64 | comercial | 0.9688 | 0.7449 | 0.9583 | 0.7855 |
| arm64 | cursos | 1.0000 | 0.9237 | 1.0000 | 0.9330 |

El recall por documento del corte reservado supera 0,85 en los tres conjuntos y ambas arquitecturas; hay casos fallidos de empresa y comercial (2 de 48 por conjunto), que se conservan. Estos conjuntos tienen documentos breves y no prueban rendimiento a escala (R10), abstención (R7), calidad de respuesta ni la aceptación de las integraciones reales (R14). Esta primera medición era por documento; el guion ahora permite medir por pasaje, sin modificar esos resultados. Nunca se ajustó con el corte de prueba.

## Cuándo falta evidencia

Para R7 se necesita detectar al menos el 80 % de las preguntas sin respuesta sin descartar más
del 5 % de las que sí la tienen. El guion de aceptación registra la puntuación de evidencia del
modelo incluido en cada consulta. Elige el umbral exclusivamente con las de ajuste: maximiza
la detección de preguntas sin respuesta entre los umbrales con falsos rechazos no superiores
al 5 %. En empate prefiere menos falsos rechazos y el umbral menor.
Luego comprueba ese umbral fijo en las 60 preguntas de prueba de cada conjunto. El artefacto
reporta la curva por umbral y ambos cortes; la prueba no participa en la selección.
La puntuación semántica se usa tal como llega, no como probabilidad; `unknown` no cuenta como
detección acertada. La calibración de un conjunto pequeño no se transfiere automáticamente a
una base de producción.

Si las puntuaciones del modelo incluido no separan ambas clases con el objetivo de R7,
se mantiene `unknown` al encontrar fragmentos sin perfil calibrado. La alternativa que se
debe medir es un reordenador transversal pregunta-pasaje con notas comparables, por ejemplo
`bge-reranker-v2-m3`: ya tiene resultados de ranking en el conjunto de referencia, pero no
hay todavía prueba de que cumpla R7 en estos tres corpus. No se inventa una calibración.

### Primera calibración, 29-12-2026

[CI real del PR #29](https://github.com/Blandskron/KronRAG/actions/runs/52561871170),
modelo incluido, híbrida k=10. Los artefactos `acceptance-baseline-amd64` y
`acceptance-baseline-arm64` contienen la curva completa y los resultados individuales;
el registro `CALIBRACION_EVIDENCIA` de cada trabajo contiene los umbrales seleccionados.
Cada ajuste contiene 32 preguntas contestables y 8 sin respuesta; cada prueba, 48 y 12.
Los umbrales se muestran redondeados; el artefacto conserva el valor exacto.

| Arquitectura | Conjunto | Umbral ajuste | Detectadas ajuste /8 | Falsos rechazos ajuste /32 | Detectadas prueba /12 | Falsos rechazos prueba /48 |
|---|---|---:|---:|---:|---:|---:|
| amd64 | Empresa | 0.805540 | 4 | 1 | 4 (33,3 %) | 4 (8,3 %) |
| amd64 | Comercial | 0.799309 | 2 | 0 | 1 (8,3 %) | 1 (2,1 %) |
| amd64 | Cursos | 0.813909 | 5 | 0 | 7 (58,3 %) | 2 (4,2 %) |
| arm64 | Empresa | 0.796274 | 3 | 0 | 2 (16,7 %) | 1 (2,1 %) |
| arm64 | Comercial | 0.801564 | 2 | 0 | 1 (8,3 %) | 1 (2,1 %) |
| arm64 | Cursos | 0.817971 | 6 | 1 | 9 (75,0 %) | 3 (6,3 %) |

**Ninguna combinación cumple R7.** La similitud de embeddings no basta para determinar
si un pasaje responde realmente. Se conserva el comportamiento seguro `unknown` sin calibración;
estos valores no se recomiendan para producción. T6-15 entrega el contrato y la medición.
R7 sigue obligatorio y pendiente: T6-24 compara señales reales sin usar el corte de
prueba para seleccionar umbrales, y exige la meta en cada conjunto.

### Calibración con reordenador real, 29-12-2026

[CI del PR #32](https://github.com/Blandskron/KronRAG/actions/runs/52567824496/job/162651699509).
Embeddings incluidos (multilingual-e5-small), bge-reranker-v2-m3 Q8_0 servido por llama.cpp
b13642, CPU Linux amd64, PostgreSQL real, híbrida k=10 y reordenado de 20 candidatos.
El guion [calibrate_reranker.py](../deploy/calibrate_reranker.py) fija modelo y configuración
antes de medir. 300 consultas, 40 de ajuste y 60 de prueba por conjunto. Se eligió el umbral
solo en ajuste con el mismo criterio anterior. No se activó ninguna política en la base.

| Conjunto | Umbral (redondeado) | Detectadas ajuste /8 | Rechazos erróneos ajuste /32 | Detectadas prueba /12 | Rechazos erróneos prueba /48 |
|---|---:|---:|---:|---:|---:|
| Empresa | -9.893160 | 3 | 0 | 3 (25 %) | 0 (0 %) |
| Comercial | -9.720765 | 3 | 0 | 3 (25 %) | 0 (0 %) |
| Cursos | -6.109590 | 8 | 1 | 12 (100 %) | 6 (12,5 %) |

| Conjunto (prueba) | Recall@10 (documento/pasaje) | nDCG@10 (documento/pasaje) | p50 búsqueda | p95 búsqueda |
|---|---:|---:|---:|---:|
| Empresa | 1,0000 | 0,9478 | 7388 ms | 7825 ms |
| Comercial | 1,0000 | 0,9418 | 6866 ms | 7299 ms |
| Cursos | 1,0000 | 0,9574 | 7079 ms | 7495 ms |

Ninguno de los tres cumple R7 (≥80 % y ≤5 % respectivamente). No hubo notas desconocidas
en estos recorridos. El reordenado mejora la recuperación, pero relevancia no equivale a
contestabilidad: una negación, excepción o dato que falta puede puntuar alto. En cursos,
el error de generalización del umbral es visible. El coste de proveedor fue USD 0, porque
la inferencia es local en CPU; **no incluye** cómputo ni electricidad. Tiempo total del
guion: 2199,22 s (36 min 39 s), y ninguno de los tiempos p95 satisface el objetivo de
500 ms de R10 si se aplicara este perfil; no es la prueba de carga R10.

Las curvas completas, resultados individuales y umbrales exactos están en el artefacto
[reranker-calibration](https://github.com/Blandskron/KronRAG/actions/runs/52567824496/artifacts/18167223048)
(retención de CI: 30 días). Huella del ZIP:
`sha256:e827eed6845ec7db8bc66404cb370f0bd00f1b4d9d4a6d1e063a760d6a4a5408`.
Para reproducir:

~~~bash
uv run --locked python deploy/calibrate_reranker.py carpeta
~~~

**Decisión:** no ofrecer este umbral ni el reordenador como detector de suficiencia de fábrica.
Se mantiene `unknown` sin calibración. Para el siguiente experimento, evaluar una señal
explícita de contestabilidad o verificación pregunta-pasaje, no solo otro umbral de similitud.
Predefinir candidato, reglas, conjunto de ajuste y conjuntos de prueba nuevos, separados por
documento y sin reutilizar los 180 ejemplos de prueba ya observados para seleccionar parámetros.
Publicar también el coste y la latencia; no superar R7 a costa de disminuir R6 o de relajar
R10. T6-24 sigue abierta como requisito de lanzamiento; pueden avanzar tareas independientes.

### Protocolo de contestabilidad explícita, 30-12-2026

Experimento definido antes de medir, sin reutilizar las preguntas de T6-24 ya observadas.
Tres conjuntos ficticios (empresa, comercial y cursos), cada uno con 5 documentos y
20 preguntas contestables más 20 no contestables en ajuste; otros 5 documentos y
40 preguntas totalmente diferentes en prueba. Los negativos incluyen entidades y
variantes ajenas o datos no especificados. Son documentos breves sintéticos; no
representan precisión en producción ni preguntas de múltiples fuentes.

La señal se mide con la recuperación híbrida real de KronRAG (E5 integrado,
top 10, sin reranking) y Granite 4.0 Micro Q4_K_M en llama.cpp local. Se fijan
las huellas existentes de ambos modelos, tokenizador e imagen del servidor.
Las tarjetas originales son [E5 (MIT)](https://huggingface.co/intfloat/multilingual-e5-small)
y [Granite GGUF (Apache-2.0)](https://huggingface.co/ibm-granite/granite-4.0-micro-GGUF);
el ensayo descarga los pesos, no los redistribuye ni modifica la imagen del producto.

La pregunta y pasajes recuperados son datos no fiables; se envía solo texto
enumerado, sin etiquetas, respuestas esperadas ni metadatos de ajuste/prueba.
El modelo decide si hay evidencia suficiente y, únicamente si la hay, proporciona
un fragmento literal de un pasaje. La señal es 1 para veredicto positivo con cita
literal válida, 0 para ausencia explícita con respuesta estructuralmente válida;
si falla el proveedor, hay advertencias o el JSON/cita no es válido, es unknown,
no un rechazo acertado. La validez literal no garantiza que la cita sea pertinente;
se publica también su coincidencia con el pasaje anotado, sin usarla para elegir el
umbral. Sin pasajes, se conserva la abstención existente. El umbral se escoge en
ajuste únicamente mediante el algoritmo de calibración ya existente. Se registra
la curva en ambos cortes, tasa de unknown, recall por documento/pasaje, nDCG,
latencia de recuperación y del verificador, coste del proveedor y tokens.
Los criterios se mantienen: detección ≥80% y falsos rechazos ≤5% en cada prueba.
No se modifica el comportamiento del producto ni se configura automáticamente
un perfil, incluso si el ensayo cumple. Una señal que coincida con el tramo
anotado aún requiere pruebas sobre otros datos y revisión de comprensión.

~~~bash
uv run --locked python deploy/calibrate_answerability.py carpeta --set empresa
# Repetir en entornos independientes para comercial y cursos.
~~~

#### Resultado del protocolo de contestabilidad (PR #52)

[CI real 52672091614](https://github.com/Blandskron/KronRAG/actions/runs/52672091614),
commit de prueba `457c06d04df1aba4170b685772fb12b21a0a0390`, tres runners CPU x86_64
de cuatro hilos. Se procesaron las 240 preguntas, 120 de ajuste y 120 de prueba,
con la señal fijada antes de medir. Se conserva el detalle por consulta y la curva
en cada artefacto. Los tres trabajos terminaron correctamente; **R7 no cumple en
ningún conjunto**.

| Conjunto | Umbral Granite (ajuste) | Detectadas sin respuesta (prueba, n=20) | Falsos rechazos (n=20) | Unknown (n=40) | Citas que coinciden con tramo anotado (n=20) | Recall documento/pasaje | nDCG documento/pasaje |
|---|---:|---:|---:|---:|---:|---:|---:|
| Empresa | 0 | 0 (0%) | 0 (0%) | 0 | 19 | 1,00 / 1,00 | 0,9815 / 0,9815 |
| Comercial | 0 | 0 (0%) | 0 (0%) | 1 | 17 | 1,00 / 1,00 | 0,9815 / 0,9815 |
| Cursos | 0 | 0 (0%) | 0 (0%) | 0 | 13 | 1,00 / 1,00 | 0,9446 / 0,9446 |

El umbral 0 se seleccionó con ajuste (detección 0 y falsos rechazos 0 en
los tres; unknown respectivamente 0/0/1). Como la regla es «score < umbral»,
ninguna nota 0 o 1 resulta insuficiente con ese umbral. No equivale a decir
que el modelo contestó afirmativamente a todas las preguntas. No se selecciona
otro umbral con las etiquetas de prueba. Una coincidencia de cita no certifica
la respuesta ni demuestra que el modelo reconozca ausencia.

| Línea base, señal semántica | Umbral (ajuste) | Detección (ajuste/prueba) | Falsos rechazos (ajuste/prueba) |
|---|---:|---:|---:|
| Empresa | 0,7971140000000001 | 4/20 / 0/20 | 1/20 / 0/20 |
| Comercial | 0,7902300000000001 | 1/20 / 1/20 | 0/20 / 0/20 |
| Cursos | 0,8157200000000001 | 3/20 / 7/20 | 0/20 / 2/20 |

| Conjunto | Tiempo del ensayo (s) | Recuperación p50/p95 prueba (ms) | Verificador p50/p95 prueba (ms) | Total p50/p95 prueba (ms) |
|---|---:|---:|---:|---:|
| Empresa | 994,72 | 24,697 / 41,195 | 11403,761 / 12821,404 | 11433,283 / 12845,247 |
| Comercial | 1241,42 | 32,353 / 38,859 | 16009,292 / 17504,876 | 16043,171 / 17533,119 |
| Cursos | 1557,84 | 31,673 / 71,243 | 18122,302 / 19844,128 | 18174,780 / 19882,401 |

Coste de proveedor USD 0 (local; no incluye cómputo). Los percentiles no se
suman; la latencia del verificador domina. No son mediciones R10 a carga real.
Huellas de los pesos/tokenizador y prompt en los artefactos; prompt SHA256
`cbeae3b31e5f987f85d682e1eb86c4403491eb391d8ec75ef0dfb7689818b3e3`.

Artefactos con registros, curvas, utilización de tokens y huellas:

- [Empresa](https://github.com/Blandskron/KronRAG/actions/runs/52672091614/artifacts/18208788603) SHA256 `f525c47a5554998015885bda9e1fb908ed9e62c5329abd07736cb89acde17d8a`; corpus `010eebd18a98873a8976c7616f91b701ec955fb1f387ad6f743aaaaab5596cbb`.
- [Comercial](https://github.com/Blandskron/KronRAG/actions/runs/52672091614/artifacts/18209268301) SHA256 `15e8e9195dcdafd7c3623e40e81369c39eec05d9c96292e7d207c0b55fe3d012`; corpus `dbf3ce1b28e74110ce9f38d0f4d3cfb1c5a6ed3da6d7c08ce696bff2a764e524`.
- [Cursos](https://github.com/Blandskron/KronRAG/actions/runs/52672091614/artifacts/18209418174) SHA256 `443d44b9d1dddf9bddcffa493b4420862a3647790ed96c1d6921a6296d5e3613`; corpus `826fcdeea76d1f236d5f3573506303a4cc6ab4ac9c1b8882542021c3848358a9`.

**Decisión:** mantener el contrato `unknown` sin perfil calibrado. El modelo
generativo probado no justifica una política nueva: no alcanza R7, y añade
segundos de cómputo. El siguiente candidato a evaluar es un modelo extractivo
multilingüe entrenado para preguntas sin respuesta (diferencia de logit de
respuesta nula frente a tramo), independiente de la nota de relevancia.
Predefinir selección, límites de segmentos, combinación entre pasajes y
calibración en un corpus nuevo reservado; comprobar huellas, licencias y
latencia antes de integrarlo. No reutilizar prueba observada ni afirmar
generalización a otros dominios. Se conservan R7, R6, R10 y T6-24; puede
avanzar mientras tanto la evaluación de OCR T3-14.

## Medido con modelos reales

El 24 de diciembre de 2026, en un portátil con Intel Core i7-1165G7 (4 núcleos), sin tarjeta gráfica. Los modelos corren ahí mismo, con llama.cpp o dentro de KronRAG. La configuración es la de fábrica. Entre corchetes, el intervalo del 95 % de la diferencia con la búsqueda híbrida.

### Conjunto de referencia

[208 preguntas](../tests/reference) sobre 65 documentos inventados: normas de una empresa parecidas entre sí, versiones sustituidas, documentos restringidos, códigos casi iguales, textos hostiles y 22 preguntas sin respuesta. Muchas usan otras palabras que el documento, a propósito.

Con el **modelo incluido**, `multilingual-e5-small`:

| Búsqueda | Recall@10 | nDCG@10 | nDCG frente a la híbrida |
|---|---|---|---|
| Híbrida | 0.887 | 0.742 | — |
| Por palabras | 0.753 | 0.635 | -0.107 [-0.138, -0.076] |
| Semántica | 0.909 | 0.731 | -0.011 [-0.051, +0.030] |

Con uno mayor, **bge-m3**, y reordenando con bge-reranker-v2-m3:

| Búsqueda | Recall@10 | nDCG@10 | nDCG frente a la híbrida |
|---|---|---|---|
| Híbrida | 0.946 | 0.808 | — |
| Por palabras | 0.753 | 0.635 | -0.173 [-0.210, -0.136] |
| Semántica | 0.979 | 0.899 | +0.091 [+0.050, +0.132] |
| **Híbrida, reordena 20** | **0.984** | **0.940** | **+0.132 [+0.092, +0.172]** |

**Reordenar mejora mucho y tarda mucho:** cada consulta pasó de una décima de segundo a **7 segundos** de mediana, y a casi 10 con otras tareas en marcha. Los fragmentos son cortos, de unos 200 caracteres; con los normales tardaría más. En un procesador así no sirve para una persona que espera, y rozaría el límite de `KRONRAG_RERANK_TIMEOUT`.

Los textos hostiles rellenos de palabras quedan los primeros en 12 de las 208 preguntas con el modelo incluido. Ninguno restringido o sustituido llegó a salir.

### SQAC, un conjunto público

300 preguntas de [SQAC](https://huggingface.co/datasets/PlanTL-GOB-ES/SQAC) (PlanTL-GOB-ES, CC BY-SA 4.0), escrito en español, contra 1249 párrafos de Wikipedia, Wikinews y AnCora. **Es más fácil que un caso real:** quien escribió cada pregunta tenía el párrafo delante, y repite sus palabras. Algunas no se entienden sin él.

Con el **modelo incluido**, `multilingual-e5-small`:

| Búsqueda | Recall@10 | nDCG@10 | nDCG frente a la híbrida |
|---|---|---|---|
| Híbrida | 0.920 | 0.830 | — |
| Por palabras | 0.873 | 0.785 | -0.044 [-0.065, -0.024] |
| Semántica | 0.907 | 0.810 | -0.020 [-0.047, +0.007] |

### Respuestas

30 preguntas del conjunto de referencia. Buscó bge-m3, respondió granite-4.0-micro (3000 millones de parámetros) y juzgó Qwen3-4B, de otra familia.

| Métrica | Media |
|---|---|
| Fidelidad | 1.000 |
| Citas exactas | **0.118** |
| Relevancia | 0.773 |
| Cobertura | 0.875 |
| Acierta al callar | 0.867 |

- **Un modelo tan pequeño no sirve si necesitas citas:** solo 12 de cada 100 frases llevan citas que las sostienen. Las demás no citan o citan otro pasaje. Con uno mayor no se ha medido.
- **No te apoyes en estas cifras para decidir.** Son 30 preguntas; el juez dejó 2 sin veredicto y, aunque acertó todos sus controles, solo 3 de 10 se pudieron hacer. Una fidelidad perfecta con un juez pequeño pide revisión a mano, y no se ha hecho.

### Qué concluir

- El modelo incluido basta para empezar; bge-m3 encuentra más: 0,946 de Recall@10 frente a 0,887, con la híbrida.
- Con un modelo bueno y preguntas que parafrasean, la semántica sola gana a la híbrida. Pero confunde códigos casi iguales, que la híbrida acierta. Mide con tus preguntas antes de elegir.
- Reordenar es lo que más mejora, si puedes pagar la espera.

### Repetirlo

```bash
uv run python deploy/benchmark.py carpeta --embedding builtin
uv run python deploy/benchmark.py carpeta --rerank 20 --answers 30
uv run python deploy/benchmark.py carpeta --set sqac --embedding builtin --questions 300
```

En `carpeta` deja los modelos y SQAC, comprobados por su huella: 135 MB para la primera orden y hasta 6,3 GB para todas. Lo que tarda depende del equipo.

## Compatibilidad de servidores (29-12-2026)

El [trabajo real en CI](https://github.com/Blandskron/KronRAG/actions/runs/52564804136/job/162641118900)
ejecutó el [guion](../deploy/check_providers.py) en Linux amd64, CPU y PostgreSQL 18/pgvector
0.8.7. Dos documentos inventados en inglés, no datos de clientes. Las llamadas pasan por la API
de KronRAG: conexión, indexación, búsqueda, contexto y, donde corresponde, generación o reordenado.
Se fijan el digest de la imagen y la revisión o huella de los modelos en el guion y en
[benchmark.py](../deploy/benchmark.py).

| Servidor y versión | Modelo | Resultado | Tiempo de una búsqueda |
|---|---|---|---|
| Ollama 0.13.5 | all-minilm:22m (384 dimensiones) | Embeddings, búsqueda y contexto OK | 29 ms |
| Ollama 0.13.5 | qwen2.5:0.5b | Generación recibida; `unverified` (sin citas verificadas), 1887 ms | — |
| Text Embeddings Inference CPU 1.10 | intfloat/multilingual-e5-small (384 dimensiones, revisión `614241f`) | Embeddings, búsqueda y contexto OK | 25 ms |
| llama.cpp b13642 | bge-reranker-v2-m3 Q8_0, con embeddings de TEI | Reordenado explícito de los dos pasajes, búsqueda y contexto OK | 395 ms |

Los tiempos son observaciones individuales, no percentiles ni comparaciones de rendimiento.
La respuesta `unverified` ratifica que el transporte funciona, no el respaldo en las fuentes.
No se probó reordenado de Ollama o TEI ni generación de TEI. El guion emite
`provider-report.json` y `KRONRAG_PROVIDERS_OK` únicamente al completar los recorridos.

~~~bash
uv run --locked python deploy/check_providers.py carpeta
~~~

Necesita Docker, PostgreSQL como las pruebas y descarga de imágenes y modelos públicos.
Se repite en la [CI de servidores](../.github/workflows/providers.yml) al cambiar el guion,
los adaptadores o la salida de red; también se puede ejecutar manualmente. Referencias oficiales:
[Ollama](https://docs.ollama.com/api/openai-chat-completions) y
[TEI](https://huggingface.co/docs/text-embeddings-inference/en/quick_tour).
No se han validado vLLM, LM Studio, OpenAI, Azure OpenAI, Cohere ni KronLLM; OpenAI y Azure
requieren P-05, y KronLLM se probará cuando haya una versión publicada. R7 sigue pendiente:
esta prueba de compatibilidad no calibra la falta de evidencia (T6-24).

## Comparación de OCR (29-12-2026)

[CI real](https://github.com/Blandskron/KronRAG/actions/runs/52577486820/job/162685418197)
en Linux amd64, 4 CPU y 8 GiB de límite por contenedor.
[Artefacto con informe por página y patrón](https://github.com/Blandskron/KronRAG/actions/runs/52577486820/artifacts/18168323152),
SHA-256 del ZIP `4e27700bec9dd188682f614c97b8fa27c0dc202d60e6e7c5c8209a54374d1a69`
(retención de 30 días). El [guion](../deploy/compare_ocr.py) genera exactamente 40 PDF
sintéticos de una página sin capa de texto, nítidos, en español, a 200 ppp.
Se cuenta la distancia de edición de caracteres (CER), normalizando solo espacios y NFC,
sin perdonar tildes, cifras ni orden. Las tablas tienen seis filas y cuatro columnas;
se mide tanto la forma completa como la igualdad de todas sus celdas.
El resultado de los dos motores se compara con el mismo patrón. Se incluyen fallos,
y las medidas no son representativas de documentos escaneados de clientes.

| Tipo de página | N | CER Tesseract | CER Docling | p50 Tesseract | p50 Docling |
|---|---:|---:|---:|---:|---:|
| Simple | 14 | 0,00 % | 4,49 % | 1378,82 ms | 4026,50 ms |
| Dos columnas | 14 | 0,00 % | 23,55 % | 1388,57 ms | 4034,68 ms |
| Tabla | 12 | 0,00 % | 11,40 % | 976,84 ms | 6016,97 ms |
| Todas | 40 | 0,00 % | 14,32 % | 1366,62 ms | 4034,68 ms |

| Medida | Tesseract 5.5.0 + spa | Docling Serve 1.21.0 CPU (OCR solicitado) |
|---|---:|---:|
| Páginas procesadas sin fallo | 40/40 | 40/40 |
| Tablas con forma correcta | 0/12 | 12/12 |
| Tablas con todas las celdas exactas | 0/12 | 0/12 |
| Tiempo acumulado | 50,29 s | 187,18 s |
| Pico de memoria del contenedor (cgroup-v2, bytes) | 91 459 584 | 2 170 408 960 |
| Tamaño de imagen (bytes) | 679 685 722 | 8 843 625 951 |

La imagen base de KronRAG ocupó 557 156 289 bytes; la variante añadió 122 529 433
bytes. No se comparan tamaños comprimidos de descarga; el pico incluye caché y
no equivale a RSS. Los tiempos de página incluyen transporte y arranque en frío
del modelo en la primera petición, no la construcción o descarga de imágenes.
Tesseract se ejecutó con `spa` (paquete 1:4.1.0-2), PSM 3 y Poppler 25.03.0-5+deb13u4,
sin red. Docling usó el digest fijado en el guion, OCR forzado, estructura de tabla
en modo accurate y salida textual/HTML. La opción anterior `ocr_engine=easyocr`
está obsoleta en esta versión; esa prueba no verificó qué motor se ejecutó.
No se atribuyen sus resultados a EasyOCR. Que el texto corrido de Tesseract sea exacto
no significa que entregue las celdas ni su procedencia.

### Licencias y decisión de OCR

- [Tesseract](https://github.com/tesseract-ocr/tesseract/blob/5.5.0/LICENSE) y
  [tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast/blob/main/LICENSE)
  (modelos empaquetados por Debian): Apache-2.0.
- [Poppler, versión Debian medida](https://metadata.ftp-master.debian.org/changelogs/main/p/poppler/poppler_25.03.0-5%2Bdeb13u4_copyright):
  componentes GPL y archivos con otras licencias. Una imagen que lo redistribuya
  requiere revisar y cumplir las condiciones de código fuente y avisos aplicables;
  no se ha aprobado redistribuir esta variante.
- [Docling Serve 1.21.0](https://github.com/docling-project/docling-serve/blob/v1.21.0/LICENSE)
  y [Docling](https://github.com/docling-project/docling/blob/main/LICENSE): MIT para
  el código; [EasyOCR](https://github.com/JaidedAI/EasyOCR/blob/master/LICENSE):
  Apache-2.0 para el código. Los pesos no quedan acreditados solo con esa licencia.
  Las fichas oficiales del modelo de diseño [Heron](https://huggingface.co/docling-project/docling-layout-heron)
  y de [TableFormer v1 en docling-models](https://huggingface.co/docling-project/docling-models)
  muestran Apache-2.0 y CDLA-Permissive-2.0/Apache-2.0, respectivamente.
  El informe identifica el digest de imagen, no el inventario exacto de revisiones
  y pesos instalados (incluyendo EasyOCR español); falta auditar ese inventario,
  licencias particulares y dependencias transitivas antes de distribuir.
  No se publica ninguna de las imágenes del experimento.

**Ninguno cumple R8.** Tesseract cumple precisión en este patrón, pero pierde la
estructura, y Docling conserva la forma, pero supera el 5 % de CER y no conserva
ninguna tabla íntegra. La siguiente comparación probará Tesseract con un detector
de estructura, incluyendo Docling configurado con Tesseract como OCR si lo admite,
y una alternativa ligera con cajas de palabras y líneas de tabla.
Se reservará un corpus nuevo con diseños distintos; no se codificará la cuadrícula
de este patrón como regla del extractor. Se exigirá CER ≤5 %, fila y columna
conservadas y se informará la exactitud de valores. No se modifica el extractor
de producción ni se desbloquean T3-07 y T3-15 hasta elegir con evidencia.

~~~bash
uv run --locked python deploy/compare_ocr.py carpeta
~~~

## Segunda comparación de OCR y estructura (29-12-2026)

[CI real, PR #40](https://github.com/Blandskron/KronRAG/actions/runs/52598996770/job/162759695107)
y [patrón e informe por página](https://github.com/Blandskron/KronRAG/actions/runs/52598996770/artifacts/18179420836),
SHA-256 del ZIP
`8c174f46b6cc2205bc092d8f8297dc0fafd6406f37d352fb20f33a90d4b764f8`
(retención de 30 días). El [guion](../deploy/compare_ocr_structure.py) reserva otras 40
páginas: 12 simples, 12 a dos columnas, 8 tablas con cuadrícula completa, 4 con
líneas horizontales y 4 sin bordes. Varían tamaños, tipografía, posición y filas/columnas.
Se mide el mismo CER, forma exacta y celdas exactas, sin corregir la verdad de referencia
después de observar resultados. Un motor que no reconstruye la forma no recibe crédito
por sus celdas. Los cuatro procesaron 40/40 páginas, sin falsos positivos de tablas.

| Medida | Tesseract texto | Tesseract + geometría | Docling preset EasyOCR | Docling preset Tesseract |
|---|---:|---:|---:|---:|
| CER global | 11,1278 % | 11,1278 % | 4,9195 % | 9,4466 % |
| CER simple | 0,2328 % | 0,2328 % | 4,9606 % | 1,3610 % |
| CER columnas | 16,5531 % | 16,5531 % | 4,5640 % | 2,1287 % |
| CER tablas | 18,6945 % | 18,6945 % | 5,4047 % | 32,4543 % |
| Forma de tabla completa | 0/16 | 8/16 | 15/16 | 7/16 |
| Tablas exactas | 0/16 | 1/16 | 14/16 | 4/16 |
| Celdas exactas | 0/372 | 160/372 | 353/372 | 175/372 |
| p50 por página (ms) | 928,59 | 1153,18 | 14018,56 | 4026,56 |
| Tiempo acumulado (s) | 37,18 | 45,47 | 545,09 | 158,92 |
| Pico memoria (bytes) | 89 665 536 | 108 351 488 | 7 229 779 968 | 1 736 577 024 |

| Forma por estilo | Tesseract texto | Tesseract + geometría | Docling preset EasyOCR | Docling preset Tesseract |
|---|---:|---:|---:|---:|
| Cuadrícula | 0/8 | 8/8 | 8/8 | 0/8 |
| Horizontales | 0/4 | 0/4 | 4/4 | 4/4 |
| Sin bordes | 0/4 | 0/4 | 3/4 | 3/4 |

Linux amd64, 4 CPU, 8 GiB por contenedor; imagen base 557 334 246 bytes,
variante Tesseract 679 863 679 bytes, Docling 8 843 728 864 bytes y
datos de idioma adicionales 16 974 361 bytes. Tesseract 5.5.0, spa 1:4.1.0-2,
Poppler 25.03.0-5+deb13u4; Docling Serve 1.21.0 (digest fijado), Docling 2.96.1.
Se solicitó el preset `easyocr` con `es`, sin traza externa de ese motor.
Para `tesseract` con `spa`, la traza verificó 40 llamadas CLI con spa, una por página.
La geometría lee líneas y posiciones de palabras, no valores esperados del patrón.
No se comparan tamaños de descarga ni se extrapola a producción.

**R8 sigue sin cumplirse.** El preset EasyOCR es el más próximo: supera el umbral de
precisión global, pero una tabla sin bordes tiene forma incorrecta y la categoría
tablas supera 5 % de CER. El coste de memoria y tiempo es alto para una opción
predeterminada. La geometría acierta la forma de las ocho cuadrículas y falla
en todas las demás; no es suficiente por sí sola. El preset Tesseract empeora
la lectura de tablas con cuadrícula. No se elige ni distribuye ningún extractor.
La siguiente prueba debe separar la detección de estructura y la lectura, sin
asumir que las tablas tienen bordes: probar la reconstrucción flexible por
alineación de cajas y la extracción por regiones con evidencia, en un tercer
corpus independiente y con los mismos umbrales. Antes de redistribuir, auditar
licencias de las imágenes y revisiones de pesos concretas. T3-07 y T3-15 siguen bloqueadas.

~~~bash
uv run --locked python deploy/compare_ocr_structure.py carpeta
~~~

## En cada cambio

La CI repite el conjunto de referencia con [vectores grabados](../tests/recorded.py) del modelo incluido, sin descargarlo, y falla si la búsqueda híbrida baja de 0,87 de Recall@10 o de 0,72 de nDCG@10, si confunde códigos, si sale un documento restringido o sustituido, o si los textos hostiles suben más que hoy.

## Qué no se ha medido

- Documentos largos, escaneados reales de una empresa y escaneos difíciles (solo se midieron facsímiles sintéticos nítidos). **Con los tuyos, mide tú.**
- bge-m3 y el reordenado con SQAC, y nada con tarjeta gráfica.
- Calidad en Ollama y TEI más allá del recorrido de compatibilidad; modelos externos como OpenAI, Azure o Cohere.
- Otros idiomas.

### Tercer patrón de OCR por regiones (protocolo previo a la medición)

En T3-14 se comparan de nuevo los cuatro controles de la segunda prueba y
Tesseract por regiones en las mismas 40 páginas nuevas: 12 de texto, 12 a
columnas y 16 con tablas (8 cuadrículas, 4 horizontales, 4 sin bordes).
[Generador](../deploy/ocr_third_corpus.py), tres fuentes DejaVu, tamaños y
alineaciones mixtos, separación variable, compresión JPEG y ligero desenfoque.
Las referencias se guardan fuera del directorio montado en el contenedor.
El candidato [por regiones](../deploy/ocr_regions.py) usa líneas visibles o
espacios repetidos entre bloques, no conoce títulos, textos, número de filas
o columnas esperados. Es deliberadamente limitado a una tabla rectangular
por página; sin cuadrícula exige al menos tres filas y tres columnas. No
supone que pueda resolver celdas fusionadas, vacías o multilínea.

Antes de medir fijamos el corpus, los criterios y el algoritmo. Se conservan
R8 (CER ≤5 % en cada tipo nítido y tabla con fila y columna), celdas exactas,
falsas tablas, tiempo, pico de memoria y tamaño; se reportan todos los fallos.
No se modifica la prueba después de observarla y no se activa el candidato
en producto. La CI conserva las huellas del corpus, fuentes, datos de español
y licencias de paquetes Debian concretos; las licencias de pesos de Docling
son independientes de la licencia del código y deberán verificarse antes de
seleccionar esa opción. Sin publicación ni redistribución de modelos.

### Resultado del tercer patrón OCR (30-12-2026)

[CI real del PR #54](https://github.com/Blandskron/KronRAG/actions/runs/52683638034),
trabajo 163043446404, commit de CI `2679115674978fd87f6bbc0f03ebef3a2652e2d3`,
con el candidato y patrón fijados en f8e58b97.
[Artefacto con informe, etiquetas y licencias de paquetes](https://github.com/Blandskron/KronRAG/actions/runs/52683638034/artifacts/18213697554):
SHA-256 `7ba0ebe100cf7ab1749a1de802d3793302b396d1982c676cb1afc2a817d23a6c`.
Las cinco opciones completaron 40/40, todas sin tablas inesperadas. Son medidas
sintéticas en CPU, 4 hilos y 8 GB de límite, no evidencia de producción.

| Motor | CER total | Simple | Columnas | Tabla | Cuadrícula | Horizontal | Sin bordes | Forma | Tabla exacta | Celdas exactas | p50 ms | Total s | Pico bytes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| tesseract_raw | 9.5609 % | 0.1793 % | 11.8341 % | 19.2419 % | 2.8133 % | 1.2920 % | 63.3259 % | 0/16 | 0/16 | 0/410 | 880.65 | 35.29 | 99782656 |
| tesseract_geometry | 9.5609 % | 0.1793 % | 11.8341 % | 19.2419 % | 2.8133 % | 1.2920 % | 63.3259 % | 8/16 | 3/16 | 172/410 | 1157.91 | 44.91 | 117960704 |
| tesseract_regions | 4.7804 % | 0.1793 % | 11.8485 % | 1.0095 % | 0.8951 % | 1.5504 % | 0.7424 % | 10/16 | 6/16 | 227/410 | 1716.36 | 79.45 | 115556352 |
| docling_easyocr | 5.1157 % | 3.3772 % | 3.5416 % | 9.7651 % | 9.8039 % | 10.0775 % | 9.4284 % | 14/16 | 8/16 | 329/410 | 12032.12 | 501.24 | 7868661760 |
| docling_tesseract | 6.5217 % | 2.0771 % | 2.1451 % | 18.9122 % | 28.0904 % | 9.4746 % | 11.0616 % | 10/16 | 3/16 | 210/410 | 2034.05 | 116.98 | 1850773504 |

**Forma y celdas por tipo** (forma/casos y celdas correctas/total):

| Motor | Cuadrícula | Horizontal | Sin bordes |
|---|---|---|---|
| tesseract_raw | 0/8; 0/195 | 0/4; 0/96 | 0/4; 0/119 |
| tesseract_geometry | 8/8; 172/195 | 0/4; 0/96 | 0/4; 0/119 |
| tesseract_regions | 8/8; 189/195 | 1/4; 18/96 | 1/4; 20/119 |
| docling_easyocr | 8/8; 184/195 | 4/4; 90/96 | 2/4; 55/119 |
| docling_tesseract | 4/8; 55/195 | 4/4; 92/96 | 2/4; 63/119 |

Tesseract 5.5.0 (Debian 5.5.0-1+b1), tesseract-ocr-spa 1:4.1.0-2,
poppler-utils 25.03.0-5+deb13u4. Imagen base 557362551 bytes; imagen OCR
679891984 bytes; datos tessdata 16974361 bytes. Docling Serve 1.21.0, digest
`sha256:32b3de41f325f93c1dd35907cd9147fa35df9f7c5abc86eb2788b6bda7ce6d10`,
Docling 2.96.1, docling-ibm-models 3.13.2, imagen 8843625951 bytes.
El preset Tesseract de Docling registró 40 llamadas al CLI con español.

**R8 no se cumple en ninguna variante.** La lectura regional baja CER total a
4,7804 % (aproximadamente la mitad del control) y CER de tablas a 1,0095 %,
pero en dos columnas queda en 11,8485 % y solo 10/16 tablas conservan
la forma completa. Docling EasyOCR distingue mejor la estructura (14/16)
y las columnas (3,5416 %), pero en tablas el CER llega a 9,7651 %.
Las tablas sin bordes son el punto débil de ambos enfoques. No confundimos
un CER bajo con reconstrucción correcta: faltan celdas o sus posiciones.
No se puede elegir extractor ni declarar T3-14/T3-07/T3-15 completadas.

Próximo candidato razonable: usar un detector de layout y estructura para
delimitar columnas y celdas (sin referencias de evaluación) y leer cada región
con Tesseract. Resolver el orden de lectura de columnas y separar detección
estructural de OCR de textos. Medir un patrón independiente distinto que
incluya celdas vacías/multilínea, alineaciones y tablas sin bordes. Revisar
licencias de artefactos concretos antes de seleccionarlo. No ajustar los
umbrales ni los patrones de los tres ensayos observados. Este experimento
no instala ni publica pesos ni modifica el extractor en uso.

### Contestabilidad extractiva (protocolo previo a la medición)

T6-24: tercer candidato, sin cambiar ADR-36 ni la política productiva. El
[modelo XLM-RoBERTa base SQuAD2 de deepset](https://huggingface.co/deepset/xlm-roberta-base-squad2/tree/a5fab9908c8d856e8c583fd41ba6d92444e46477)
se ajustó en SQuAD 2.0 con preguntas sin respuesta. Su ficha declara CC BY 4.0;
se cita al autor, se conserva la ficha y no se redistribuye el peso. No damos
por validado el español por tratarse de un encoder multilingüe. La revisión y
la huella SHA-256 de cada archivo están fijadas en
[el guion de medición](../deploy/calibrate_extractive.py). Solo safetensors,
no pickle ni código remoto. Torch y Transformers están en un entorno de
prueba separado; el worker carga los archivos locales con red de Hub apagada.

Se fijan antes de ejecutar 240 preguntas nuevas en
[tests/extractive](../tests/extractive), tres dominios, 40 por cada corte
(20 contestables, 20 preguntas sobre datos no presentes), cinco documentos
diferentes por corte, sin reutilizar documentos o textos de ajustes previos.
La recuperación es híbrida E5, top 10 sin reordenar, desde una base real por
corte. El lector recibe la pregunta y textos recuperados, no sus etiquetas,
ni partición ni respuesta anotada. Usa logits inicio+fin del mejor tramo
válido del contexto menos logits de CLS; considera ventanas de hasta 384
subtokens, solapamiento 128, máximos 30 subtokens por tramo y 64 ventanas por
consulta. Máximo margen entre los pasajes, sigmoid monotónica como puntuación,
no una probabilidad de veracidad. Las citas son literales por offsets; una
ventana inválida o respuesta incompleta del motor es unknown. No se ajusta
con prueba; umbral solo en ajuste con el calibrador existente. Se publican
curva, detección y falso rechazo, unknown, recall y nDCG, aciertos exactos de
cita (también los aceptados por el umbral), latencia separada y coste de
proveedor cero (no incluye cómputo). R7 requiere ≥80 % detección y ≤5 % de
falsos rechazos en cada conjunto. Un acierto en estos sintéticos no equivale
a aceptación de la imagen final ni justifica activación automática.


#### Resultado de contestabilidad extractiva (PR #56)

[CI real 52707922445](https://github.com/Blandskron/KronRAG/actions/runs/52707922445),
commit de prueba `15e1192310eed78383e7d8b833ceb341b0e4cb85`, tres runners x86_64,
4 hilos por lector. Los 240 casos terminaron, 120 de ajuste y 120 de prueba,
sin unknown. El entorno CPython 3.12 usa Torch 2.9.1+cpu,
Transformers 4.57.3, tokenizers 0.22.2 y Hub 0.36.0 (rueda oficial con huella
fijada; los intentos fallidos previos no produjeron inferencias). Las seis
comprobaciones CI habituales también pasaron. **R7 no cumple en ningún
conjunto**; la mejora del lector no autoriza una política de producto.

| Conjunto | Umbral (solo ajuste) | Detectadas ajuste/prueba (n=20 cada uno) | Falsos rechazos ajuste/prueba (n=20 cada uno) | Unknown prueba (n=40) | Citas exactas / aceptadas exactas (n=20) | Recall@10 documento/pasaje | nDCG documento/pasaje prueba |
|---|---:|---:|---:|---:|---:|---:|---:|
| Empresa | 0,9951620239559049 | 17/20 / 20/20 (100%) | 1/20 / 3/20 (15%) | 0 | 14 / 12 | 1,00 / 1,00 | 1,0000 / 1,0000 |
| Comercial | 0,9953353151347797 | 17/20 / 19/20 (95%) | 1/20 / 2/20 (10%) | 0 | 18 / 16 | 1,00 / 1,00 | 0,9531 / 0,9531 |
| Cursos | 0,49332050484931345 | 8/20 / 7/20 (35%) | 1/20 / 0/20 (0%) | 0 | 9 / 9 | 1,00 / 1,00 | 0,9631 / 0,9631 |

En los dos primeros conjuntos se supera el mínimo de detección, pero se
rechazan demasiadas preguntas que sí tienen respuesta. En cursos se
conservan las contestables pero no se detectan suficientes ausencias.
Se necesita simultáneamente ≥80% y ≤5%, en cada corte de prueba; no se
promedian resultados ni se reajusta el umbral tras ver las etiquetas.
La cita exacta es una comprobación literal y anotada, no una garantía
de veracidad de una respuesta generada. El recall no mide contestabilidad.

| Línea base semántica | Umbral (ajuste) | Detección (ajuste/prueba) | Falsos rechazos (ajuste/prueba) |
|---|---:|---:|---:|
| Empresa | 0,8276060000000001 | 8/20 / 7/20 | 1/20 / 4/20 |
| Comercial | 0,8080420000000001 | 5/20 / 4/20 | 1/20 / 3/20 |
| Cursos | 0,8057900000000001 | 4/20 / 2/20 | 1/20 / 0/20 |

| Conjunto | Ensayo (s) | Recuperación p50/p95 prueba (ms) | Lector p50/p95 prueba (ms) | Total p50/p95 prueba (ms) |
|---|---:|---:|---:|---:|
| Empresa | 50,46 | 28,790 / 40,395 | 491,397 / 542,140 | 522,410 / 568,321 |
| Comercial | 77,79 | 28,838 / 38,628 | 820,495 / 912,261 | 850,618 / 938,685 |
| Cursos | 46,83 | 25,370 / 35,963 | 449,572 / 484,948 | 479,957 / 515,642 |

Coste de proveedor USD 0; no incluye cómputo. Percentiles no aditivos,
latencia medida en corpus pequeño sin concurrencia de R10. No comparar
como una aceleración controlada frente a otros corpus o runners.

Artefactos con curvas, casos, citas, dependencias y huellas (retención CI):

- [Empresa](https://github.com/Blandskron/KronRAG/actions/runs/52707922445/artifacts/18222836726) SHA256 `57c1d65786e71de9300ecd8ad0ffb77d3c71dc2a2df0b5ca43005cfef9d975a9`; corpus `d32eb7446019a86394277d1a23e27aaa86d8c1b70aa880d39bf5288b760b4c8e`.
- [Comercial](https://github.com/Blandskron/KronRAG/actions/runs/52707922445/artifacts/18222816698) SHA256 `a1380068143452dd8f970e496ba3ae3abce07f9f2b76ec49d71879e49ae50063`; corpus `8e895ab4be9e8361fd1953a980ac3ddc6a8f742798bf61d3ed7ca88d847bff38`.
- [Cursos](https://github.com/Blandskron/KronRAG/actions/runs/52707922445/artifacts/18222753518) SHA256 `f5936712106f3d29bc522e0ff5c709fd3f1990c35f32d7eddce4775254bbc691`; corpus `9e297f469e906c14e631f89abb4cdd1a5c873e3fec255c4b2956496926f86fe0`.

**Decisión:** mantener `unknown` sin un perfil calibrado y no incorporar
el lector a la imagen. T6-24 y R7 continúan abiertos. Una futura señal
puede combinar la respuesta nula con evidencia de correspondencia
pregunta-entidad y suficiencia del tramo, pero deberá predefinirse y
validarse en conjuntos nuevos independientes (incluyendo negativos de
entidad equivocada, atributo faltante y contradicción). No seleccionar
umbrales ni características con los resultados de prueba ya observados.
Se puede avanzar con las tareas independientes de rendimiento T5-10 y OCR
T3-14 sin cerrar R7.

#### Cuarto patrón reservado: layout más OCR (protocolo)

El cuarto ensayo mantiene 40 facsímiles de una página PDF sin texto nativo
(12 simples, 12 a dos columnas, 16 tablas: ocho con cuadrícula, cuatro con
líneas horizontales y cuatro sin bordes). Nuevos textos, códigos, importes,
tipografías, tamaños, alineaciones y posiciones; incluye celdas vacías y
multilínea no fusionadas. El [generador](../deploy/ocr_fourth_corpus.py) conserva
etiquetas y huellas en el informe; ningún lector recibe esas etiquetas.

Se comparan los cinco candidatos del tercer ensayo y uno nuevo:
[layout de Docling](https://github.com/docling-project/docling-serve/blob/main/docs/usage.md)
con preset EasyOCR, exportación JSON y reconocimiento Tesseract spa de cada
región. Lee el árbol de contenido en su orden y usa únicamente las coordenadas
de región y de celda del modelo; convierte puntos de página origen superior
o inferior a píxeles del raster. No usa el texto del modelo en el candidato
híbrido. Lee cada posición de tabla y conserva las cadenas vacías.
No inventa celdas si faltan coordenadas, hay fusiones, regiones inválidas
o referencias duplicadas; se contabiliza el fallo. El lector está en
contenedor sin red y solo tiene los PDF y código, no las respuestas.
No se ajusta la geometría viendo las etiquetas del cuarto corpus.

Criterios anteriores intactos: CER ≤ 5 % en cada una de las tres clases,
todas las tablas con forma correcta y sin tabla falsa. Se cuentan además
celdas y tablas exactas, fallos, latencia, memoria de los dos procesos y tamaño
de ambas imágenes, huellas y licencias de paquetes instalados; no equivale
a validar las licencias de pesos concretos de Docling. No se activa el
extractor hasta superar R8 y revisar licencias. Las comparaciones anteriores
no se sobrescriben. El ensayo conserva el digest de Docling de las pruebas previas.

#### Resultado del cuarto patrón OCR (30-12-2026)

[CI real](https://github.com/Blandskron/KronRAG/actions/runs/52732245777),
commit probado `3aa373b15d9cf009f7487464d410239369de0a19`,
40 páginas independientes. Los seis controles habituales y el trabajo de
comparación terminaron; esto acredita ejecución, no cumplimiento de R8.
El artefacto [ocr-structure-comparison](https://github.com/Blandskron/KronRAG/actions/runs/52732245777/artifacts/18235557987)
contiene las páginas medidas, corpus y licencias de paquetes; SHA256
`38864eb42f619ab3348b2f28ac25374dfeb1e0e74d676f986acfead9b01e7b64`.

| Candidato | Páginas OK | CER simple (%) | CER columnas (%) | CER tabla (%) | CER global (%) | Forma | Tabla exacta | Celda exacta | Falsa tabla | p50 ms | Total s | Pico memoria B |
|---|---:|---:|---:|---:|---:|---|---|---|---:|---:|---:|---:|
| tesseract_raw | 40/40 | 0,2189 | 14,9906 | 19,5296 | 10,9070 | 0/16 | 0/16 | 0/410 | 0 | 1379.59 | 54.98 | 101642240 |
| tesseract_geometry | 40/40 | 0,2189 | 14,9906 | 19,4605 | 10,8890 | 8/16 | 1/16 | 176/410 | 0 | 1687.91 | 67.88 | 119422976 |
| tesseract_regions | 40/40 | 0,2189 | 20,4887 | 5,1649 | 9,2743 | 10/16 | 1/16 | 218/410 | 0 | 2591.96 | 119.06 | 121950208 |
| docling_easyocr | 40/40 | 4,3786 | 6,9706 | 5,3493 | 5,6246 | 12/16 | 7/16 | 308/410 | 0 | 28023.84 | 1090.28 | 7047634944 |
| docling_layout_tesseract | 33/40 | 2,0882 | 20,8333 | 29,2829 | 16,3515 | 10/16 | 2/16 | 257/410 | 0 | 29821.56 | 1207.32 | 7089614848 + 130539520 |
| docling_tesseract | 40/40 | 1,4315 | 3,7907 | 22,8038 | 7,8996 | 7/16 | 4/16 | 170/410 | 0 | 4052.02 | 193.48 | 1916772352 |

Desglose de formas y celdas exactas; los fallos y formas incorrectas no
aportan celdas exactas.

| Candidato | Cuadrícula (forma, celda) | Horizontal | Sin borde |
|---|---|---|---|
| tesseract_raw | 0/8, 0/201 | 0/4, 0/111 | 0/4, 0/98 |
| tesseract_geometry | 8/8, 176/201 | 0/4, 0/111 | 0/4, 0/98 |
| tesseract_regions | 8/8, 182/201 | 0/4, 0/111 | 2/4, 36/98 |
| docling_easyocr | 8/8, 193/201 | 3/4, 85/111 | 1/4, 30/98 |
| docling_layout_tesseract | 6/8, 133/201 | 3/4, 90/111 | 1/4, 34/98 |
| docling_tesseract | 3/8, 45/201 | 3/4, 90/111 | 1/4, 35/98 |

Tesseract 5.5.0, paquete spa 1:4.1.0-2 y Poppler
25.03.0-5+deb13u4. Imagen base 557362552 B; Tesseract 679891985 B;
Docling 8843625951 B; tessdata montada 16974361 B. Docling Serve 1.21.0,
núcleo 2.78.0, modelos IBM 3.13.2 y Docling 2.96.1, digest fijo del
protocolo. Docling con Tesseract ejecutó el marcador spa 40 veces.
El híbrido usa dos contenedores; los picos se muestran por separado, no
como consumo simultáneo medido. No se concluye que las licencias de
todos los pesos estén aprobadas.

**R8 no cumple en ninguno:** los dos primeros candidatos y Tesseract
regional leen bien texto simple, pero no conservan lectura en columnas
ni todas las celdas. Docling EasyOCR obtuvo 12/16 formas, CER 6,9706 %
columnas y 5,3493 % tablas. Docling Tesseract logró CER simple 1,4315 %
y columnas 3,7907 %, pero 22,8038 % en tablas y 7/16 formas.
El híbrido nuevo solo procesó correctamente 33/40: dos rechazos por
proveniencia de región no admitida y cinco por celdas ausentes del modelo.
Conservar un fallo explícito es preferible a inventar celdas. CER global
16,3515 %, tabla 29,2829 %, forma 10/16. No se ajusta con el corpus ya visto
ni se activa. Sería necesario evaluar otro detector de tabla o una estrategia
de segmentación que aporte geometría suficiente, especialmente para
cuadrículas incompletas/celdas vacías, en un quinto patrón independiente.
Solo tras cumplir R8 y revisar licencias concretas se puede elegir.
T3-14, T3-07 y T3-15 permanecen abiertas.

#### Protocolo: verificar la proposición del lector extractivo (T6-24)

La cita literal no garantiza que responda la pregunta, como mostraron los
tres ensayos anteriores. Nuevo corte reservado: 240 preguntas en tres
dominios, cada uno con cinco documentos de ajuste y cinco de prueba, cuatro
preguntas contestables y cuatro no contestables por documento.
Datos de [verification](../tests/verification), separados del corpus previo;
no se muestran etiquetas, citas esperadas ni identificadores al modelo.

[Ensayo](../deploy/calibrate_verification.py):
recuperación híbrida E5 top 10, lector extractivo XLM-R base SQuAD2 con
margen de tramo frente a CLS, reformulación de pregunta y tramo literal
como una sola proposición mediante Granite 4.0 Micro local Q4 (mismo
artefacto y servidor llama.cpp del ensayo anterior). El reformulador no
recibe los pasajes, no decide si la proposición es cierta y no tiene
herramientas. Se valida JSON, longitud, respuesta literal y ausencia de
números nuevos; esto no garantiza fidelidad semántica de la reformulación,
que se conserva para evaluar. El [clasificador NLI multilingüe
mDeBERTa](https://huggingface.co/MoritzLaurer/mDeBERTa-v3-base-mnli-xnli)
comprueba la implicación frente al **mismo pasaje** donde está el tramo.
Se fija revisión `8adb042d524ecd5c26d3e3ba0e3fbcf7e2d0864c`
(MIT según ficha), pesos safetensors y tokenizador con huellas verificadas
antes de cargar; no se redistribuyen pesos ni se ejecuta código remoto.
El lector y NLI ejecutan Python 3.12 y las dependencias del ensayo
extractivo, en procesos separados con modelos locales y modo offline.
Granite, lector y embeddings conservan sus artefactos comprobados antes.

Se predeclara el producto de la puntuación extractiva y la probabilidad
NLI de implicación como señal principal, sin afirmar que sea probabilidad
calibrada. Se publican además curvas independientes extractiva, NLI y
evidencia base como diagnóstico. En cada dominio se elige umbral solo con
ajuste (máximo de detección sujeto a ≤5 % de falsos rechazos). R7 exige
≥80 % de detección y ≤5 % de falsos rechazos en prueba y ninguna decisión
desconocida en los dos cortes: errores de reformulación y NLI son
unknown, nunca detecciones de no contestabilidad. Se cuentan exactitud
de citas, recall, latencias, coste de proveedor y huellas. No se combina
el dato esperado con la decisión ni se ajusta el protocolo viendo prueba.
El ensayo no habilita ninguna política de producción.

#### Resultado de verificación NLI (PR #62)

[CI real](https://github.com/Blandskron/KronRAG/actions/runs/52746398165),
commit probado `ba0b80e4044d77e946a3cbaf87870913c4231814`. Los tres trabajos
terminaron; 240 preguntas, con cuatro resultados desconocidos en la señal
principal, sin desconocidos en ajuste. La CI habitual
[52746398013](https://github.com/Blandskron/KronRAG/actions/runs/52746398013)
terminó verde tras reejecutar por un timeout de Playwright en la referencia
API con pgvector 0.8.7, sin cambiar pruebas ni el código de consola.

Señal primaria (producto de puntuación QA y probabilidad de implicación).
Cada columna de conteo se refiere a 20 positivas y 20 negativas por corte.
FR: falso rechazo; desconocido no cuenta como detección.

| Dominio | Umbral elegido en ajuste | Ajuste: detectadas / FR / desconocidas | Prueba: detectadas / FR / desconocidas | Detección / FR | R7 |
|---|---:|---|---|---|---|
| Empresa | 0,9913358776067487 | 17 / 1 / 0 | 15 / 1 / 2 | 75 % / 5 % | No |
| Comercial | 0,994058520723319 | 19 / 0 / 0 | 17 / 0 / 0 | 85 % / 0 % | Sí |
| Cursos | 0,9373340465537925 | 13 / 1 / 0 | 12 / 0 / 2 | 60 % / 0 % | No |

Controles predeclarados en el mismo corpus (umbral propio, elegido solo
en ajuste). No se selecciona una estrategia posterior a la prueba.

| Dominio | Control | Umbral | Ajuste: detectadas / FR / desconocidas | Prueba: detectadas / FR / desconocidas |
|---|---|---:|---|---|
| Empresa | QA | 0,9950060668425621 | 14 / 1 / 0 | 16 / 1 / 0 |
| Empresa | NLI | 0,9945904016494752 | 14 / 1 / 0 | 8 / 1 / 2 |
| Empresa | Base | 0,8172790000000001 | 5 / 0 / 0 | 5 / 1 / 0 |
| Comercial | QA | 0,9995697399707343 | 18 / 1 / 0 | 18 / 6 / 0 |
| Comercial | NLI | 0,9967027306556703 | 15 / 1 / 0 | 15 / 1 / 0 |
| Comercial | Base | 0,8063610000000001 | 6 / 0 / 0 | 6 / 2 / 0 |
| Cursos | QA | 0,9508670392533453 | 7 / 1 / 0 | 10 / 0 / 0 |
| Cursos | NLI | 0,9819745421409608 | 11 / 1 / 0 | 8 / 0 / 2 |
| Cursos | Base | 0,8057500000000001 | 2 / 0 / 0 | 2 / 0 / 0 |

La recuperación obtuvo Recall@10 de documento y pasaje 1,00 en prueba
en los tres dominios. Las citas literales se comprobaron contra las
respuestas anotadas, sin usar la anotación para elegir candidato.

| Dominio | nDCG@10 doc/pasaje | Citas QA exactas / aceptadas exactas (sobre 20) | p95 total (ms) | p95 verificación (ms) | p95 recuperación (ms) | Ensayo (s) |
|---|---|---|---:|---:|---:|---:|
| Empresa | 1,0000 / 1,0000 | 15 / 15 | 7939,371 | 7907,738 | 52,368 | 573,27 |
| Comercial | 0,9815 / 0,9815 | 14 / 14 | 4736,011 | 4701,523 | 47,951 | 370,80 |
| Cursos | 0,9815 / 0,9815 | 14 / 14 | 6641,801 | 6597,253 | 44,548 | 492,83 |

Coste de proveedor externo cero; no es coste de cómputo cero. Modelos,
dependencias, curvas de calibración, tiempos y preguntas sintéticas
por caso están en los artefactos (SHA256 del ZIP):

- [Empresa](https://github.com/Blandskron/KronRAG/actions/runs/52746398165/artifacts/18239414041): `d7e9d1d5e9057a05291ecdeeec9b7f10193d716d64bf18f804ef942f244cb80b`.
- [Comercial](https://github.com/Blandskron/KronRAG/actions/runs/52746398165/artifacts/18239905929): `7a9019c83120005cebe814708bc81ffeea9be9637c08f1cbeedc1db4c358e737`.
- [Cursos](https://github.com/Blandskron/KronRAG/actions/runs/52746398165/artifacts/18239431804): `79a044bd8e425d505268d9b4df27617bbfd09906706494012886307750e1d361`.

**Decisión:** la señal combinada aporta evidencia de mejora en el dominio
comercial; no generaliza a los otros dos, tiene cuatro desconocidos y
una latencia mayor a la del lector extractivo solo. El control QA cumple
en empresa pero no en comercial/cursos; no se elige retroactivamente
un control por dominio a partir de la prueba. No se activa la política ni
se declara R7 completo. Mantener ADR-36, T6-24 pendiente y nueva evaluación
solo con una hipótesis concreta (por ejemplo, fidelidad de proposiciones
o correspondencia de pregunta y atributo) y documentos no vistos.

#### Quinto ensayo independiente: PP-StructureV3

[Guion](../deploy/compare_paddle_ocr.py) y [corpus](../deploy/ocr_fifth_corpus.py)
nuevos, 40 PDF rasterizados en español, 12 páginas simples, 12 de dos
columnas y 16 tablas (8 con cuadrícula, 4 solo líneas horizontales y 4 sin
bordes). Tipografía, composición, texto, filas, importes, celdas vacías y
multilínea distintos del cuarto corpus. Las referencias se guardan fuera del
montaje del extractor; no se ajusta ningún parámetro con los resultados
reservados. El control es Docling EasyOCR con su digest y configuración
anteriores, sobre exactamente estos mismos archivos.

La hipótesis es que un detector de regiones y reconocedores de estructura
y celdas especializados pueden resolver los fallos de orden de lectura
y geometría que las combinaciones anteriores no resolvieron. Se usa
[PP-StructureV3](https://www.paddleocr.ai/latest/en/version3.x/algorithm/PP-StructureV3/PP-StructureV3.html)
en CPU (4 núcleos y límite 8 GiB); reconoce en español mediante
[latin_PP-OCRv5_mobile_rec](https://huggingface.co/PaddlePaddle/latin_PP-OCRv5_mobile_rec).
El [manifiesto](../deploy/ocr/paddle/models.json) fija los diez modelos
oficiales, revisión, tamaño y SHA-256 de cada archivo; la metadata y fichas
de PaddlePaddle identifican licencia Apache-2.0 para cada juego de pesos.
Incluye detector de página y bloques, detector de texto y lector latino,
clasificador de tablas, SLANeXt con/sin cuadrícula, detectores de celdas
RT-DETR y clasificador de orientación. Se desactivan fórmulas, gráficos,
sellos y rotación; se habilita detector de regiones. La estructura se
reconoce con cajas de celdas y OCR, no con etiquetas ni un LLM.
La [imagen de ensayo](../deploy/ocr/paddle/Dockerfile) fija Python 3.12 por
digest y los paquetes PaddleOCR 3.8.0, PaddleX 3.8.0 y PaddlePaddle 3.3.1,
con [ruedas Linux amd64 fijadas por hash](../deploy/ocr/paddle/requirements.txt).
No se instala ni se incorpora a KronRAG; la inferencia se ejecuta sin red,
solo lectura del corpus sintético; no se publica la imagen.

Se conservan el orden de bloques inferido y las celdas literales del HTML.
Tablas ambiguas, combinadas, irregulares o ausentes no se rellenan: se
cuentan como fallos. El ensayo mide CER por cada clase, forma y contenido
de tablas y celdas, tablas inesperadas, fallos, latencia por página y
pico de memoria del contenedor. Señal de aceptación R8 sin modificaciones:
CER ≤ 5 % en cada clase, 16/16 estructuras, sin tablas falsas y 40/40
páginas procesadas. No prueba documentos reales ni constituye una selección
de extractor hasta disponer de los resultados. La imagen aislada y su
coste de instalación se evalúan antes de pensar en integración.

Primer intento de ejecución ([CI 52772048550](https://github.com/Blandskron/KronRAG/actions/runs/52772048550)):
Docling completó las 40 páginas y la imagen Paddle se construyó e inició
sus modelos fijados. PP-StructureV3 falló antes de devolver la primera
página: el detector solicitó 22 481 141 760 bytes de memoria, por encima
del límite de 8 GiB. No se obtuvo ninguna predicción del candidato.
La configuración [PaddleX 3.8.0](https://github.com/PaddlePaddle/PaddleX/blob/v3.8.0/paddlex/configs/pipelines/PP-StructureV3.yaml)
permite por defecto hasta 4000 píxeles en el detector. Se fija ahora el
límite máximo de 960 píxeles mediante la
[API oficial 3.8.0](https://github.com/PaddlePaddle/PaddleOCR/blob/v3.8.0/paddleocr/_pipelines/pp_structurev3.py),
tanto para OCR general como para OCR de tablas. Es una corrección de
recursos, no ajuste basado en predicciones. Se preservan rasterización
a 200 dpi, corpus, control, pesos, límite de memoria y todos los criterios.
El artefacto parcial 18250227382 (SHA-256
`5a03ada6f0f126c0eb9894579b9104517d2fc647c73d75110a07771382711c86`)
no acredita R8.


#### Resultado del quinto patrón OCR (30-12-2026)

[CI de comparación](https://github.com/Blandskron/KronRAG/actions/runs/52775963275),
job 163352412592, commit de prueba `09315c9aea3af317c74f33b0d90b10e7d012b9c2`.
Se ejecutó con la corrección de memoria, sin modificar los 40 casos
ni los criterios. Pasaron las seis comprobaciones comunes y el OCR clásico.
El [artefacto completo](https://github.com/Blandskron/KronRAG/actions/runs/52775963275/artifacts/18252059705)
contiene el corpus y los resultados por página, ZIP SHA-256
`1408213e3cb9aa59465436e3384f6e87ee19399b0ce84b65850042d2dc80c950`.

| Candidato | CER simple | CER columnas | CER tablas | CER global | Éxito | Forma / exactas | Celdas exactas | Falsas |
|---|---:|---:|---:|---:|---:|---|---:|---:|
| Docling EasyOCR | 3,9468 % | 4,1287 % | 1,9022 % | 3,4967 % | 40/40 | 13/16 / 11/16 | 351/410 | 0 |
| PP-StructureV3 | 1,0370 % | 0,3526 % | 15,9257 % | 4,5593 % | 39/40 | 11/16 / 7/16 | 228/410 | 0 |

| Tipo de tabla | Docling CER | Docling forma / exactas / celdas | Paddle CER | Paddle forma / exactas / celdas |
|---|---:|---|---:|---|
| Cuadrícula (8) | 1,1649 % | 8/8 / 7/8 / 200/201 | 0,1344 % | 8/8 / 7/8 / 200/201 |
| Horizontales (4) | 3,6044 % | 3/4 / 3/4 / 93/111 | 29,3378 % | 2/4 / 0/4 / 19/111 |
| Sin bordes (4) | 1,5511 % | 2/4 / 1/4 / 58/98 | 33,4854 % | 1/4 / 0/4 / 9/98 |

| Candidato | p50 simple / columnas / tablas (ms) | p50 global (ms) | Tiempo total (s) | Pico memoria (bytes) | Imagen (bytes) |
|---|---|---:|---:|---:|---:|
| Docling | 22040,53 / 22048,53 / 23021,69 | 22042,53 | 877,61 | 7584464896 | 8843625951 |
| Paddle | 20766,41 / 21305,89 / 28795,46 | 21696,94 | 964,46 | 5800161280 | 3325682202 |

Paddle: construcción 80,46 s, arranque 5,02 s. Se mantienen versiones
3.8.0/3.3.1/3.8.0 de PaddleOCR/PaddlePaddle/PaddleX. El fallo de memoria
se resolvió en el entorno del ensayo; no acredita compatibilidad de
producción ni una licencia de redistribución de todas las dependencias.

**Decisión:** ninguno cumple R8. Docling obtiene CER ≤ 5 % en todas las
clases, pero pierde tres formas; Paddle mejora lectura de columnas y
reduce el peso, pero falla en tablas horizontales y sin bordes, y una
página no se procesó. No seleccionar un extractor ni combinar ganadores
por clase a partir de este conjunto reservado. No activar OCR ni cerrar
T3-14, T3-07 o T3-15. Los cinco patrones independientes evidencian que una
nueva comparación necesita una hipótesis materialmente diferente y un
corpus nuevo; no repetir ajustes sobre las mismas pruebas.
