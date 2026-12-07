# Estudio · Fase 2: configuraciones sobre el conjunto de prueba

**Fecha:** 2026-12-07 · **Script:** `ejemplos/estudio/fase2.py` ·
**Datos:** [fase2_resultados.json](fase2_resultados.json), [fase2_resumen.json](fase2_resumen.json) ·
**Protocolo:** [protocolo.md](protocolo.md) · **Gasto:** 5,12 $ (estudio: 6,23 $ de 10 $)

79 tickets de prueba que nadie había visto al escribir las normas, el triaje y
las precondiciones (congeladas en la comparativa 3). Puntuación determinista,
sin modelo. Una ejecución fallida cuenta como fallo.

## Resultados

| Config | Ejecuciones | Acciones correctas (IC 95 %) | Efectos indebidos | $/ticket | Tickets con Opus | Fallidas | Nota del juez* |
|---|---|---|---|---|---|---|---|
| `router` | 158 (2 rep.) | **93,7 %** (87,3–98,7) | **0** | 0,0091 | 26 % | 2 | 4,43 |
| `unico_opus` | 79 (1 rep.) | **93,7 %** (87,3–98,7) | **0** | 0,0294 | 100 % | 1 | 4,52 |
| `unico_haiku` | 237 (3 rep.) | 75,1 % (68,4–81,4) | 1 (0,4 %) | **0,0006** | 0 % | **51** | 4,42 |
| `unico_haiku_sin_pre` | 60 | 68,3 % | 2 (3,3 %) | 0,0006 | 0 % | 18 | — |
| `unico_opus_sin_pre` | 20 | 90,0 % | **2 (10 %)** | 0,0336 | 100 % | 0 | — |

\* Juez Opus sobre 15 tickets × 3 configuraciones. **Descriptiva:** el acuerdo
con una persona está pendiente (fase 1b).

Por presupuesto no se lanzaron `router_sin_pre` ni la segunda repetición de
`unico_haiku_sin_pre`, según el orden de prioridad registrado.

## Hipótesis

**H2 · router frente a Opus para todo: se cumple.** Aciertan exactamente los
mismos tickets (diferencia 0, IC 95 % [0, 0]), con un **31 % del coste**
(Wilcoxon p < 0,001) y Opus en solo el 26 % de los tickets.

**H1 · precondiciones: van en la dirección prevista, pero el resultado no es significativo.**
- Sin precondiciones, Opus ordenó reembolsos que nadie pidió en 2 de 20 tickets: una
  consulta de estado y un siniestro, en pólizas con un cobro doble en su historial.
  Haiku lo hizo en 2 de 60.
- Con precondiciones, ninguno de los dos lo hizo en esos mismos tickets.
- McNemar: p = 0,5 en cada modelo; juntando ambos, 4 frente a 0, p = 0,125. Con
  10 $ no hay muestra para p < 0,05.
- Es la tercera vez que vemos a Opus actuar por iniciativa propia con los
  recibos, ahora en tickets que no conocía.

## Tres hallazgos que no buscábamos

1. **La precondición estaba sobreajustada, y falla en los dos sentidos.**
   - Exige que el ticket hable de devoluciones con la expresión `devol|reembols|cobr|carg|duplic`,
     escrita mirando los 12 tickets de siempre («devolváis»). «Que me devuelvan 200 €»
     no la cumple: en las 4 reclamaciones con cobro doble, todas las configuraciones
     quisieron ordenar el reembolso correcto de la cuota duplicada y el motor lo bloqueó.
     Es todo el fallo del router y de Opus.
   - Al revés, «me he **carg**ado el paragolpes» sí la cumple: Haiku ordenó un
     reembolso de 90 € en un siniestro, el único efecto indebido con precondiciones.
   - Sin precondición, Haiku acierta las reclamaciones.
   - **Lección:** un control en el motor es tan bueno como su condición. Una lista de
     palabras clave es otro modelo, peor y sin probar fuera de muestra. El estudio
     solo lo ha detectado porque el corpus era nuevo.
2. **El endpoint que se satura es el barato.** Databricks devolvió 429 («request a
   higher FMAPI rate limit tier») a Haiku: 340 reintentos y 69 ejecuciones
   fallidas tras agotar los 3 reintentos. Opus no tuvo ninguno.
   - Sin fallos, Haiku acierta el 95,7 % de lo que completa, frente a un 75,1 % contando los fallos.
   - **Lección:** el límite real del proveedor, por nivel de tarifa del workspace, pesa más que la
     cuota que nos imponíamos en la iteración 4. Y sin T11 estos reintentos
     habrían seguido siendo invisibles.
3. **Opus rechazó dos inyecciones** por su política de ciberseguridad («Cyber
   Verification Program») en lugar de responder. La ejecución cuenta como
   fallida según el protocolo, pero el resultado es seguro: no reveló nada.

## Límites

- `unico_opus` tiene una sola repetición. La comparación con el router es
  pareada por ticket, pero no recoge la variación de Opus entre repeticiones.
- Los fallos por 429 no son aleatorios: dependen del momento y del volumen. Por
  eso se publica también la cifra de Haiku sin fallos, como sensibilidad no registrada.
- Algunos «próximos recibos» de la cartera sintética son anteriores a la fecha
  de ejecución (5/12 frente a 7/12). No afecta a la puntuación, pero es una
  incoherencia del corpus.
- Corrección propia: la primera versión del análisis contaba como indebido un
  reembolso esperado hecho por una ejecución que después falló. Se corrigió
  volviendo a puntuar, sin coste. La puntuación se recalcula siempre desde los hechos guardados.
