# Experimento: ¿acierta SARA más que cada IA por separado?

Ejecución `20261208-1157` · 2026-12-08T11:57:16+01:00 · SARA 1.2.0

## Resultado

60 preguntas · SARA 60/60 (100,0 %) · mejor IA sola, Gemma 4 31B: 59/60 (98,3 %) · votación 57/60 (95,0 %).

| Sistema | Aciertos | % | IC 95 % | Coste medio por pregunta | Tiempo medio | Con línea «RESPUESTA:» |
|---|---|---|---|---|---|---|
| SARA (con jueza) | 60/60 | 100,0 % | 94,0 % – 100,0 % | 0,0037 USD | 38,1 s | 100,0 % |
| Votación de las trabajadoras | 57/60 | 95,0 % | 86,3 % – 98,3 % | — | — | — |
| Gemma 4 31B | 59/60 | 98,3 % | 91,1 % – 99,7 % | 0,0002 USD | 1,3 s | 100,0 % |
| Qwen3 235B 2507 | 57/60 | 95,0 % | 86,3 % – 98,3 % | 0,0002 USD | 6,1 s | 100,0 % |
| Mistral Small 3.2 | 48/60 | 80,0 % | 68,2 % – 88,2 % | 0,0002 USD | 6,5 s | 100,0 % |
| Llama 3.3 70B | 44/60 | 73,3 % | 61,0 % – 82,9 % | 0,0007 USD | 0,9 s | 100,0 % |
| Alguna trabajadora acertó | 60/60 | 100,0 % | 94,0 % – 100,0 % | — | — | — |

«Alguna trabajadora acertó» es una cota: el máximo que podría lograr quien eligiera siempre la respuesta buena entre las de las trabajadoras.

## Comparaciones emparejadas

Misma pregunta, dos sistemas: cuántas veces acierta solo uno de los dos (prueba exacta de McNemar).

| Comparación | Solo acierta el primero | Solo acierta el segundo | p |
|---|---|---|---|
| SARA (con jueza) frente a Gemma 4 31B | 1 | 0 | 1,000 |
| SARA (con jueza) frente a Votación de las trabajadoras | 3 | 0 | 0,250 |

Un p mayor que 0,05 indica que la diferencia puede deberse al azar con este número de preguntas.

## Por categoría

| Categoría | SARA (con jueza) | Votación de las trabajadoras | Gemma 4 31B | Qwen3 235B 2507 | Mistral Small 3.2 | Llama 3.3 70B |
|---|---|---|---|---|---|---|
| Aritmética de varios pasos | 10/10 | 10/10 | 9/10 | 8/10 | 10/10 | 3/10 |
| Contar letras | 10/10 | 10/10 | 10/10 | 10/10 | 6/10 | 8/10 |
| Día de la semana de una fecha | 10/10 | 8/10 | 10/10 | 9/10 | 5/10 | 6/10 |
| Días entre dos fechas | 10/10 | 9/10 | 10/10 | 10/10 | 7/10 | 8/10 |
| Comparar y restar decimales | 10/10 | 10/10 | 10/10 | 10/10 | 10/10 | 9/10 |
| Problemas con trampa | 10/10 | 10/10 | 10/10 | 10/10 | 10/10 | 10/10 |

## Comprobaciones exactas

SARA calculó la respuesta exacta en 50 de 60 preguntas (Aritmética de varios pasos 10/10, Contar letras 10/10, Día de la semana de una fecha 10/10, Días entre dos fechas 10/10, Comparar y restar decimales 10/10, Problemas con trampa 0/10) y se la enseñó a la jueza como evidencia. Las respuestas «solas» de cada modelo no pasan por ellas.

| Sistema | Con comprobación exacta | Sin comprobación |
|---|---|---|
| SARA (con jueza) | 50/50 | 10/10 |
| Votación de las trabajadoras | 47/50 | 10/10 |
| Gemma 4 31B | 49/50 | 10/10 |

La conclusión de la jueza no contradijo ninguna comprobación exacta.

## Calibración y funcionamiento

- Confianza media que declara SARA cuando acierta: 100,0 %; cuando falla: —.
- Error de calibración de la confianza (puntuación de Brier; 0 es perfecto, más bajo es mejor): SARA 0,000.
- Jueza en las preguntas: Qwen3 235B 2507 (60).
- Preguntas en las que SARA no dio respuesta: 0.
- Gasto total del experimento: 0,2368 USD en 488 llamadas (elección de la jueza: 0,0042 USD).

## Método

- 60 preguntas en 6 categorías, generadas por código con su respuesta calculada (experimento/preguntas.py, semilla fija). Ninguna respuesta se escribió a mano.
- Cada pregunta pasa por SARA completo: respuestas independientes, evaluación cruzada anónima y jueza.
- «IA sola» es la respuesta independiente de cada modelo: la de las trabajadoras sale del propio SARA y el modelo que hace de jueza responde una vez más por su cuenta con la misma instrucción.
- Las trabajadoras responden con el contexto normal de SARA, que incluye las lecciones de sus errores confirmados en preguntas anteriores de esta misma ejecución: 158 de 180 respuestas de trabajadora llevaban al menos una. La respuesta sola del modelo que hace de jueza no lleva lecciones.
- La corrección es automática: se lee la línea «RESPUESTA:» de cada texto (o, si falta, el último valor) y se compara con la respuesta calculada. La misma regla vale para todos los sistemas.
- Para comparar en igualdad se desactivó la pausa automática de un modelo tras errores seguidos; el resto de SARA funciona como en uso normal.
- Las comprobaciones exactas de SARA (cuentas, calendario, recuento de letras y comparación de números) actuaron en 50 de 60 preguntas, igual que en uso normal: calculan el resultado y se lo enseñan a la jueza. Cubren gran parte de este banco porque sus categorías son, a propósito, de respuesta calculable; en preguntas de otro tipo actúan mucho menos. En «Problemas con trampa» no actúan: ahí todo depende de los modelos y de la jueza.
- Modelos: Gemma 4 31B, Llama 3.3 70B, Mistral Small 3.2, Qwen3 235B 2507.
