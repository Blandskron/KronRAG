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

La aplicación con clave **es de confianza para decir quién pregunta** (`principals`), salvo en las bases que [exigen el token de la persona](integrar.md#exigir-el-token-de-la-persona): ahí lo dice KronIAM.

## Amenazas

| Amenaza | Control | Prueba |
|---|---|---|
| Una organización lee datos de otra | `organization_id` en toda fila y en toda consulta; un recurso ajeno responde 404 | [test_security](../tests/test_security.py) recorre las rutas |
| Se recupera un documento restringido | Permisos dentro del SQL, no después. Tampoco influye en BM25 | [test_security](../tests/test_security.py) |
| Volver a cargar un documento restringido lo abre | Lo que la petición no dice se conserva; abrirlo exige un `null` escrito | [test_security](../tests/test_security.py) |
| Una carga vieja que llega tarde deshace una restricción o una baja | Con `source_version`, se rechaza. Sin ella, gana la última que llega | [test_order](../tests/test_order.py) |
| Una aplicación pregunta en nombre de quien no es | La base puede exigir un token de KronIAM. Se comprueba que esté activo, emisor, audiencia, organización y caducidad; sin él, 401 | [test_identity](../tests/test_identity.py) y, con un KronIAM real, [test_kroniam](../tests/test_kroniam.py) |
| Datos personales indexados o enviados a un modelo sin querer | Reglas por base: avisar, enmascarar o rechazar, antes de guardar el texto | [test_sensitive](../tests/test_sensitive.py) |
| Datos que se guardan más de lo debido | Plazos por base y organización, con revisión diaria y constancia | [test_retention](../tests/test_retention.py) |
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

## Datos sensibles

En **Configuración → Privacidad** de cada base se elige qué hacer con cada tipo. «Enmascarar» cambia el valor por `[CORREO]`, `[RUT]`, `[TARJETA]` o `[IBAN]` en el texto, el título, los fragmentos, los vectores y lo que recibe el modelo. De cada hallazgo se guarda el tipo y la posición, nunca el valor.

| Tipo | Casos | Precisión | Cobertura |
|---|---|---|---|
| Correo | 25 | 0.95 | 0.80 |
| RUT | 26 | 0.95 | 0.81 |
| Tarjeta | 22 | 0.95 | 0.82 |
| IBAN | 19 | 1.00 | 0.79 |

Medido con [152 frases en español](../tests/sensitive/frases.jsonl), **escritas para esto**, con valores inventados. Incluyen a propósito formas difíciles: en tus documentos el resultado será otro. Precisión: de lo señalado, cuánto lo era. Cobertura: de lo que había, cuánto se encontró.

- **No encuentra** nombres, direcciones ni teléfonos, ni un correo escrito con «arroba», un RUT sin guion que no diga «RUT», una tarjeta en pares de cifras o un valor partido entre dos párrafos o páginas. Los nombres son la tarea [T3-12](../ROADMAP.md#documentos-difíciles).
- **Inventa** a veces: un número con forma de RUT que no lo es pasa el dígito de control una de cada once veces.
- **El archivo original no cambia**, y se puede descargar con `documents:read`. Tampoco se revisan `attributes`, `external_id`, `source_uri` ni las preguntas.
- **Rechazar** deja el documento en «Falló», con su original, hasta que lo borres o caduque.
- Una regla nueva vale para lo que se procese desde entonces. Para lo ya cargado, **Procesarlos de nuevo**: hasta que termine, sigue como estaba. Al hacerlo se borra también el texto de las versiones sustituidas, así que una cita antigua a ellas ya no se puede comprobar.

## Cuánto se guarda

| Qué | Plazo | Cuenta desde |
|---|---|---|
| Documentos, con su archivo, fragmentos y vectores | Por base | Su última carga con contenido nuevo |
| Versiones sustituidas, con su archivo | Por base | Que llega la siguiente |
| Consultas, trabajos terminados y ejecuciones de evaluación | Por organización | Que terminan |
| Actividad: quién cambió qué | Por organización | Que ocurre |

- **Por defecto no caduca nada.** Los plazos se ponen en la base y en **Privacidad**.
- Lo aplica un trabajo al día; por eso algo vencido puede durar un día más. Cada borrado queda en **Actividad**, sin contenido.
- `kronrag verify` avisa de lo que siga ahí dos días después de vencer.
- **Un documento que se sincroniza desde fuera** vuelve si lo cargas otra vez: bórralo también en su origen.
- PostgreSQL reutiliza el espacio de lo borrado, pero no lo sobrescribe al momento. Las [copias de seguridad](operacion.md#cuánto-guardar-las-copias) tienen su propio plazo.

## Límites conocidos

- **La inyección indirecta no está resuelta**, ni aquí ni en ningún sitio. Un documento puede sesgar una respuesta. Lo que no puede es usar herramientas ni ver credenciales.
- **Un texto hostil relleno de palabras puede salir el primero.** En el [conjunto de referencia](evaluacion.md#conjunto-de-referencia), escrito para provocarlo, ocurre en 12 de 208 preguntas. Cuida quién puede cargar documentos.
- **La extracción no es un aislamiento fuerte:** otro proceso, mismo usuario. Si procesas archivos de desconocidos, pon el `worker` en su propio contenedor.
- **Los documentos se guardan sin cifrar** en PostgreSQL y en el volumen. Solo se cifran las credenciales de los modelos. Cifra el disco.
- **Con un modelo externo, el contenido sale de tu infraestructura**, también con uno que solo reordena. El incluido no envía nada. La consola lo marca como «Salen fuera». Ocultar [datos sensibles](#datos-sensibles) es opcional y parcial.
- **Los conjuntos de evaluación guardan sus preguntas**, con los `principals` que lleven, y las ejecuciones, las respuestas. El juez recibe los pasajes. Los ve quien administra la base.
- **Los permisos por documento rigen al buscar, no al administrar:** una clave con `documents:read` lista y descarga también los restringidos de sus bases. No se la des a una aplicación de cara a personas. Tampoco le pide el token de nadie.
- **Con token, una suspensión tarda hasta 60 segundos** en notarse: es lo que se recuerda la respuesta de KronIAM. Si KronIAM no responde, no se responde a nadie nuevo.
- **Una clave con `bases:manage` y sin `admin`** puede crear y borrar sus propias bases, no las que otras claves crearon. Todos sus demás alcances se limitan a las bases que creó. La unicidad del identificador puede causar un conflicto sin revelar datos de otra base. Revocar la clave no borra sus bases; solo un administrador puede volver a gestionarlas.
- **Quien administra puede dejar de exigir el token**, y al evaluar mide con los `principals` de cada pregunta. Lo primero queda en la actividad.
- No hay antivirus, doble factor ni roles: toda cuenta de la consola administra su organización.
- Las copias de seguridad conservan lo que borres después de hacerlas.
- **Una baja con `source_version` deja una marca** con la huella del `external_id`, que no caduca. Un identificador fácil de adivinar se puede comprobar contra ella.
- **Nadie ajeno al proyecto ha revisado su seguridad.**

## Antes de exponerlo

1. Pon HTTPS delante, con un proxy, y `KRONRAG_PUBLIC_URL=https://…`.
2. No publiques el puerto de PostgreSQL.
3. Da a cada aplicación su clave, con los alcances y las bases que usa.
4. Guarda la clave maestra fuera del volumen, con `KRONRAG_MASTER_KEY_FILE`, y su copia aparte.
