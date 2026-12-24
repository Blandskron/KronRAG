# Seguridad

Qué se protege, frente a quién, con qué prueba y qué queda fuera. Para avisar de un fallo, [SECURITY.md](../SECURITY.md).

## Qué se protege

El contenido de los documentos, quién puede ver cada uno, las credenciales de los modelos y las claves de API.

## Fronteras de confianza

```mermaid
flowchart LR
  subgraph No confiable
    D[Documentos y páginas]
    M[Salida del modelo]
    N[Navegador]
  end
  subgraph Confía en su clave
    A[Aplicación]
  end
  subgraph KronRAG
    API
    X[Proceso de extracción]
    W[Worker]
  end
  D --> X --> W
  N --> API
  A --> API
  M --> API
```

La aplicación con clave **es de confianza para decir quién pregunta** (`principals`). KronRAG no lo puede comprobar hasta la tarea T4-04 del [roadmap](../ROADMAP.md#1-privacidad-e-identidad).

## Amenazas

| Amenaza | Control | Prueba |
|---|---|---|
| Una organización lee datos de otra | `organization_id` en toda fila y en toda consulta; un recurso ajeno responde 404 | [test_security](../tests/test_security.py) recorre las rutas |
| Se recupera un documento restringido | Permisos dentro del SQL, no después. Tampoco influye en BM25 | [test_security](../tests/test_security.py) |
| Una clave robada | Alcances, bases permitidas, caducidad y revocación inmediata. Se guarda solo su hash | [test_security](../tests/test_security.py) |
| SSRF con una URL o un modelo | Una sola salida de red, con la IP comprobada y fijada, también en redirecciones. Redes privadas cerradas; metadatos de nube, siempre | [test_security](../tests/test_security.py) |
| Un archivo que agota la máquina | Límite de tamaño al recibir; extracción en otro proceso, con tiempo y memoria; bombas de compresión y XML con entidades | [test_extraction](../tests/test_extraction.py) |
| Un archivo que no es lo que dice | Tipo por contenido, no por nombre. El original se descarga siempre como adjunto | [test_extraction](../tests/test_extraction.py) |
| Instrucciones dentro de un documento | Pasajes entre delimitadores aleatorios, modelo sin herramientas, citas comprobadas | [test_answers](../tests/test_answers.py) |
| XSS en la consola | El texto nunca entra como HTML; política de contenido sin guiones en línea | [test_console](../tests/test_console.py) |
| CSRF | Cookie `SameSite=Strict` y cabecera propia en cada cambio | [test_security](../tests/test_security.py) |
| Adivinar contraseñas | Argon2id y freno por cuenta y dirección | [test_security](../tests/test_security.py) |
| Fuga de secretos | Credenciales cifradas con AES-GCM; ni ellas ni el contenido van a registros o métricas | [test_security](../tests/test_security.py) |
| Dependencias vulnerables | Versiones bloqueadas, bases por digest, SBOM y Trivy | [check_image](../deploy/check_image.py) |

## Límites conocidos

- **La inyección indirecta no está resuelta**, ni aquí ni en ningún sitio. Un documento puede sesgar una respuesta. Lo que no puede es usar herramientas ni ver credenciales.
- **La extracción no es un aislamiento fuerte:** otro proceso, mismo usuario. Si procesas archivos de desconocidos, pon el `worker` en su propio contenedor.
- **Los documentos se guardan sin cifrar** en PostgreSQL y en el volumen. Solo se cifran las credenciales de los modelos. Cifra el disco.
- **Con un modelo externo, el contenido sale de tu infraestructura.** La consola lo marca como «Salen fuera». No hay detección ni anonimización de datos personales: es la tarea T3-10.
- **Los conjuntos de evaluación guardan sus preguntas**, con los `principals` que lleven, y las ejecuciones, las respuestas. El juez recibe los pasajes. Los ve quien administra la base.
- **Los permisos por documento rigen al buscar, no al administrar:** una clave con `documents:read` lista y descarga también los restringidos de sus bases. No se la des a una aplicación de cara a personas.
- **Una versión sustituida se conserva** con su texto y su archivo hasta borrar el documento, para poder comprobar citas antiguas. Tampoco caducan los registros de consultas ni de actividad: es la tarea T4-05.
- No hay antivirus, doble factor ni roles: toda cuenta de la consola administra su organización.
- Las copias de seguridad conservan lo que borres después de hacerlas.
- **Nadie ajeno al proyecto ha revisado su seguridad.**

## Antes de exponerlo

1. Pon HTTPS delante, con un proxy, y `KRONRAG_PUBLIC_URL=https://…`.
2. No publiques el puerto de PostgreSQL.
3. Da a cada aplicación su clave, con los alcances y las bases que usa.
4. Guarda la clave maestra fuera del volumen, con `KRONRAG_MASTER_KEY_FILE`, y su copia aparte.
