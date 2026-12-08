# Comprobación independiente de la ejecución 20261208-1157

Hecha aparte del código de SARA, a partir de `preguntas.json`, `respuestas.jsonl` y la base de datos de la ejecución.

- **Banco nuevo.** Semilla 20261209: ninguna de las 60 preguntas estaba en el banco del primer experimento. Las de contar letras usan otras palabras y los problemas con trampa, otros objetos y otros números.
- **Respuestas correctas.** Las 60 se recalcularon desde el enunciado por otro camino: el día de la semana contando días desde el 1 de enero de 1970 con NumPy, los días entre fechas restando fechas de NumPy, los decimales con `Decimal` y cada problema con trampa con su ecuación. Coinciden 60 de 60.
- **Corrección.** Las 300 respuestas (SARA y cada modelo en las 60 preguntas) se volvieron a puntuar con un lector escrito de nuevo. Discrepa de la corrección del experimento en 0.
- **Cifras.** Los aciertos, los intervalos de Wilson y las pruebas de McNemar, recalculados con SciPy, coinciden con `resumen.json`: los mismos recuentos, los intervalos iguales hasta la octava cifra decimal y los mismos valores p.
  - SARA 60/60; la mejor IA sola (Gemma 4 31B), 59/60; la votación, 57/60; alguna trabajadora acertó, 60/60.
  - SARA frente a Gemma 4 31B: solo acierta SARA en 1 pregunta y solo Gemma en 0; p = 1,000.
  - SARA frente a la votación: solo acierta SARA en 3 y solo la votación en 0; p = 0,250.
- **Dónde falló la votación.** En tres preguntas, las tres con comprobación exacta. En un día de la semana, dos trabajadoras coincidieron en el mismo día equivocado. En otro día de la semana y en una de días entre fechas, las tres dieron respuestas distintas. SARA acertó las tres.
- **La jueza respondiendo sola.** Qwen3 235B 2507 hizo de jueza en las 60 preguntas. Respondiendo por su cuenta falló 3 (dos cuentas y un día de la semana). Como jueza, con las comprobaciones delante, no falló ninguna.
- **Comprobaciones exactas.** Actuaron en 50 preguntas: las 10 de cada categoría, salvo los problemas con trampa. La jueza no contradijo ninguna, así que no tuvo que revisar ninguna conclusión: sus 60 decisiones son «resolver».
- **Confianza.** SARA declaró un 100 % en las 60 preguntas y acertó las 60. No hubo ningún ajuste de la confianza y la puntuación de Brier es 0. Esta ejecución no pone a prueba ese ajuste; la relectura de la primera ejecución sí lo hace (`../20261208-0100/relectura-1.2.0.md`).
- **Lecciones.** 158 de 180 respuestas de trabajadora llevaban al menos una lección de SARA en su contexto (leído de la base de datos).
- **Gasto.** 0,2368 USD en 488 llamadas, de ellos 0,0042 USD en la elección de la jueza.
