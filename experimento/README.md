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

## Qué se compara

- **Cada IA sola**: su respuesta independiente. Las de las trabajadoras salen del propio SARA; el modelo que hace de jueza responde una vez más por su cuenta, con la misma instrucción, para tener también su respuesta en solitario.
- **Votación de las trabajadoras**: gana la respuesta más repetida; un empate cuenta como fallo.
- **SARA con jueza**: la respuesta final consolidada.
- **Alguna trabajadora acertó**: una cota superior (lo que lograría quien eligiera siempre la respuesta buena).

La corrección es automática y es la misma para todos: se lee la línea `RESPUESTA:` de cada texto (si falta, el último valor) y se compara con la respuesta calculada. El informe da el porcentaje de aciertos con su intervalo de confianza del 95 % (Wilson) y las comparaciones emparejadas con la prueba exacta de McNemar.

Detalles honestos del montaje:

- Para que todos los modelos respondan a todas las preguntas se desactiva la pausa automática de un modelo tras dos errores seguidos (en uso normal está activa). El resto de SARA funciona igual que siempre.
- El comprobador de cuentas de SARA (que calcula el resultado exacto cuando la petición es solo una cuenta) **no interviene**: las preguntas llevan una instrucción de formato y dejan de ser «solo una cuenta». Todas las respuestas son de los modelos.
- Las trabajadoras responden con su contexto normal de SARA, que incluye las **lecciones** de sus errores confirmados en preguntas anteriores de la misma ejecución; la respuesta sola del modelo que hace de jueza no las lleva. El informe dice cuántas respuestas llevaban lecciones (lo lee del contexto que SARA guarda con cada respuesta) y, si alguna las llevaba, el gráfico marca con † los modelos que respondieron por su cuenta.
- El experimento usa su propia base de datos dentro de su carpeta de resultados: no toca `data/` ni las conversaciones o estadísticas de tu SARA, y no lee `.env` (las claves las carga SARA como siempre).

## Cómo repetirlo

```bash
python -m experimento.ejecutar                 # 60 preguntas, 3 a la vez, tope de gasto 1,50 USD
python -m experimento.ejecutar --demo          # modelos simulados: comprueba el montaje sin coste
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
