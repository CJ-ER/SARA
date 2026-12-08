# Cambios

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/). Las versiones siguen [SemVer](https://semver.org/lang/es/).

## [1.2.0] — 2026-12-08

### Añadido

- **Más comprobaciones exactas.** Además de una cuenta suelta, SARA calcula por su cuenta el resultado de una cuenta dentro de una petición más larga («Calcula … y explica los pasos»), el día de la semana de una fecha, los días entre dos fechas, cuántas veces aparece una letra en una palabra y cuál de dos números es mayor. Se lo enseña a la jueza como evidencia. Solo actúa si la petición es inequívoca: con redondeos, otros números, fechas relativas, calendario juliano o tildes que cambian la letra, no comprueba nada. Y solo da un veredicto si la respuesta también es inequívoca.
- **La jueza no puede contradecir una comprobación exacta sin que SARA lo note.** Si su conclusión no coincide, SARA le pide que la revise una vez con la comprobación delante. Si insiste, SARA lo avisa y baja la confianza al 30 %.
- **Confianza ajustada con lo que se puede medir.** Sube al 95 % si una comprobación exacta confirma la conclusión. Sin comprobación, no puede pasar del acuerdo entre las respuestas independientes: 77 % si solo coinciden dos de tres. El panel «Cómo se ha decidido» muestra el ajuste y su motivo.
- Experimento: banco nuevo (semilla 20261209) sin ninguna pregunta del anterior, con palabras y problemas con trampa nuevos. El informe separa las preguntas con y sin comprobación exacta, cuenta las veces que la jueza revisó su conclusión y mide la calibración de la confianza (puntuación de Brier).

### Cambiado

- Si una respuesta tiene línea «RESPUESTA:», se juzga por esa línea y no por cualquier número del razonamiento.
- Un error que detecta una comprobación se registra con su nombre (día de la semana incorrecto, recuento de letras incorrecto…), no siempre como «resultado numérico incorrecto».

### Corregido

- El comprobador de cuentas reconoce el signo menos tipográfico (−) y no confunde una fecha (12/10/1492) con una división ni un número con separador de miles (1.234) con un decimal.

## [1.1.0] — 2026-12-08

### Añadido

- **SARA como agente en tu equipo** (botón «Actuar en mi equipo», solo en la instalación local). Cada paso es una acción: listar, leer, buscar, escribir, editar o borrar ficheros; crear documentos Word, PDF, HTML o Markdown y hojas Excel o CSV; ejecutar órdenes (PowerShell en Windows, bash en Linux y macOS); leer páginas web y buscar en Internet. Varias IA proponen el siguiente paso por separado; si coinciden se ejecuta y, si no, decide la jueza.
- **Modos de permiso** del agente: «Preguntar siempre» (por defecto), «Ficheros sin preguntar» y «Autónomo».
- **Órdenes como administrador**: doble confirmación, la tuya en SARA y la del sistema (UAC en Windows; `sudo` o `pkexec` en Linux; la ventana del sistema en macOS). El proceso elevado solo ejecuta el script si su huella SHA-256 coincide con la que preparó SARA, y la petición caduca a los 2 minutos.
- **Modo público** (nube): cada usuario usa sus propias claves, las conversaciones están aisladas y la jueza se elige entre los modelos de ese usuario.
- **Despliegue en servidor propio**: Docker Compose multiusuario con datos persistentes y guía para publicarlo con Tailscale.
- **Experimento reproducible** (`experimento/`): 60 preguntas con respuesta conocida en seis categorías; compara SARA con cada IA sola, con la votación de las trabajadoras y con la cota «alguna trabajadora acertó», con intervalos de Wilson y la prueba exacta de McNemar. Se lanza con `python -m experimento.ejecutar` o `experimento.bat`.
- `CITATION.cff` y `.zenodo.json` para citar el proyecto y archivar cada versión en Zenodo con su DOI.

### Cambiado

- Catálogo por defecto: cuatro modelos de pago muy baratos de cuatro empresas distintas. Los gratuitos siguen en el catálogo, desactivados.
- Al configurar, SARA comprueba que las claves funcionan; avisa del arranque en frío y de cuándo las IA no responden.
- Nuevo icono: nenúfares de Monet.

### Corregido

- Windows: si el puerto está reservado (`WinError 10013`) o lo usa otro programa, SARA prueba otras zonas de puertos y recuerda el que funciona, en vez de cerrarse.
- Agente en Windows: las órdenes de PowerShell van con `-EncodedCommand` y los errores se muestran como texto, sin XML.
- Modo público: el panel de la jueza muestra la jueza real del usuario.

### Seguridad

- El agente no puede salir de la carpeta de trabajo, bloquea siempre las órdenes catastróficas (formatear, borrar la raíz o el perfil, desactivar el antivirus o el cortafuegos…), oculta claves y contraseñas antes de enviarlas a las IA y ejecuta las órdenes sin las claves de API de SARA.
- Sin token, solo la propia interfaz de SARA puede usar el agente: protección frente a CSRF y DNS rebinding.

## [1.0.0] — 2026-12-04

Primera versión: respuestas independientes, evaluación cruzada anónima, jueza elegida cada día, aprendizaje a partir de errores confirmados, auditoría encadenada con huellas, auditoría de seguridad de servidores por SSH, interfaz web, API, línea de órdenes y modo demostración.

[1.2.0]: https://github.com/CJ-ER/SARA/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/CJ-ER/SARA/compare/78b30d8...v1.1.0
[1.0.0]: https://github.com/CJ-ER/SARA/commit/78b30d8
