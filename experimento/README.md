# Experimento: ¿acierta SARA más que cada IA por separado?

La pregunta de la que nació SARA es si se puede **cuantificar el error** que comete una IA. Este experimento la aplica a SARA misma: mide, sobre preguntas con respuesta conocida, cuántas acierta cada modelo por su cuenta, cuántas acierta una votación simple entre ellos y cuántas acierta SARA completo (respuestas independientes, evaluación cruzada anónima y jueza).

## Qué se pregunta

60 preguntas en 6 categorías (10 de cada), elegidas porque los modelos de lenguaje fallan en ellas con cierta frecuencia y porque su respuesta se puede comprobar sin ambigüedad:

| Categoría | Ejemplo |
|---|---|
| Aritmética de varios pasos | Calcula 646 × 294 − 1515 + 648. |
| Contar letras | ¿Cuántas veces aparece la letra «r» en «ferrocarrilero»? |
| Día de la semana | ¿Qué día de la semana fue (o será) el 2 de junio de 1810? |
| Días entre fechas | Si hoy es 18 de abril de 2025, ¿cuántos días faltan para el 11 de noviembre de 2025? |
| Decimales | ¿Qué número es mayor: 9,6 o 9,28? · Calcula 1,6 − 1,27. |
| Problemas con trampa | Un cuaderno y un lápiz cuestan 1,30 €; el cuaderno cuesta 1,00 € más que el lápiz… |

**Ninguna respuesta correcta está escrita a mano**: las calcula `preguntas.py` (con una semilla fija, así que el banco es siempre el mismo) y las pruebas de `tests/test_experimento.py` las vuelven a comprobar por otro camino (por ejemplo, el día de la semana con la congruencia de Zeller en lugar de la librería de fechas).

Con la semilla de la primera ejecución (20261208) salen los enunciados clásicos de letras y de problemas con trampa. Con cualquier otra salen otras palabras y las mismas trampas con otros objetos y otros números. Por defecto se usa 20261209: un banco sin ninguna pregunta de la primera ejecución.

## Resultados publicados

| Ejecución | Versión de SARA | Banco | SARA | Mejor IA sola | Votación |
|---|---|---|---|---|---|
| [`20261208-0100`](resultados/20261208-0100/informe.md) | 1.1.0 | semilla 20261208 | 58/60 | 59/60 (Gemma 4 31B) | 55/60 |
| [`20261208-1157`](resultados/20261208-1157/informe.md) | 1.2.0 | semilla 20261209 | 60/60 | 59/60 (Gemma 4 31B) | 57/60 |

Cada carpeta publicada lleva además `verificacion.md`, una comprobación independiente de las cifras. La primera lleva también `relectura-1.2.0.md`: qué habrían dicho las comprobaciones exactas de la versión 1.2.0 sobre sus respuestas.

## Qué se compara

- **Cada IA sola**: su respuesta independiente. Las de las trabajadoras salen del propio SARA; el modelo que hace de jueza responde una vez más por su cuenta, con la misma instrucción, para tener también su respuesta en solitario.
- **Votación de las trabajadoras**: gana la respuesta más repetida; un empate cuenta como fallo.
- **SARA con jueza**: la respuesta final consolidada.
- **Alguna trabajadora acertó**: una cota superior (lo que lograría quien eligiera siempre la respuesta buena).

La corrección es automática y es la misma para todos: se lee la línea `RESPUESTA:` de cada texto (si falta, el último valor) y se compara con la respuesta calculada. El informe da el porcentaje de aciertos con su intervalo de confianza del 95 % (Wilson) y las comparaciones emparejadas con la prueba exacta de McNemar.

Detalles honestos del montaje:

- Para que todos los modelos respondan a todas las preguntas se desactiva la pausa automática de un modelo tras dos errores seguidos (en uso normal está activa). El resto de SARA funciona igual que siempre.
- Desde la versión 1.2.0, las **comprobaciones exactas** de SARA (cuentas, calendario, recuento de letras y comparación de números) actúan como en uso normal: calculan el resultado y se lo enseñan a la jueza. En este banco cubren 50 de las 60 preguntas porque sus categorías son, a propósito, de respuesta calculable; en preguntas de otro tipo actúan mucho menos. Las respuestas «solas» de los modelos no pasan por ellas. El informe separa las preguntas con y sin comprobación. En la primera ejecución (SARA 1.1.0) no actuaron en ninguna pregunta.
- Las trabajadoras responden con su contexto normal de SARA, que incluye las **lecciones** de sus errores confirmados en preguntas anteriores de la misma ejecución; la respuesta sola del modelo que hace de jueza no las lleva. El informe dice cuántas respuestas llevaban lecciones (lo lee del contexto que SARA guarda con cada respuesta) y, si alguna las llevaba, el gráfico marca con † los modelos que respondieron por su cuenta.
- El experimento usa su propia base de datos dentro de su carpeta de resultados: no toca `data/` ni las conversaciones o estadísticas de tu SARA, y no lee `.env` (las claves las carga SARA como siempre).

## Cómo repetirlo

```bash
python -m experimento.ejecutar                 # 60 preguntas, 3 a la vez, tope de gasto 1,50 USD
python -m experimento.ejecutar --demo          # modelos simulados: comprueba el montaje sin coste
python -m experimento.ejecutar --semilla 20261208   # el banco de la primera ejecución
python -m experimento.analizar experimento/resultados/<carpeta>   # rehace el informe
```

En Windows basta con hacer doble clic en `experimento.bat`. Cada ejecución deja en `experimento/resultados/<fecha>/`:

| Fichero | Contenido |
|---|---|
| `preguntas.json` | El banco con sus respuestas correctas |
| `meta.json` | Fecha, versión de SARA, modelos y ajustes |
| `respuestas.jsonl` | Por pregunta: el texto completo de cada modelo y de SARA, lo que se leyó, si acertó, coste y tiempo |
| `informe.md` | El informe con todas las tablas |
| `resumen.json` | Las mismas cifras en formato de datos |
| `grafico.svg`, `grafico-en.svg` | Aciertos con su intervalo de confianza |
