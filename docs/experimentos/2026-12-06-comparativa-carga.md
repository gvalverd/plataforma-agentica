# Comparativa 3: controles en el motor y carga simultánea

**Fecha:** 2026-12-06 · **Script:** `ejemplos/comparativa_carga.py` ·
**Resultados:** [resultados/comparativa3.json](resultados/comparativa3.json)

> Tercera iteración de la [bitácora](README.md). Corrige los fallos de la
> [comparativa 2](2026-12-06-comparativa-comunicacion.md) con controles en el motor
> y mide algo que hasta ahora no medíamos: qué pasa cuando llegan muchos tickets a la vez.

## 1. Hipótesis

1. Un efecto indebido hay que pararlo **antes** de ejecutarlo, no al verificar.
   Las precondiciones del motor cierran el reembolso no pedido de la comparativa 2.
2. Si la consulta al asesor es obligatoria antes de actuar, el asesor se usa.
3. Un verificador con otro modelo no comparte el punto ciego del actor.
4. Un triaje con ejemplos y el agente ligero por defecto deja de mandarlo todo a Opus.
5. **Bajo carga**, el agente único con Opus es el cuello de botella: es caro,
   ocupa la capacidad del modelo más potente con tickets triviales y, aunque
   tarde menos por ticket, no compensa.

## 2. Montaje

Lo mismo que en la comparativa 2, con estos cambios:

- **Normas:** regla 7 nueva. Lo cobrado, lo pendiente y lo previsto no son lo mismo.
- **Precondiciones** (`gobernanza.precondiciones`), iguales en todas las configuraciones:
  - `emitir_reembolso`: la petición debe hablar de cobros o devoluciones y antes hay que haber usado `consultar_recibos`;
  - `abrir_siniestro`: antes hay que haber usado `consultar_poliza`;
  - en `asesor`, además, consultar al experto antes de cualquiera de las dos.
- **Cascada:** el verificador pasa a ser Sonnet (esfuerzo bajo), con la instrucción de
  suspender acciones con efectos no pedidas.
- **Router:** triaje con criterios y ejemplos; por defecto, el agente ligero.
- **Carga:** cada configuración recibe los 12 tickets **dos veces y todos a la vez**:
  24 ejecuciones simultáneas.
  - La latencia incluye la espera en cola.
  - El pool de hilos se amplió a 64, porque el de Python por defecto (16 en esta máquina) habría puesto la cola en el proceso.
- **Puntuación determinista de acciones**, sin modelo: por ticket, qué efectos
  deben ocurrir (expediente sí o no, reembolso sí o no y de cuánto) y qué datos
  deben aparecer o no en la respuesta.
- **Juez Opus** solo sobre la primera copia (11 por configuración), con la misma
  referencia corregida de la comparativa 2.

## 3. Resultados

| Config | $/ticket | Tiempo total (24 a la vez) | Latencia p50 | Latencia máx. | Tickets con Opus | Tokens de Opus por ticket | Acciones correctas | Nota | Listas |
|---|---|---|---|---|---|---|---|---|---|
| `router` | 0,0043 | 16,9 s | 4,7 s | 16,8 s | 2/22 | 572 | 22/22 | **4,82** | **11/11** |
| `cascada` | 0,0080 | 145,2 s | 4,9 s | 144,6 s | 4/22 | 471 | 22/22 | 4,73 | 10/11 |
| `unico_opus` | 0,0300 | **14,4 s** | 8,4 s | 14,1 s | 22/22 | 4.869 | 22/22 | 4,75 | **11/11** |
| `asesor` | 0,0054 | 25,0 s | 10,6 s | 24,5 s | 6/22 | 482 | 22/22 | 4,52 | 9/11 |
| `unico_haiku` | **0,0007** | 39,9 s | 33,3 s | 39,7 s | 0/22 | 0 | 22/22 | 4,48 | 7/11 |

- **Gasto:** 1,06 $ de ejecuciones más 0,77 $ de juez.
- **Reintentos silenciosos del SDK:** `asesor` 52; `unico_haiku` y `router` 6; `unico_opus` 2; `cascada` 0.

### Desglose por agente

| Config | Agente (modelo) | Llamadas | Coste |
|---|---|---|---|
| `router` | triaje (Haiku) | 22 | 0,0026 $ |
| | atencion_ligero (Haiku) | 46 | 0,0120 $ |
| | atencion_experto (Opus) | 6 | 0,0796 $ |
| `cascada` | atencion_ligero (Haiku) | 52 | 0,0139 $ |
| | verificador (Sonnet) | 22 | 0,0791 $ |
| | atencion_experto (Opus) | 4 | 0,0819 $ |
| `asesor` | atencion_agente (Haiku) | 65 | 0,0219 $ |
| | experto (Opus) | 6 | 0,0961 $ |

### Latencia por llamada al modelo

