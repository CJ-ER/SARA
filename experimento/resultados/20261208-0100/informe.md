# Experimento: ¿acierta SARA más que cada IA por separado?

Ejecución `20261208-0100` · 2026-12-08T01:00:59+01:00 · SARA 1.1.0

## Resultado

60 preguntas · SARA 58/60 (96,7 %) · mejor IA sola, Gemma 4 31B: 59/60 (98,3 %) · votación 55/60 (91,7 %).

| Sistema | Aciertos | % | IC 95 % | Coste medio por pregunta | Tiempo medio | Con línea «RESPUESTA:» |
|---|---|---|---|---|---|---|
| SARA (con jueza) | 58/60 | 96,7 % | 88,6 % – 99,1 % | 0,0037 USD | 43,7 s | 100,0 % |
| Votación de las trabajadoras | 55/60 | 91,7 % | 81,9 % – 96,4 % | — | — | — |
| Gemma 4 31B | 59/60 | 98,3 % | 91,1 % – 99,7 % | 0,0002 USD | 1,6 s | 100,0 % |
| Qwen3 235B 2507 | 53/60 | 88,3 % | 77,8 % – 94,2 % | 0,0003 USD | 9,9 s | 98,3 % |
| Mistral Small 3.2 | 47/60 | 78,3 % | 66,4 % – 86,9 % | 0,0001 USD | 7,3 s | 95,0 % |
| Llama 3.3 70B | 46/60 | 76,7 % | 64,6 % – 85,6 % | 0,0007 USD | 1,0 s | 98,3 % |
| Alguna trabajadora acertó | 60/60 | 100,0 % | 94,0 % – 100,0 % | — | — | — |

«Alguna trabajadora acertó» es una cota: el máximo que podría lograr quien eligiera siempre la respuesta buena entre las de las trabajadoras.

## Comparaciones emparejadas

Misma pregunta, dos sistemas: cuántas veces acierta solo uno de los dos (prueba exacta de McNemar).

| Comparación | Solo acierta el primero | Solo acierta el segundo | p |
|---|---|---|---|
| SARA (con jueza) frente a Gemma 4 31B | 0 | 1 | 1,000 |
| SARA (con jueza) frente a Votación de las trabajadoras | 4 | 1 | 0,375 |

Un p mayor que 0,05 indica que la diferencia puede deberse al azar con este número de preguntas.

## Por categoría

| Categoría | SARA (con jueza) | Votación de las trabajadoras | Gemma 4 31B | Qwen3 235B 2507 | Mistral Small 3.2 | Llama 3.3 70B |
|---|---|---|---|---|---|---|
| Aritmética de varios pasos | 9/10 | 10/10 | 10/10 | 8/10 | 10/10 | 5/10 |
| Contar letras | 10/10 | 8/10 | 10/10 | 10/10 | 6/10 | 5/10 |
| Día de la semana de una fecha | 9/10 | 7/10 | 9/10 | 6/10 | 2/10 | 7/10 |
| Días entre dos fechas | 10/10 | 10/10 | 10/10 | 9/10 | 9/10 | 9/10 |
| Comparar y restar decimales | 10/10 | 10/10 | 10/10 | 10/10 | 10/10 | 10/10 |
| Problemas con trampa | 10/10 | 10/10 | 10/10 | 10/10 | 10/10 | 10/10 |

## Dónde falló SARA

Cada pregunta que SARA falló, con lo que respondió cada modelo por separado (T: trabajadora, cuya respuesta vio la jueza; S: respuesta sola, fuera de SARA).

| Pregunta | Correcta | SARA (confianza) | Respuestas de los modelos |
|---|---|---|---|
| Calcula 783 × 793 − 5332 + 684. | 616271 | 616751 (100,0 %) | Llama 3.3 70B (T): 616751, Gemma 4 31B (T): 616271, Mistral Small 3.2 (T): 616271, Qwen3 235B 2507 (S): 616171 |
| ¿Qué día de la semana fue (o será) el 21 de febrero de 2062? | martes | lunes (95,0 %) | Mistral Small 3.2 (T): jueves, Llama 3.3 70B (T): martes, Gemma 4 31B (T): lunes, Qwen3 235B 2507 (S): martes |

## Calibración y funcionamiento

- Confianza media que declara SARA cuando acierta: 99,9 %; cuando falla: 97,5 %.
- Jueza en las preguntas: Qwen3 235B 2507 (60).
- Preguntas en las que SARA no dio respuesta: 0.
- Gasto total del experimento: 0,2458 USD en 488 llamadas (elección de la jueza: 0,0043 USD).

## Método

- 60 preguntas en 6 categorías, generadas por código con su respuesta calculada (experimento/preguntas.py, semilla fija). Ninguna respuesta se escribió a mano.
- Cada pregunta pasa por SARA completo: respuestas independientes, evaluación cruzada anónima y jueza.
- «IA sola» es la respuesta independiente de cada modelo: la de las trabajadoras sale del propio SARA y el modelo que hace de jueza responde una vez más por su cuenta con la misma instrucción.
- Las trabajadoras responden con el contexto normal de SARA, que incluye las lecciones de sus errores confirmados en preguntas anteriores de esta misma ejecución: 150 de 180 respuestas de trabajadora llevaban al menos una. La respuesta sola del modelo que hace de jueza no lleva lecciones.
- La corrección es automática: se lee la línea «RESPUESTA:» de cada texto (o, si falta, el último valor) y se compara con la respuesta calculada. La misma regla vale para todos los sistemas.
- Para comparar en igualdad se desactivó la pausa automática de un modelo tras errores seguidos; el resto de SARA funciona como en uso normal.
- El comprobador de cuentas de SARA no interviene (las preguntas llevan una instrucción de formato y no son «solo una cuenta»): todas las respuestas son de los modelos.
- Modelos: Gemma 4 31B, Llama 3.3 70B, Mistral Small 3.2, Qwen3 235B 2507.
