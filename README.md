# SARA · Sistema de Agentes con Revisión y Aprendizaje

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24969443.svg)](https://doi.org/10.5281/zenodo.24969443) · [English version](README.en.md)

**Pruébalo sin instalar nada:** [sara-5kbe.onrender.com](https://sara-5kbe.onrender.com) (modo demostración, sin claves; la primera carga puede tardar un minuto en despertar el servidor).

Varios modelos de IA responden **por separado** a la misma petición. Después se evalúan **entre sí, sin saber quién escribió qué**. Una **jueza elegida cada día** revisa el conjunto y consolida la respuesta. Los errores **verificados** se registran, y un modelo que falla dos veces seguidas pasa por un **curso de recuperación** antes de volver a trabajar.

Es la implementación del *Documento fundacional v1.0* (26/11/2026). Incluye todas las etapas: 0.1 núcleo, 0.2 proveedores y evaluación, 0.3 elecciones, 0.4 revisión y aprendizaje, 0.5 memoria y control, y 1.0 plataforma.

---

## La idea: una arquitectura de orquestación, no un modelo

Igual que en diseño de procesadores se habla de filosofías como **RISC** o **CISC**, SARA propone una **filosofía de orquestación de IA**. En vez de confiar en un único modelo —o en una cadena de modelos que se copian unos a otros y degradan la información (lo que llamo la *cascada de Asimov*)—, varios modelos **responden en paralelo y por separado**, se **evalúan entre sí de forma anónima**, y una **jueza** (que rota cada día según quién supervisa mejor) **consolida** una sola respuesta verificada. El sistema **aprende** de sus errores.

No es un estándar de la industria: es un **patrón que propongo**, aquí implementado y funcionando, pensado para reutilizarse. Su tesis: *la fiabilidad no sale de un modelo más grande, sino de varios modelos que se contrastan y se corrigen.*

Los principios del patrón:

- **Independencia antes que consenso** — responder sin verse evita el sesgo compartido.
- **Revisión cruzada anónima** — cada respuesta se gana su sitio por sus méritos.
- **Consolidación con criterio** — la jueza no promedia, decide y justifica.
- **Aprendizaje** — el error verificado se registra y se corrige.
- **Un mismo motor, muchas tareas** — chatear, auditar un servidor… son "tipos de tarea" sobre el mismo *pipeline*.

Cualquiera puede usarlo con **sus propias cuentas** (OpenAI, Anthropic/Claude, Gemini…) o con **una sola clave de OpenRouter**, o probarlo sin claves en **modo demostración**. Configúralo abajo.

---

## ¿Funciona? Un experimento con respuestas conocidas

![SARA acertó 60 de 60: una más que la mejor IA sola y 3 más que la votación](experimento/resultados/20261208-1157/grafico.svg)

60 preguntas que se pueden comprobar sin discusión (cuentas de varios pasos, contar letras, calendario, decimales y problemas con trampa), cuatro modelos baratos de OpenRouter y 0,24 USD en total. Es la segunda medición: SARA 1.2.0 y un banco de preguntas nuevo.

- **SARA acertó las 60.** La mejor IA sola, Gemma 4 31B, acertó 59; la votación de las trabajadoras, 57; los otros tres modelos, entre 44 y 57.
- Con 60 preguntas, ninguna diferencia con SARA es concluyente (prueba de McNemar: p = 1 frente a Gemma y p = 0,25 frente a la votación).
- **Lo que marca la diferencia son las comprobaciones exactas.** En 50 de las 60 preguntas, SARA calculó la respuesta por su cuenta (cuentas, fechas, letras y comparaciones) y se la enseñó a la jueza. La votación falló 3 de esas 50, porque dos trabajadoras coincidieron en un día equivocado o porque las tres respondieron distinto, y SARA acertó las tres. El modelo que hizo de jueza falló 3 preguntas cuando respondió solo; como jueza, con las comprobaciones delante, no falló ninguna.
- **Lo que no demuestra.** Esas comprobaciones son cálculo, no inteligencia: un solo modelo con calculadora también las tendría. En los 10 problemas con trampa, donde no se puede comprobar nada, acertaron todos los modelos, así que esta vez no distinguen a nadie. Y como SARA declaró un 100 % de confianza en todo y lo acertó todo, el ajuste de la confianza no se puso a prueba.
- **Precio:** unos 0,004 USD y 38 s por pregunta con SARA, frente a 0,0002 USD y 1,3 s con Gemma sola.

**La primera medición** (SARA 1.1.0, otro banco de preguntas) dio 58 de 60, una menos que Gemma. Los dos fallos los decidió la jueza: apoyó una cuenta errónea frente a dos correctas y eligió mal un día de la semana en un empate, las dos veces con un 95–100 % de confianza. De ahí sale la versión 1.2.0. Al releer aquellas respuestas con sus comprobaciones, ningún veredicto contradice la corrección del experimento, las dos conclusiones equivocadas de la jueza quedan marcadas y su confianza baja al 30 %.

Informes completos, todas las respuestas y una comprobación independiente de las cifras: [segunda medición](experimento/resultados/20261208-1157/informe.md) y [primera](experimento/resultados/20261208-0100/informe.md), con [su relectura](experimento/resultados/20261208-0100/relectura-1.2.0.md). Cómo se hizo y cómo repetirlo: [`experimento/README.md`](experimento/README.md).

---

## Arrancar

Solo hace falta **Python 3.10 o superior**. No hay que instalar nada más: ni `pip` ni librerías.

| Sistema | Cómo |
|---|---|
| **Windows** | Doble clic en `iniciar.bat` (si no tienes Python: [python.org](https://www.python.org/downloads/), marcando *Add python.exe to PATH*) |
| **WSL / Ubuntu / macOS** | `bash iniciar.sh` |
| **Cualquiera** | `python3 -m sara` |

Se abre el navegador en **http://127.0.0.1:8765**. Para detenerlo, pulsa `Ctrl+C` en la terminal. Si el puerto está ocupado o Windows lo tiene reservado, SARA prueba otros y recuerda el que funcione.

La interfaz es un chat: tus conversaciones a la izquierda, la respuesta en el centro y la caja de texto abajo. Bajo cada respuesta, un recuadro resume cómo se ha verificado y **Cómo se ha decidido** despliega las respuestas de cada IA, la evaluación cruzada, la decisión de la jueza y la trazabilidad. Las preguntas de seguimiento llevan como contexto los intercambios anteriores de la conversación (hasta cuatro), igual para todas las IA y marcados como no verificados. Los modelos, la jueza, el aprendizaje y la auditoría están en el panel de la barra lateral.

### Modo demostración (sin claves)

Mientras no haya al menos **dos modelos reales** disponibles (por ejemplo, sin claves de API o con un solo modelo en Ollama), SARA arranca con **cuatro modelos simulados**: Atenea, Minerva, Hermes e Ícaro. Los modelos reales y los simulados nunca se mezclan. **No son IA reales.** Sirven para ver el mecanismo completo con las preguntas de ejemplo que aparecen bajo el cuadro de texto:

- Ícaro tiene exceso de confianza y se equivoca a menudo (por ejemplo, dice que la capital de Australia es Sídney).
- Las evaluadoras lo detectan sin saber que es él. La jueza le pide una corrección y confirma el error con evidencia.
- Si vuelve a fallar en la siguiente petición, pasa a **recuperación**: la jueza le prepara ejercicios nuevos, se los califica y decide si se reincorpora.
- Todo queda en las conversaciones y en el panel: *Aprendizaje*, *Jueza y elecciones* y *Auditoría y costes*.

### Usar modelos reales

1. Crea una clave en [OpenRouter](https://openrouter.ai) (menú *Keys*).
2. Ábrela en el archivo `.env` de esta carpeta (el script de arranque lo crea): `OPENROUTER_API_KEY=sk-or-...`
3. Reinicia SARA.

`config/modelos.json` trae activados cuatro modelos **de pago muy baratos** de cuatro empresas distintas: Gemma 4 31B (Google), Llama 3.3 70B (Meta), Mistral Small 3.2 (Mistral AI) y Qwen3 235B (Alibaba). Uno será la jueza del día y los otros tres, las trabajadoras.

- También trae cuatro **gratuitos**, desactivados: Gemma 4 31B y 26B, Nemotron 3 Ultra (NVIDIA) y ERNIE 5.5 Flash (Baidu). Para usarlos, pon `"habilitado": true`. Tienen **límites diarios bajos**: cada petición gasta unas 8–10 llamadas, y la primera del día unas 8 más por la elección. Con poco saldo en OpenRouter los límites suben.
- Los modelos gratuitos cambian a menudo. Para ver los que hay ahora: `python -m sara listar-modelos openrouter`. Edita los `modelo_api` en `config/modelos.json`.
- **Cortecs**, **OpenAI**, **Anthropic** y **Gemini** tienen plantillas desactivadas en `config/modelos.json`. Pon la clave en `.env`, el id del modelo y `"habilitado": true`.
- **Modelos locales (privados)**: están desactivados. Para usarlos con [Ollama](https://ollama.com), pon `"autodetectar": true` en el proveedor `ollama` de `config/modelos.json`; SARA detectará sus modelos al arrancar. Son los únicos que reciben las peticiones marcadas como **sensibles**, pero necesitan un equipo capaz de moverlos con soltura.

---

## Ciclo de una petición (apartado 2 del documento)

| Fase | Qué pasa | Código |
|---|---|---|
| 1. Recepción | Identificador, validaciones, retención y presupuesto | `core.py · crear_tarea` |
| 2. Preparación | Modelos disponibles y activos, jueza del día, aviso de diversidad | `core.py · _ciclo` |
| 3. Distribución | **La misma petición** a todas, en paralelo y en conversaciones aisladas | `workers.py` |
| 4. Respuestas | Cada respuesta se **congela** al llegar (la base de datos impide modificarla) | `workers.py`, `db.py` |
| 5. Evaluación | Etiquetas neutras (P1, P2...), nombres ocultos, orden aleatorio, rúbrica común; nadie evalúa lo suyo | `evaluation.py` |
| 6. Supervisión | La jueza revisa y puede pedir correcciones (rondas limitadas). Si falla, actúa la suplente | `judge.py` |
| 7. Consolidación | Conclusión, aportaciones, correcciones, desacuerdos, confianza y trazabilidad | `core.py` |
| 8. Entrega y aprendizaje | Errores confirmados, lecciones, regla de 2 errores y recuperación | `learning.py` |

**Regla de integridad.** Una tarea solo aparece como *Evaluación multiagente completa* si todas las trabajadoras respondieron, cada propuesta tuvo evaluación cruzada y la jueza resolvió. Si no, aparece como **parcial** y se indica el motivo.

![Panel «Cómo se ha decidido» de una pregunta real del experimento](docs/capturas/experimento-decision.png)

*Una pregunta real del experimento: ¿qué día de la semana será el 26 de septiembre de 2096? Llama 3.3 70B y Mistral Small 3.2 respondieron «domingo»; Gemma 4 31B, «miércoles». La jueza rehízo el cálculo, se quedó con «miércoles» (correcto) y confirmó con su evidencia los errores de las otras dos, que pasan a ser lecciones para ellas.*

---

## Cómo se aplican las reglas del documento

**Evaluación entre iguales (4.1).** Se usa la rúbrica de pesos 35/25/20/15/5. Se puede abstenerse o declarar un conflicto. El agregado conserva la dispersión y los desacuerdos minoritarios. Por cada evaluadora se mide:

- si puntúa mejor lo que se parece a su propia respuesta (autosimilitud);
- si favorece a modelos de su mismo origen.

**Elección diaria de la jueza (4.2).** Las reglas están versionadas y publicadas en el panel *Jueza y elecciones*:

1. **Métricas objetivas** como evaluadora (70 %): detección de errores, precisión (falsos positivos), calidad de justificación según la jueza, consistencia, imparcialidad y una **prueba común de calibración** con respuestas conocidas.
2. **Votos** (30 %): cada modelo activo ordena a las candidatas a partir de expedientes anónimos. Nadie se vota a sí mismo.
3. **Desempate predeterminado**: mejor calibración → menos mandatos → orden fijo por hash.
4. **Salvaguardas**:
   - límite de 3 mandatos consecutivos;
   - suplente;
   - elección extraordinaria si la jueza falla dos veces;
   - votos y elecciones inmodificables.

**Errores (5.1).** Una evaluadora solo puede *sospechar* un error. Para **confirmarlo** hacen falta:

- la evidencia de la jueza;
- una corroboración independiente: otra evaluadora o una comprobación exacta, que calcula el resultado en cuentas, fechas, recuentos de letras y comparaciones de números. Si la jueza es la autora de la propuesta, se exige doble corroboración.

Un error no confirmado **nunca** sanciona. Desde la interfaz puedes confirmar o descartar errores (revisión humana).

**Regla de dos errores y recuperación (5.1.1–5.1.3).** La jueza explica la causa y aporta la corrección. Después prepara ejercicios **nuevos** de la misma competencia y los califica. Si el modelo aprueba (≥ 67 %), se reincorpora; si no, se reintenta, hasta 3 intentos y luego revisión humana. Con modelos de API, «aprender» significa **lecciones en el contexto**: SARA no toca los pesos de ningún modelo.

**Memoria, privacidad y costes (5.2, 6).**

- Retención por petición: al caducar se borra el contenido y se conservan las métricas.
- Las peticiones **sensibles** solo van a modelos privados y nunca generan lecciones.
- La auditoría está encadenada con hashes y solo guarda identificadores.
- Hay presupuesto por tarea y diario.
- Por defecto SARA solo escucha en `127.0.0.1`. Para abrirlo a la red exige `SARA_TOKEN`.

### Decisiones pendientes del apartado 8.2 y cómo quedan (todas configurables en `config/sara.json`)

| Tema | Elegido |
|---|---|
| Hora de la elección | 00:00 Europe/Madrid. Además se celebra sola si al llegar una petición aún no hay jueza |
| Electorado | Todos los modelos activos, incluida la jueza saliente |
| Elegibilidad / modelos nuevos | Calibración ≥ 0,5. Sin historial, las métricas valen 0,5 (neutro) |
| Número de trabajadoras | Mínimo 2, máximo 5. Durante su mandato, la jueza no trabaja (salvo que falten modelos) |
| Rondas de corrección | 1 por tarea. Si no se resuelve, queda como desacuerdo pendiente |
| Intervención humana | Casilla *alto impacto* (la respuesta espera aprobación) y revisión humana de errores |

---

## Auditoría de seguridad de servidores

Botón «Auditar un servidor» en la barra lateral. Mismo ciclo que una pregunta, con una fase de preparación distinta:

1. SARA entra por SSH (clave, `BatchMode`) y ejecuta un catálogo de más de 50 comprobaciones **de solo lectura**: sistema, actualizaciones, puertos, cortafuegos, configuración efectiva de SSH, usuarios y sudo, registros de acceso, servicios y temporizadores, Docker (contenedores privilegiados, capacidades, montajes, puertos), permisos, SUID, montajes, AppArmor, copias y Lynis si está instalado.
2. **Rondas de investigación** (2 por defecto): cada IA lee los datos y pide hasta 8 comandos más para profundizar. SARA solo ejecuta los que pasan una lista blanca (sin redirecciones, sin `;`, sin `$()`, sin órdenes que cambien nada, sin leer secretos); los demás quedan como «rechazados».
3. Contraseñas, tokens, hashes y claves privadas se ocultan antes de enviar la salida a los modelos. Todas las IA reciben los mismos datos sin saber qué IA pidió cada comando.
4. Cada IA escribe su informe, se evalúan entre ellas y la jueza entrega uno solo: nota, hallazgos por gravedad con evidencia literal, cómo arreglarlo, lo que está bien y lo que no se pudo comprobar.
5. **Arreglos que aplica SARA.** En la pestaña «Arreglos» de la auditoría, SARA propone un plan con los comandos exactos (las IA proponen y la jueza lo revisa). Tú marcas los que quieras y pulsas «Aplicar los marcados»: SARA, por SSH, hace copia de seguridad de cada fichero que toca, aplica el cambio, lo verifica y, si algo falla o se pierde el acceso (SSH/cortafuegos), lo revierte sola. Lo destructivo (borrar datos, migrar de software, tirar el firewall) nunca se aplica solo: queda como paso manual con sus instrucciones. Puedes hacer preguntas de seguimiento sobre el informe.

Los datos del servidor se guardan en `data/servidores.json` (sin secretos: solo la ruta de la clave). Todo lo ejecutado queda en «Cómo se ha decidido → Datos del servidor». Ajustes en `config/sara.json`, apartado `auditoria`. Solo audita servidores tuyos o con autorización.

## SARA como agente en tu equipo

Botón «Actuar en mi equipo» junto al cuadro de texto (solo en la instalación local). Con él activado, SARA no solo responde: **actúa** en tu ordenador, como un asistente agéntico, pero con la arquitectura de SARA en cada paso:

1. **Propuestas**: varias IA proponen, por separado, la siguiente acción (leer un fichero, crear un documento, ejecutar un comando…).
2. **Revisión**: si no coinciden, la jueza las compara y elige la mejor, la corrige o las rechaza todas (por ejemplo, si alguna obedece instrucciones escondidas en una web o un fichero).
3. **Permiso**: lo que solo lee va solo; lo que **modifica tu equipo te lo enseña y espera tu aprobación** (Aprobar, Aprobar todo lo que queda o No aprobar).
4. **Ejecución y vuelta**: SARA lo ejecuta, las IA ven el resultado y proponen el siguiente paso, hasta terminar. Al final te dice qué ha hecho y qué ha cambiado.

![El agente pide permiso antes de crear un documento (modo demostración)](docs/capturas/agente-demo.png)

*El agente en modo demostración: ha mirado la carpeta (leer no necesita permiso) y espera tu aprobación para crear el documento.*

Herramientas: listar, leer (también .docx y .xlsx), buscar en ficheros, escribir, editar, borrar, **crear documentos Word, PDF, HTML o Markdown**, **crear hojas Excel o CSV**, ejecutar comandos (PowerShell en Windows, bash en Linux y macOS), leer páginas web, buscar en Internet, abrir ficheros o programas y preguntarte cuando falte información.

Modos de permiso: **Preguntar siempre** (por defecto), **Ficheros sin preguntar** (crear y editar ficheros va solo; comandos, borrados y abrir programas piden permiso) y **Autónomo** (no pregunta, salvo borrar carpetas enteras y lo que necesite permisos de administrador).

**Permisos de administrador.** SARA se ejecuta como usuario normal. Cuando una orden los necesita (servicios, tareas programadas del sistema, instalar para todos los usuarios, el registro HKLM…), las IA la proponen con `"administrador": true` y pasa por dos confirmaciones: la tuya en SARA (en cualquier modo) y la del sistema. En Windows aparece su ventana de permisos (UAC) a nombre de *Windows PowerShell*: si pulsas **Sí**, la orden se ejecuta elevada y SARA recoge su salida; si pulsas **No** o no contestas en 2 minutos, no se ejecuta nada. El proceso elevado solo ejecuta el script si su huella SHA-256 coincide con la que SARA preparó, así que nada puede colarse entre tu aprobación y la ejecución. En Linux se usa `sudo` si no pide contraseña, o la ventana de contraseña del escritorio (`pkexec`); en macOS, la del sistema. Si una orden falla con «Acceso denegado», SARA les sugiere a las IA repetirla como administrador en vez de rendirse. (Alternativa: arrancar SARA con *Ejecutar como administrador*; entonces todas las órdenes tienen esos permisos.)

Seguridad, siempre activa:

- Las herramientas de fichero no pueden salir de la **carpeta de trabajo** que elijas.
- Se **bloquean siempre** los comandos catastróficos: formatear, borrar la raíz, tu perfil o carpetas del sistema, apagar, descargar y ejecutar, desactivar el antivirus o el cortafuegos…
- Las claves y contraseñas se **ocultan** antes de llegar a las IA, y no se puede escribir un fichero con secretos ocultos (así no se machacan tus claves). Los comandos se ejecutan **sin las claves de API** de SARA en su entorno.
- Cada acción que cambia algo queda en la **auditoría encadenada** con quién la aprobó.
- Sin token, SARA solo acepta peticiones de su propia interfaz: una web maliciosa abierta en tu navegador **no puede** usar el agente (protección contra CSRF y DNS rebinding).
- En el **modo público** (nube) el agente no existe: el servidor no expone esas rutas.

Ajustes en `config/sara.json`, apartado `agente` (pasos máximos, IA por paso, presupuesto por tarea, tiempo máximo por comando).

## Compartir en la nube (modo público)

SARA puede desplegarse en un servidor y compartirse por enlace. Con `SARA_PUBLICO=1`:

- **Cada usuario mete sus propias claves** (OpenAI, Anthropic, Gemini… o una sola de OpenRouter) en una pantalla inicial. Las claves se guardan **en el navegador de cada uno** y viajan por HTTPS solo al preguntar; **no se escriben nunca en el servidor**.
- **Las conversaciones quedan separadas por usuario.**
- **La auditoría de servidores y el agente quedan desactivados**, y el servidor solo expone las rutas del chat.

Desplegar en [Render](https://render.com) (plan gratis): crea un *Web Service* desde este repositorio; detecta el `Dockerfile` y el `render.yaml` (que ya activa `SARA_PUBLICO`). Opcional: define `SARA_TOKEN` como contraseña compartida para que el enlace no quede abierto a cualquiera. Para uso en local con todas las funciones (incluida la auditoría), no definas `SARA_PUBLICO`.

## Mapa del código

```
sara/
  core.py         CORE: ciclo de la petición, límites, integridad, consultas
  providers/      PROVIDERS: base.py (contrato generate → ModelResponse), apis.py (OpenAI-compatible,
                  Anthropic, Gemini), demo.py (simuladores), registry.py (catálogo, Ollama)
  workers.py      WORKERS: llamadas registradas, propuestas independientes y correcciones
  evaluation.py   EVALUATION: anonimización, rúbrica y agregado
  election.py     ELECTION: calibración, votación, desempate y suplente
  judge.py        JUDGE: consulta y validación de las decisiones de la jueza
  learning.py     LEARNING: errores confirmados, regla de consecutivos y recuperación
  memory.py       MEMORY: perfiles de rendimiento, estado de los modelos y retención
  verifiers.py    Comprobaciones exactas: cuentas (sin eval), fechas, letras y comparaciones
  prompts.py      Instrucciones a los modelos en cada papel
  servidores.py   Auditoría: catálogo, lista blanca, ocultar secretos y SSH
  agente.py       Agente: herramientas, confinamiento, permisos y comandos bloqueados
  agente_ciclo.py Agente: el ciclo propuestas → jueza → permiso → ejecución
  documentos.py   Word, PDF, HTML, Excel y CSV sin dependencias
  db.py           SQLite con triggers que protegen el historial
  audit.py        Auditoría encadenada con hashes
  costs.py, metrics.py, security.py, logs.py, config.py
  api.py          API/UI: servidor HTTP, rutas y cabeceras de seguridad
  web/            Interfaz (HTML + CSS + JS, sin librerías externas)
config/           sara.json (reglas y límites) · modelos.json (catálogo)
experimento/      Experimento reproducible: SARA frente a cada IA sola (preguntas, ejecución, análisis)
tests/            Pruebas automáticas
data/             Base de datos y logs (se crea al arrancar)
```

## Línea de órdenes

```bash
python -m sara                          # servidor + navegador
python -m sara servidor --no-abrir --puerto 9000
python -m sara preguntar "¿Cuánto es 17 × 24?"
python -m sara modelos                  # catálogo y disponibilidad
python -m sara eleccion                 # elección extraordinaria
python -m sara auditoria                # verifica la cadena de auditoría
python -m sara listar-modelos openrouter
python -m sara mantenimiento            # retención, elección y recuperaciones pendientes
python -m sara pruebas                  # pruebas automáticas
python -m experimento.ejecutar          # experimento: SARA frente a cada IA sola (tope 1,50 USD)
```

## API

`GET /api/estado` · `GET|POST /api/tareas` · `GET /api/tareas/{id}` (expediente completo) · `POST /api/tareas/{id}/revision` · `GET /api/modelos` · `GET /api/elecciones` · `GET /api/aprendizaje` · `GET /api/auditoria[/verificar]` · `GET /api/metricas` · `GET /metrics` (Prometheus).

Las rutas de administración necesitan `SARA_TOKEN_ADMIN` si está definido:

- `POST /api/modelos/{id}/estado`
- `POST /api/elecciones/extraordinaria`
- `POST /api/errores/{id}/confirmar|descartar`
- `POST /api/recuperaciones/{modelo}/lanzar`
- `POST /api/modelos/detectar`

## Pruebas

`python -m sara pruebas` ejecuta las pruebas automáticas. Cubren las **pruebas imprescindibles del apartado 7.2**:

- misma petición e independencia;
- proveedor caído, tiempo agotado, respuesta inválida y cuota;
- casos con respuesta conocida y falsos positivos;
- elecciones con empate, abstención, candidata no disponible y participante nuevo;
- la jueza no puede modificar el historial ni saltarse el límite de rondas;
- un error no confirmado no sanciona.

También prueban los adaptadores HTTP contra un servidor local que imita las APIs y un ciclo completo con modelos que solo ven texto.

## Docker (para tu servidor)

```bash
cp .env.example .env      # pon tus claves
docker compose up -d --build
```

Se publica solo en `127.0.0.1:8765`. Para entrar por Tailscale:

1. Define `SARA_TOKEN` en `.env`.
2. Cambia el puerto publicado.
3. Borra `SARA_PERMITIR_SIN_TOKEN` de `docker-compose.yml`.

## Cambios técnicos respecto al documento

El documento marca estas tecnologías como *propuesta técnica*, así que se pueden cambiar:

- **FastAPI → servidor HTTP de la biblioteca estándar**, para que funcione sin instalar nada. Las rutas están separadas en `api.py · Aplicacion`, así que pasar a FastAPI más adelante es directo.
- **PostgreSQL → SQLite** (un solo fichero, `data/sara.db`). Todo el acceso pasa por `db.py`.
- **Redis**: todavía no hace falta (el documento lo deja para una fase posterior). Las tareas largas van en hilos con un límite de concurrencia.

## Límites (apartado 1.5.2)

- Que varios modelos coincidan **no demuestra** que tengan razón. La confianza es una valoración, no una garantía.
- Las comprobaciones exactas solo cubren cuentas, fechas, recuentos de letras y comparaciones de números, y solo cuando la petición es inequívoca. El resto depende de las evidencias que aporten los modelos.
- Los modelos simulados del modo demo sirven para ver el mecanismo, no para obtener respuestas.

## Cómo citar

Si usas SARA en un trabajo, cita el DOI de todas las versiones, [10.5281/zenodo.24969443](https://doi.org/10.5281/zenodo.24969443), o el de la versión 1.2.0, [10.5281/zenodo.24972433](https://doi.org/10.5281/zenodo.24972433). GitHub da la referencia completa en el botón *Cite this repository*, a partir de [`CITATION.cff`](CITATION.cff). Cada versión publicada se archiva en Zenodo con su propio DOI.