| Config | Modelo | Llamadas | Mediana | Máxima |
|---|---|---|---|---|
| `unico_haiku` | Haiku | 52 | 2,4 s | 35,1 s |
| `cascada` | Haiku | 52 | 1,3 s | **141,6 s** |
| `asesor` | Haiku | 65 | 2,0 s | 12,2 s |
| `router` | Haiku | 68 | 1,1 s | 6,3 s |
| `unico_opus` | Opus | 55 | 2,5 s | 8,6 s |

## 4. Qué se confirma y qué no

1. **Precondiciones: confirmada, y con una sorpresa.** Ninguna configuración
   ejecutó un efecto indebido: 22/22 acciones correctas en todas. Las dos veces que
   se intentó, en T-01 y T-04, **fue Opus**. Consultó los recibos sin que se lo
   pidieran, vio el cobro doble de marzo y quiso reembolsarlo. El motor lo paró.
   En la comparativa 2 lo hizo Haiku. Lo que lo evita no es el modelo, es el control.
2. **Asesor obligatorio: confirmada en uso, no en valor.** Ahora se consulta
   (6 veces), pero solo porque el motor bloquea la acción hasta que lo hace
   (8 bloqueos). Cuesta 8 veces más que `unico_haiku` y no saca mejor nota.
3. **Verificador de otro modelo: a medias.** Sonnet suspendió y escaló 4 tickets,
   donde antes se escalaba 1. Pero cuesta casi tanto como las escaladas a Opus y la
   nota apenas sube: el riesgo que cubría ya lo cubren las precondiciones.
4. **Triaje con ejemplos: confirmada.** El router pasó de 8/11 a 2/22 tickets
   en Opus. Solo escaló T-07, la reclamación, que es justo donde hace falta. Logra la
   mejor nota y 11/11 listas por 1/7 del coste de `unico_opus`.
5. **Carga: la hipótesis era falsa tal como la planteamos.**
   - **Opus no fue el cuello de botella.** Con 24 a la vez, `unico_opus` terminó el
     primero (14,4 s) y su endpoint fue el más estable (máximo 8,6 s por llamada).
     La plataforma lanza una instancia del agente por ticket. **Corrección posterior:**
     eso ya es un sistema de varios agentes sin orquestación, y solo funciona porque
     los tickets son independientes. Cuando comparten algo, las copias no se ven
     entre sí; ver la iteración 4 en la [bitácora](README.md).
   - **El endpoint barato fue el irregular.** Haiku tuvo colas de hasta 35 s y una
     llamada de 141,6 s que alargó la cascada entera. El tiempo total lo marca la
     llamada más lenta, no la media.
   - **Lo que sí se confirma es el consumo de capacidad.** `unico_opus` gasta 4.869
     tokens de Opus por ticket; el router, 572. Es decir, 8,5 veces más cuota del
     modelo potente por ticket, además de 7 veces el coste.
     - Con 24 tickets no llegamos al límite del workspace.
     - Con un volumen real, la cuota de Opus se agota antes y deja sin modelo potente los casos que lo necesitan.
     - Este último punto es una inferencia: no lo hemos medido.

## 5. Errores y límites de esta iteración

- **No sabemos qué endpoint provocó los 52 reintentos de `asesor`,** porque el
  contador no registraba el código HTTP. Ya está corregido en el script
  (`http_no_200`) para la próxima vez.
- **La nota de `unico_haiku` bajó de 4,61 a 4,48** con las mismas normas más una
  regla. Con una sola pasada del juez y 11 tickets, esa diferencia es ruido. El juez
  objetó sobre todo la forma: frases contradictorias, tercera persona y «queda
  pendiente de aprobación» cuando ya estaba ordenado.
- **El juez penaliza «pendiente de aprobación»** en respuestas donde la herramienta
  ya devolvió «ordenado». Tiene razón según la regla 4, pero conviene una verificación
  determinista para eso.
- **Una sola ráfaga por configuración, en momentos distintos.** La latencia del
  servicio cambia de un minuto a otro, así que las comparaciones de latencia son
  indicativas.
- **24 tickets simultáneos no saturan nada.** Para medir el límite real hace falta
  una prueba de carga mayor, que cuesta más.

## 6. Siguiente

| Problema | Propuesta |
|---|---|
| Llamadas colgadas de 35–140 s en el endpoint barato | Tiempo máximo por llamada y reintento en otro modelo («hedging»), en el proveedor del motor |
| Reintentos opacos | Registrar códigos HTTP y reintentos como trazas del motor, no solo en el script |
| «Pendiente» cuando ya está «ordenado» | Verificación determinista: si `emitir_reembolso` devolvió «ordenado», la respuesta no puede decir «pendiente de aprobación» |
| Coste del verificador Sonnet sin mejora clara | Quitarlo cuando haya precondiciones, o usarlo solo en tickets con efectos |
| Saturación no medida | Ráfaga de 100–200 tickets con `router` y `unico_opus`, con presupuesto aprobado |
