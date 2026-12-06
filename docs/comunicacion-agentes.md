# Comunicación entre agentes: arquitecturas, problemas y controles

> Cómo se pasan información los agentes, qué cuesta cada forma y qué puede salir
> mal. Parte de lo medido en
> [experimentos/2026-12-06-comparativa-modelos.md](experimentos/2026-12-06-comparativa-modelos.md):
> - en un equipo, cada traspaso vuelve a leer contexto;
> - un revisor que solo lee texto no ve las acciones que faltan;
> - el modelo caro importa donde se decide, no donde se redacta.
>
> La medición de estas arquitecturas está en
> [experimentos/2026-12-06-comparativa-comunicacion.md](experimentos/2026-12-06-comparativa-comunicacion.md):
> con normas explícitas, Haiku solo queda a 0,16 puntos de Opus por 1/44 del coste;
> el asesor no se usó y un verificador del mismo modelo que el actor comparte sus fallos.

## 1. Qué se comunica

Entre agentes viajan cuatro tipos de información. Mezclarlos es el origen de
casi todos los problemas.

| Tipo | Ejemplo | Quién lo escribe | Cómo debe viajar |
|---|---|---|---|
| **Hechos** | «se abrió el expediente S-15514», «reembolso R-… ordenado» | El motor, al ejecutar una herramienta | Estructurado, de solo añadir, fiable |
| **Conocimiento** | Normas de negocio, manual de coberturas | El equipo humano | Una sola copia: instrucciones compartidas (`hereda`) o una herramienta de consulta |
| **Decisiones** | Destino del triaje, «aprobado», «escalar» | Un agente con salida estructurada | JSON validado con esquema |
| **Borradores** | El texto para el cliente | Un agente | Texto, solo a quien lo necesita |

**Regla de la plataforma:** los hechos los escribe solo el motor. Un agente puede
afirmar «he abierto el expediente», pero solo cuenta como hecho lo que registró
la herramienta. Así ni una alucinación ni una inyección pueden fabricar un hecho.

## 2. Arquitecturas de comunicación

### Disponibles en la plataforma

| Arquitectura | Modo o función | Cómo se comunican | Coste en tokens | Úsala cuando |
|---|---|---|---|---|
| Agente único | `unico` | No se comunican | Mínimo | Por defecto. Tareas cortas y secuenciales |
| Cadena | `secuencial` | Cada fase pasa su resultado a la siguiente (`pasar: ultimo/todo/hechos`) | Crece con las fases | Fases con modelos o permisos distintos |
| Enrutado | `router` | Un clasificador elige a un participante | Una llamada barata más | Peticiones heterogéneas; también para **elegir modelo por dificultad** |
| **Asesor** | opción `asesor` del agente | El ejecutor barato hace una consulta corta, con hechos y pregunta, a un modelo superior | Solo paga Opus cuando duda | Casos mayoritariamente rutinarios con algunos difíciles |
| **Cascada** | `cascada` | Intento barato, verificación, y si falla se escala con los hechos ya hechos | El caro solo cuando el barato falla | Hay una forma barata de saber si salió bien |
| Supervisor | `supervisor`, `jerarquico` | Un coordinador delega encargos | Alto: el coordinador relee todo | Trabajo abierto con subtareas que no se conocen de antemano |
| Traspaso | `enjambre` | Un agente cede la conversación a otro | Medio | Conversaciones que cambian de tema |
| Pizarra | `pizarra` y la pizarra del contexto | Leen y escriben un espacio común | Medio | Problemas que se construyen por partes |
| Eventos | `coreografia` y el bus | Publican y se suscriben a temas | Bajo por agente, alto en coordinación | Sistemas desacoplados y de larga duración, entre servicios |
| Deliberación | `reflexion`, `debate`, `votacion`, `chat_grupal` | Varias vueltas sobre el mismo texto | El más alto | Calidad por encima de coste, con criterio claro |
| Paralelo | `paralelo`, `mapa_reduce` | Reparto y reunión de resultados | Proporcional al volumen | Muchas piezas independientes |

### Valoradas y descartadas por ahora

- **Memoria compartida a largo plazo**, con recuperación entre ejecuciones: útil para historiales de cliente, pero trae problemas de privacidad y de datos caducados. Se aborda caso por caso, con una herramienta de consulta propia del caso de uso.
- **Mercado de tareas** (*contract net*), donde los agentes «pujan» por tareas: no aporta nada con roles definidos de antemano.
- **Conversación libre entre agentes sin moderador**: es imposible acotar su coste.

## 3. Problemas y controles

