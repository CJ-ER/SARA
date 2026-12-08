# Relectura de esta ejecución con las comprobaciones de SARA 1.2.0

Esta ejecución se hizo con SARA 1.1.0, cuando las comprobaciones exactas no actuaban en ninguna pregunta del banco. Después se aplicaron las comprobaciones de la versión 1.2.0 a las 300 respuestas grabadas, sin volver a llamar a ningún modelo. Así se ve qué habrían dicho.

- **Cobertura.** Habrían actuado en 50 de las 60 preguntas: en todas salvo en los problemas con trampa.
- **Acuerdo con la corrección del experimento.** En esas 50 preguntas juzgan 250 respuestas (SARA y los cuatro modelos). Dicen «correcta» en 213, que el experimento da por buenas, e «incorrecta» en 35, que el experimento da por malas. En 2 respuestas equivocadas no dan veredicto. No hay ningún caso en que contradigan a la corrección.
- **Los dos fallos de SARA.** Las comprobaciones habrían marcado como incorrecta la conclusión de la jueza en las dos preguntas que SARA falló: la cuenta (616751 en vez de 616271) y el día de la semana (lunes en vez de martes). Con la versión 1.2.0, la jueza habría tenido que revisar su conclusión con la comprobación delante. Si hubiera insistido, SARA lo habría avisado y su confianza habría bajado del 100 % y del 95 % al 30 %.
- **Calibración.** Con la confianza que dio la jueza, la puntuación de Brier de esta ejecución es 0,0317. Con el ajuste de la versión 1.2.0, sería 0,0030 (0 es perfecto, más bajo es mejor). Es una estimación sobre las mismas respuestas que se usaron para diseñar el ajuste: la medición limpia es otra ejecución con preguntas nuevas (`../20261208-1157/`).
