# Comprobación independiente de la ejecución 20261208-0100

Hecha aparte del código de SARA, a partir de `preguntas.json`, `respuestas.jsonl` y la base de datos de la ejecución.

- **Respuestas correctas.** Las 60 se recalcularon desde el enunciado por otro camino (por ejemplo, el día de la semana contando días desde el 1 de enero de 1970 con NumPy, y los problemas con trampa resolviendo su ecuación): coinciden 60 de 60.
- **Corrección.** Las 300 respuestas (SARA y cada modelo en las 60 preguntas) se volvieron a puntuar con un lector escrito de nuevo: discrepa de la corrección de SARA en 0. Ninguna respuesta estaba vacía.
- **Cifras.** Aciertos, intervalos de Wilson y pruebas de McNemar recalculados con SciPy coinciden con `resumen.json`: mismos recuentos, intervalos iguales hasta la novena cifra decimal y mismos valores p.
  - SARA 58/60; mejor IA sola (Gemma 4 31B) 59/60; votación 55/60; alguna trabajadora acertó 60/60.
  - SARA frente a Gemma 4 31B: solo acierta SARA 0, solo Gemma 4 31B 1; p = 1,000.
  - SARA frente a la votación: solo acierta SARA 4, solo la votación 1; p = 0,375.
- **Lecciones.** 150 de 180 respuestas de trabajadora llevaban al menos una lección de SARA en su contexto (leído de la base de datos).
- **Gasto.** 0,2458 USD en 488 llamadas, de ellos 0,0043 USD en la elección de la jueza.