| # | Problema | Dónde aparece | Control en la plataforma |
|---|---|---|---|
| P1 | **Contexto que se vuelve a pagar** en cada traspaso | Cadenas, supervisor, reflexión | Hechos estructurados en vez de transcripciones; asesor con contexto mínimo; `pasar: hechos` |
| P2 | **Pérdida de contexto**: el siguiente no sabe qué se hizo | Traspasos, escalado | El motor anota cada herramienta en `ctx.hechos` y se pasan al escalar o al asesor |
| P3 | **Efectos duplicados** al reintentar o escalar, como dos reembolsos | Cascada, reintentos, eventos repetidos | Herramientas con `efectos=True`: idénticas en una ejecución, no se repiten; se devuelve el resultado anterior y se audita |
| P4 | **Bucles y ping-pong** de escalados, traspasos o revisiones | Cascada, enjambre, reflexión, asesor | Topes por modo (`max_iter`, `max_transferencias`, niveles) y `asesor_max_usos`; un asesor no tiene asesor ni herramientas |
| P5 | **Escalado sin control de coste** | Asesor, cascada | Presupuesto por ejecución y por día, y topes de usos; el coste de cada consulta queda trazado |
| P6 | **Hechos falsos o inyección** a través de lo compartido | Pizarra, eventos | Los hechos solo los escribe el motor; los guardarraíles revisan la entrada de cada agente, incluidas las consultas al asesor |
| P7 | **Estado inconsistente** con escrituras concurrentes | Paralelo + pizarra | Hechos de solo añadir; en la pizarra libre gana la última escritura (documentado) |
| P8 | **Revisión ciega a lo que no se hizo** | Reflexión, revisor | Verificaciones deterministas sobre hechos + salida; el verificador con modelo recibe los hechos, no solo el texto |
| P9 | **Revisor demasiado celoso** que estropea lo correcto | Reflexión | Reglas explícitas antes que criterio libre; una sola vuelta en la cascada |
| P10 | **El modelo barato actúa mal antes de escalar** | Cascada, asesor | Precondiciones comprobadas antes de cada acción con efectos (`gobernanza.precondiciones`), aprobación humana y, si hace falta, consulta obligatoria al asesor (`exige_consulta`) |
| P12 | **Verificador con el mismo punto ciego que el actor** | Cascada, revisión | Verificador con un modelo distinto al del actor; reglas deterministas antes que criterio |
| P11 | **Atribución de coste y trazabilidad** | Todas | Cada consulta al asesor, cada verificación y cada escalado es una traza con su coste |

## 4. Piezas nuevas

- **Hechos (`ctx.hechos`).** Lista de solo añadir con agente, herramienta,
  argumentos, resultado y si tiene efectos. La escribe el motor tras cada
  herramienta que termina bien. `hechos_texto()` la resume para pasarla a otro agente.
- **Idempotencia de efectos.** `@herramienta(..., efectos=True)`. Una llamada
  idéntica (mismo nombre y mismos argumentos) en la misma ejecución devuelve el
  resultado anterior sin ejecutarse ni pedir otra aprobación.
- **Asesor.** `asesor: experto` en un agente añade la herramienta
  `consultar_experto(pregunta)`. El experto recibe la pregunta, la petición
  original recortada y los hechos, sin herramientas.
  - Límite: `asesor_max_usos`, 2 por defecto.
  - Equivale a la herramienta *advisor* de Anthropic, que no está disponible
    en Bedrock, Vertex, Foundry ni Databricks, pero funciona con cualquier proveedor.
- **Verificaciones.** Reglas declarativas en `verificaciones:` sobre la salida
  de un agente o equipo y los hechos de la ejecución:
  - `prohibido`: patrones que no pueden aparecer en la salida;
  - `exige_resultado`: si se usó una herramienta, el valor de un campo de su resultado tiene que aparecer en la salida;
  - `exige_herramienta`: patrones de la entrada que obligan a haber usado una herramienta.

  Sin coste de modelo. Con `al_fallar: reintentar`, el valor por defecto, el
  participante repite una vez con los fallos como comentarios. Con
  `al_fallar: marcar`, solo se registra.
- **Precondiciones.** `gobernanza.precondiciones` comprueba antes de ejecutar
  una herramienta que la petición lo pida, que se haya usado otra herramienta antes
  o que se haya consultado al asesor. Nacen de la comparativa 2: el verificador
  suspendía tarde, cuando el reembolso indebido ya estaba emitido.
- **Modo `cascada`.** Recorre los niveles del más barato al más caro.
  - Tras cada intento aplica las verificaciones y, si hay verificador, le pasa salida y hechos.
  - Escala si algo falla, pasando la petición original, los hechos ya realizados («no los repitas») y los fallos.
  - El último nivel no escala.
- **Herencia de agentes.** `hereda: atencion` copia los campos que el agente no
  fija, como instrucciones, herramientas o esfuerzo. Así varias variantes de modelo
  comparten un solo texto de conocimiento.

## 5. Ejecuciones que comparten algo

Cada ticket es una ejecución con su propia instancia del agente. Eso escala bien
mientras los tickets sean independientes. Cuando comparten cliente, póliza o
recurso, las instancias no se ven entre sí. En la comparativa 4, el mismo cliente
escribió por tres canales y se ordenaron tres reembolsos del mismo cobro.

| Mecanismo | Cuándo | Coste |
|---|---|---|
| `gobernanza.efectos_unicos` | Lo común tiene una clave exacta (póliza, importe, pedido) | Ninguno extra |
| Agrupar antes de repartir | Conviene una sola respuesta por cliente | Más contexto por ejecución |
| Orquestador con modelo que ve el lote | Lo común es semántico, como el mismo incidente comunicado por dos clientes | El más alto |
| `gobernanza.cuotas` | Proteger la capacidad del modelo potente para lo difícil | Esperas visibles en la traza |

## 6. Recomendación por defecto

1. Empieza por **un agente único** con las instrucciones completas.
2. Si la mayoría de casos son sencillos, pásalo a un modelo barato con **asesor**
   o con **cascada**, y mide la calidad.
3. Pon **verificaciones deterministas** antes que revisores con modelo.
4. Reparte en equipo solo por un motivo concreto: paralelismo, separación de
   funciones, permisos distintos o una fase que convenga escalar sola.
