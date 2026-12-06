# Bitácora de experimentos: cómo repartir el trabajo entre agentes y modelos

> El relato de lo que creíamos, lo que medimos y en qué nos equivocamos, en orden.
> Cada iteración tiene su registro detallado; aquí va el hilo. Todo se ejecutó
> contra Claude real (Haiku, Sonnet y Opus 5.5 servidos por Databricks) sobre el
> mismo caso: atención al cliente de una aseguradora con datos sintéticos.
> Los costes son tokens medidos × precio de lista de Anthropic.

| # | Fecha | Hipótesis | Veredicto | Registro |
|---|---|---|---|---|
| 1 | 2026-12-06 | Un equipo de especialistas con el modelo justo para cada tarea es más barato y mejor que un modelo grande para todo | **Falsa** | [comparativa-modelos](2026-12-06-comparativa-modelos.md) |
| 2 | 2026-12-06 | Con un solo conocimiento compartido, un modelo barato que escala al caro cuando duda iguala la calidad por mucho menos | **Cierta en coste, a medias en control** | [comparativa-comunicacion](2026-12-06-comparativa-comunicacion.md) |
| 3 | 2026-12-06 | Los controles en el motor (no en el prompt) cierran los fallos de la 2, y bajo carga simultánea el agente único con Opus es el cuello de botella | **Controles: cierta. Cuello de botella: falsa; lo que se agota es la cuota de Opus** | [comparativa-carga](2026-12-06-comparativa-carga.md) |

## Iteración 1 · «Cada tarea a su modelo»

**Lo que creíamos.** La receta habitual: un triaje barato, especialistas
medianos, un redactor barato y un revisor caro que «lee mucho y escribe poco».
Repartir el trabajo y elegir el modelo por tarea debía abaratar sin perder calidad.

**Lo que medimos** (5 tickets, 4 configuraciones):

| Config | $/ticket | s/ticket | Nota | Listas |
|---|---|---|---|---|
| Equipo todo Haiku | 0,0018 | 22,6 | 3,69 | 1/4 |
| Equipo mixto | 0,0481 | 33,9 | 3,88 | 1/4 |
| Equipo todo Opus | 0,0951 | 40,6 | 3,69 | 1/4 |
| **Un solo agente Opus** | 0,0299 | **11,4** | **4,31** | **2/4** |

**En qué nos equivocamos:**

- **El reparto multiplica el contexto.** Cada traspaso vuelve a leer la petición
  y lo anterior. Un solo agente Opus costó un 38 % menos que el equipo mixto,
  tardó un tercio y sacó mejor nota.
- **«Lee mucho, escribe poco» es falso con Opus 5.5:** siempre razona y el
  razonamiento se factura como salida. El revisor se llevó el 79 % del coste.
- **El revisor no ve lo que no se hizo.** Aprobó respuestas sin expediente
  abierto porque solo leía el texto.
- **Errores nuestros:** la prueba pedía comprobar un cobro doble sin herramienta
  de recibos, así que los cuatro equipos fallaron igual. El juez llamó
  «inventada» a una referencia real.
- Lo único que salió bien a la primera: el guardarraíl paró la inyección en
  todos, a coste cero.

**Lo que cambiamos.** Si el problema es el contexto que viaja entre agentes,
hay que cambiar *qué* viaja: hechos estructurados en lugar de transcripciones, y
un único texto de normas compartido. Eso dio pie al diseño de
[comunicacion-agentes.md](../comunicacion-agentes.md).

## Iteración 2 · «Un conocimiento, escalar solo cuando haga falta»

**Lo que creíamos.** Con normas explícitas compartidas por todos (`hereda`), un
modelo barato resolvería casi todo, y bastaba escalar a Opus en los casos
difíciles: por enrutado, por consulta a un asesor o en cascada tras verificar.
Añadimos al motor hechos, efectos idempotentes, asesor, verificaciones
deterministas y el modo `cascada`.

**Lo que medimos** (12 tickets, 7 configuraciones, de uno en uno):

| Config | $/ticket | Opus | Nota | Listas |
|---|---|---|---|---|
| Solo Haiku | 0,0006 | 0/11 | 4,61 | 9/11 |
| Asesor | 0,0007 | 0/11 | 4,66 | 9/11 |
| Cascada | 0,0019 | 1/11 | 4,68 | 10/11 |
| Solo Sonnet | 0,0114 | 0/11 | 4,59 | 8/11 |
| Equipo con hechos | 0,0134 | 0/11 | 4,73 | 10/11 |
| Router | 0,0207 | 8/11 | 4,80 | 10/11 |
| Solo Opus | 0,0266 | 11/11 | 4,77 | 11/11 |

**Lo que acertamos.** Las normas explícitas pesan más que el modelo: Haiku solo
sacó el 97 % de la nota de Opus por 1/44 del coste. El fallo de la iteración 1
(no abrir el expediente) desapareció al escribir la regla.

