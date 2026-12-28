# Arquitectura

Una imagen, una base de datos y un volumen, o S3. Las razones están en [decisiones](decisiones.md).

## Piezas

```mermaid
flowchart LR
  App[Aplicación o agente] -->|clave de API| API
  Admin[Administrador] -->|sesión| Consola --> API
  subgraph KronRAG
    API --> Acceso[Permisos]
    API --> Recuperación --> Generación
    Worker[Workers] --> Extracción --> Fragmentación
  end
  API --> PG[(PostgreSQL + pgvector)]
  Worker --> PG
  API --> Archivos[(Volumen o S3)]
  Worker --> Archivos
  API -.->|"¿de quién es este token?"| KronIAM
  Recuperación -.->|embedding de la consulta| Modelos[Modelos compatibles con OpenAI]
  Generación -.-> Modelos
  Recuperación -.->|reordenar| Modelos
  Worker -.->|embeddings| Modelos
```

Las líneas de puntos son opcionales: sin modelos hay búsqueda por palabras, y los embeddings puede calcularlos el modelo incluido, sin salir del proceso.

`KRONRAG_ROLE` decide qué hace cada proceso: `all`, `api` o `worker`.

## Módulos

| Módulo | Qué hace |
|---|---|
| [core](../kronrag/core) | Configuración, base de datos, cifrado, red de salida, S3, registros, métricas y trazas |
| [access](../kronrag/access) | Quién es y qué puede hacer: sesiones, claves, alcances, tokens de persona y auditoría |
| [catalog](../kronrag/catalog) | Conexiones con modelos |
| [extraction](../kronrag/extraction) | De un archivo a texto con estructura, en un proceso aparte |
| [chunking](../kronrag/chunking) | Del texto a fragmentos con posición |
| [providers](../kronrag/providers) | Contrato y adaptadores de modelos: compatibles con OpenAI e incluido |
| [stores](../kronrag/stores) | Contrato y adaptador de motores vectoriales, y condición de visibilidad |
| [ingestion](../kronrag/ingestion) | Bases, documentos, versiones, datos sensibles, plazos, trabajos y reindexación |
| [retrieval](../kronrag/retrieval) | Señales, fusión, filtros y contexto |
| [generation](../kronrag/generation) | Respuesta y comprobación de citas |
| [evaluation](../kronrag/evaluation) | Conjuntos, ejecuciones, comparación, métricas y juez de respuestas |
| [kit.py](../kronrag/kit.py) | `kronrag init`: lo que se copia a un proyecto |
| [load.py](../kronrag/load.py) | `kronrag load`: una carpeta, por la API y desde fuera del servicio |
| [api](../kronrag/api) | HTTP. Compone lo demás; nadie lo importa |
| [console](../kronrag/console) | Consola: un cliente de la API |

Una [prueba](../tests/test_contract.py) comprueba en qué dirección se importan. Otra, que solo `core/net.py` sale a la red.

## Un documento, de principio a fin

```mermaid
sequenceDiagram
  participant A as Aplicación
  participant K as API
  participant P as PostgreSQL
  participant W as Worker
  participant M as Modelo
  A->>K: Archivo, texto o URL
  K->>K: Tamaño, tipo real y duplicados
  K->>P: Documento, versión y trabajo (una transacción)
  K-->>A: 202 y el identificador del trabajo
  W->>P: Toma el trabajo, con arrendamiento
  W->>W: Extrae en un proceso aparte, oculta datos sensibles y fragmenta
  W->>M: Embeddings, por lotes
  W->>P: Fragmentos, vectores y cambio de versión (una transacción)
```

Hasta el último paso responde la versión anterior. Si el worker muere, el arrendamiento caduca y otro lo repite sin duplicar.

## Una consulta

1. La clave da la organización, los alcances y las bases permitidas. Si la base lo exige, KronIAM dice quién es la persona.
2. Se calcula el embedding de la consulta, si la base tiene modelo. Si el modelo falla, responde la búsqueda por palabras y lo dice en `warnings`.
3. Cada señal busca **solo** entre lo que la consulta puede ver: organización, base, principales y filtros van en la misma sentencia SQL.
4. RRF une las señales.
5. Si la base lo pide, un modelo reordena los primeros. Si falla, vale el orden anterior y lo dice en `warnings`.
6. `/search` devuelve fragmentos; `/context`, un texto dentro de un presupuesto; `/answers`, una respuesta con sus citas comprobadas.

## Datos

```mermaid
erDiagram
  ORGANIZATION ||--o{ USER_ACCOUNT : tiene
  ORGANIZATION ||--o{ API_KEY : tiene
  ORGANIZATION ||--o{ CONNECTION : tiene
  ORGANIZATION ||--o{ KNOWLEDGE_BASE : tiene
  ORGANIZATION ||--o{ IDENTITY_SOURCE : tiene
  IDENTITY_SOURCE |o--o{ KNOWLEDGE_BASE : "la exige"
  KNOWLEDGE_BASE ||--o{ KNOWLEDGE_INDEX : "uno activo"
  KNOWLEDGE_BASE ||--o{ DOCUMENT : contiene
  DOCUMENT ||--o{ DOCUMENT_VERSION : "una vigente"
  DOCUMENT_VERSION ||--o{ CHUNK : "se parte en"
  KNOWLEDGE_INDEX ||--o{ CHUNK : agrupa
  CHUNK ||--o| CHUNK_VECTOR : "puede tener"
```

## Ampliarlo

| Para añadir | Implementa | Se comprueba con |
|---|---|---|
| Un motor vectorial | `VectorStore`, en [stores](../kronrag/stores/__init__.py) | Las pruebas de [búsqueda](../tests/test_search.py) y [resistencia](../tests/test_resilience.py) |
| Un proveedor de modelos | Los protocolos de [providers](../kronrag/providers/__init__.py) | Las de [respuestas](../tests/test_answers.py) |
| Un formato | Una función en [formats.py](../kronrag/extraction/formats.py) y su tipo en [detect.py](../kronrag/extraction/detect.py) | Las de [extracción](../tests/test_extraction.py) |

Todavía no hay complementos externos: el contrato de conectores es la tarea T3-02 del [roadmap](../ROADMAP.md).
