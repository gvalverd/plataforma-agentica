# Modos de colaboración

Cada equipo declara un `modo`, sus participantes (`agentes`, que pueden ser
agentes u otros equipos) y sus `opciones`. Cualquier equipo puede ser
participante de otro, así que los modos se combinan: un router cuyos destinos
son equipos en reflexión, un jerárquico de equipos paralelos, etc.

Los roles que **deciden** (enrutador, supervisor, planificador, crítico, juez,
selector, controlador, divisor) responden con salida estructurada (JSON Schema
validado por el proveedor), por eso deben ser agentes.

## Catálogo

| Modo | Patrón | Cuándo usarlo | Coste relativo | Opciones |
|---|---|---|---|---|
| `unico` | Agente con herramientas | Línea base; tareas acotadas | 1× | — |
| `secuencial` | Pipeline | Fases fijas (extraer → analizar → redactar) | N× | `pasar` (`ultimo`, `todo`, `hechos`) |
| `paralelo` | Fan-out / fan-in | Perspectivas independientes, robustez | N× + agregador | `agregador`, `tolerar_fallos` |
| `router` | Triage | Peticiones heterogéneas con especialistas | 1× + clasificador | `enrutador`*, `por_defecto` |
| `mapa_reduce` | Map-reduce | Volumen: muchos documentos o registros | partes× | `trabajador`, `divisor`, `reductor`, `max_paralelo`, `max_partes` |
| `supervisor` | Orchestrator-workers | Tareas abiertas, pasos desconocidos | variable | `supervisor`*, `max_rondas` |
| `jerarquico` | Equipos de equipos | Organizaciones grandes por áreas | alto | `supervisor`*, `max_rondas` |
| `plan_ejecutar` | Plan-and-execute | Tareas largas con plan revisable | pasos + 2 | `planificador`*, `sintetizador`, `max_pasos` |
| `enjambre` | Swarm / handoffs | Conversaciones que cambian de tema | variable | `inicial`, `max_transferencias` |
| `reflexion` | Evaluator-optimizer | Calidad por encima de coste | 2× por iteración | `generador`, `critico`, `max_iter` |
| `debate` | Multi-agent debate | Decisiones con alternativas, riesgos | N × rondas + juez | `juez`*, `rondas` |
| `votacion` | Ensemble / self-consistency | Clasificaciones y decisiones cerradas | N× (+ juez si empate) | `juez` |
| `chat_grupal` | Group chat | Diseño, lluvia de ideas, revisión cruzada | turnos (+ selector) | `selector`, `max_turnos`, `palabra_fin` |
| `pizarra` | Blackboard | Problemas mal estructurados | N × rondas + controlador | `controlador`*, `max_rondas` |
| `coreografia` | Event-driven choreography | Procesos reactivos y desacoplados | según eventos | `tema_inicial`, `tema_final`, `max_eventos`, `escucha` |
| `cascada` | Model cascade / escalation | Casos mayoritariamente sencillos; el caro solo si el barato falla la verificación | 1× barato (+ verificación) + caro si escala | `verificador`, `verificar_ultimo` |

\* obligatoria. La descripción completa de cada modo y opción está en el panel
(pestaña **Modos**) y en `agentica modos`.

## Cómo elegir

1. **Empieza por `unico`** y mide. Un sistema multiagente solo compensa si
   mejora el resultado lo bastante para pagar su coste y su latencia.
2. ¿Hay tipos de petición distintos con tratamientos distintos? → `router`.
3. ¿Hay fases fijas? → `secuencial`. ¿Fases independientes? → `paralelo`.
4. ¿Mucho volumen con el mismo tratamiento? → `mapa_reduce`.
5. ¿No sabes qué pasos harán falta? → `supervisor` (o `plan_ejecutar` si
   quieres ver y auditar el plan antes de que se ejecute).
6. ¿La calidad importa más que el coste? Envuelve la salida en `reflexion`.
7. ¿Decisión con riesgo de sesgo? → `debate` o `votacion`.
8. ¿El proceso lo disparan hechos y no una persona? → `coreografia` dentro de
   una ejecución, o suscripciones del bus entre ejecuciones y sistemas.
9. ¿La mayoría de casos son sencillos y unos pocos difíciles? → un agente barato
   con `asesor`, o `cascada` del barato al caro con verificaciones. El mismo
   conocimiento se comparte con `hereda`. Ver [comunicacion-agentes.md](comunicacion-agentes.md).

## Composición típica

```yaml
equipos:
  gestion: {modo: router, agentes: [siniestros, polizas, facturacion], opciones: {enrutador: triaje}}
  respuesta: {modo: reflexion, agentes: [redactor, revisor]}
  atencion: {modo: secuencial, agentes: [gestion, respuesta]}
```

## Límites de seguridad de cada modo

Todos los bucles tienen tope (`max_rondas`, `max_iter`, `max_turnos`,
`max_transferencias`, `max_eventos`, `max_pasos` del agente, niveles de la
cascada, `asesor_max_usos`) y, por encima, el
presupuesto de la ejecución corta cualquier exceso de coste, tokens, pasos o
tiempo.