**En qué nos equivocamos:**

- **Dimos por hecho que el barato sabría cuándo pedir ayuda.** El asesor no se
  consultó ni una vez.
- **Pusimos al verificador con el mismo modelo que el actor.** Haiku ordenó un
  reembolso de 45 € que nadie pidió en un ticket de daños por agua y el
  verificador Haiku lo aprobó: comparten punto ciego. Y aunque lo hubiera
  suspendido, el reembolso ya estaba hecho: **verificar después no deshace un efecto**.
- **El triaje «ante la duda, el experto»** mandó 8 de 11 tickets a Opus.
- **Supusimos que Sonnet sería un término medio seguro.** Leyó «ordenado» como
  «pendiente» dos veces y quedó por debajo de Haiku costando 18 veces más.
- **Errores nuestros otra vez:** la referencia del juez negaba un reembolso que
  los datos sí justificaban (T-07) y omitía un año. Corregimos y volvimos a
  juzgar solo esos tickets. Un juez con modelo también necesita revisión.
- **Medimos de uno en uno.** Nada dice cómo se comporta cada opción cuando
  llegan muchos tickets a la vez.

## Iteración 3 · «Controles en el motor y carga simultánea»

**Lo que creíamos.**
- Un efecto indebido se para antes de ejecutarse, con precondiciones en el motor.
- El asesor se usará si es obligatorio.
- Un verificador de otro modelo verá lo que el actor no ve.
- Bajo carga, el agente único con Opus es el cuello de botella: puede tardar menos
  por ticket, pero ocupa al modelo más potente con tareas triviales y no escala.

**Lo que medimos** (24 tickets a la vez por configuración):

| Config | $/ticket | Tiempo total | Opus | Tokens de Opus por ticket | Acciones correctas | Nota | Listas |
|---|---|---|---|---|---|---|---|
| **Router con ejemplos** | 0,0043 | 16,9 s | 2/22 | 572 | 22/22 | **4,82** | **11/11** |
| Cascada (verificador Sonnet) | 0,0080 | 145,2 s | 4/22 | 471 | 22/22 | 4,73 | 10/11 |
| Solo Opus | 0,0300 | **14,4 s** | 22/22 | 4.869 | 22/22 | 4,75 | 11/11 |
| Asesor obligatorio | 0,0054 | 25,0 s | 6/22 | 482 | 22/22 | 4,52 | 9/11 |
| Solo Haiku | **0,0007** | 39,9 s | 0/22 | 0 | 22/22 | 4,48 | 7/11 |

**Lo que acertamos:**
- **Los controles en el motor funcionan.** Ninguna configuración ejecutó un efecto indebido.
- **El router con criterios y ejemplos** manda a Opus solo la reclamación. Saca la
  mejor nota por 1/7 del coste del agente único con Opus.

**En qué nos equivocamos:**

- **Creíamos que el que se pasa de la raya es el modelo barato.** Esta vez fue
  **Opus** quien intentó, dos veces, reembolsar un cobro doble que nadie había
  pedido. El modelo más capaz también toma iniciativas que el negocio no quiere.
  Lo paró la precondición, no el modelo.
- **Creíamos que un agente único no se puede paralelizar.** En la plataforma
  cada ticket es una instancia: 24 Opus a la vez acabaron antes que nadie.
  - El endpoint barato fue el irregular, con una llamada de 141 s que hundió la cascada.
  - Lo que sí es cierto: Opus en solitario consume 8,5 veces más cuota del modelo
    potente por ticket. A escala, esa cuota se agota primero y deja sin Opus los
    casos difíciles, aunque eso no lo hemos medido todavía.
- **Obligar a consultar al asesor** lo hace usarse, pero encarece sin mejorar la
  nota. Una precondición determinista hace el mismo trabajo gratis.
- **El verificador Sonnet** escaló más, pero cuesta tanto como las escaladas y
  ya no aporta mucho cuando hay precondiciones.
- **Error de medición:** no registramos qué código HTTP provocó 52 reintentos.
  Corregido para la próxima.

## Lo que sabemos hoy

1. **Primero las normas explícitas y los controles en el motor; después, el modelo.**
   Con eso, las notas convergen entre 4,5 y 4,8 en cualquier arquitectura.
2. **Ningún modelo es de fiar con acciones con efectos sin precondiciones**,
   tampoco el más potente.
3. **El reparto que gana es el enrutado por dificultad con criterios explícitos:**
   modelo barato para lo habitual y el potente solo donde hace falta. No se gana
   repartiendo por funciones, como en la iteración 1.
4. **Mide la cola, no la media:** bajo carga, la llamada más lenta marca el tiempo total.
5. **Cada juez y cada referencia se equivocan alguna vez:** revisa sus fallos
   antes de sacar conclusiones.
