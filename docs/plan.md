# Plan y estado

**Última actualización:** 2026-12-06 · **Versión:** 0.1.1 · **Tests:** 78 en verde

> Qué está hecho y verificado, qué falta para producción y qué decisiones
> están pendientes. La arquitectura está en [arquitectura.md](arquitectura.md).

## 1. Dónde estamos

La base funciona de punta a punta en local con el proveedor simulado:
configuración validada, 16 modos de colaboración, eventos con 7 buses,
gobernanza completa, trazas, costes, panel web y documentación generada. El
ejemplo con Claude (`ejemplos/soporte-claude.yaml`) se ha ejecutado entero con
un guion simulado, incluida la aprobación humana. El 2026-12-06 se ejecutó contra
Claude real (Haiku, Sonnet y Opus 5.5 servidos por Databricks) con una comparativa
de repartos de modelos: [experimentos/2026-12-06-comparativa-modelos.md](experimentos/2026-12-06-comparativa-modelos.md).
Una segunda comparativa midió 7 arquitecturas de comunicación con normas compartidas:
[experimentos/2026-12-06-comparativa-comunicacion.md](experimentos/2026-12-06-comparativa-comunicacion.md),
y una tercera, controles en el motor y carga simultánea:
[experimentos/2026-12-06-comparativa-carga.md](experimentos/2026-12-06-comparativa-carga.md).
La cuarta mide la cuota de Opus y los tickets que comparten cliente:
[experimentos/2026-12-06-comparativa-coordinacion.md](experimentos/2026-12-06-comparativa-coordinacion.md).
El relato completo, con los errores, está en [experimentos/README.md](experimentos/README.md).
**No se han probado todavía los buses reales de ninguna nube** (fase F6).

## 2. Fases

Estados: ✅ hecho y probado · 🟡 hecho sin validar contra el servicio real · ⬜ pendiente

| Fase | Contenido | Estado | Verificación |
|---|---|---|---|
| F0 · Núcleo | Configuración YAML validada, motor, bucle de agente, herramientas, proveedores (Claude ×4 vías, Chat Completions, simulado) | ✅ | `tests/test_modos.py`, `tests/test_proveedores.py` (forma exacta de las peticiones a Claude con cliente falso) |
| F1 · Modos | 16 modos anidables con roles validados; comunicación con hechos, asesor, cascada y verificaciones ([comunicacion-agentes.md](comunicacion-agentes.md)) | ✅ | Un equipo por modo en `ejemplos/demo.yaml`; todos completan |
| F2 · Gobernanza | Roles, pausa, presupuestos, guardarraíles, permisos, aprobaciones, auditoría encadenada, configuración versionada | ✅ | `tests/test_gobernanza.py` (15 casos, incluida manipulación de la auditoría) |
| F3 · Eventos | Modelo, buses memoria/SQLite, disparador idempotente, reintentos, cola de muertos, profundidad, coreografía | ✅ | `tests/test_eventos.py` |
| F3b · Buses de nube | SQS, EventBridge, Pub/Sub, Service Bus, Redis; entradas serverless | 🟡 | SQS con cliente simulado; sobres de EventBridge/SNS/Pub/Sub probados; el resto sin cuenta real |
| F4 · Observabilidad y costes | Trazas, coste por llamada, agregados, SSE, Prometheus, informes por ejecución | ✅ | `tests/test_api.py`; servidor real con la demo |
| F5 · Panel web | Panel, ejecuciones con traza temporal, lanzar, eventos, gobernanza, costes, configuración, modos; claro/oscuro; móvil | ✅ | Capturas revisadas en escritorio claro y oscuro y en móvil; sin errores de consola |
| F6 · Validación en nubes | Prueba de humo por nube: modelo + bus + secretos + artefactos + serverless | ⬜ | — |
| F7 · Calidad de agentes | Llamada real a Claude; evaluaciones por equipo (conjunto de referencia), comparativa de modos coste/calidad, caché de prompts, streaming | 🟡 | Llamada real y comparativa de 4 repartos con juez ciego (`ejemplos/comparativa_modelos.py`); faltan conjunto de evaluación amplio, caché y streaming |
| F8 · Escala | Almacén PostgreSQL, actividad en vivo entre instancias, exportación OpenTelemetry, separación API/trabajadores | ⬜ | — |
| F9 · Primer caso de uso | Montar un caso completo sobre la plantilla | ⬜ | Decisión D1 |

## 3. Siguientes tareas

| ID | Tarea | Fase | Est. | Depende de |
|---|---|---|---|---|
| T1 | ~~Ejecutar el caso de seguros contra Claude real~~ Hecho el 2026-12-06 vía Databricks (≈1,12 $ a precio de lista) | F7 | — | — |
| T8 | Repetir la comparativa con ~30 tickets reales anonimizados, `unico` con Haiku/Sonnet, revisor Sonnet y herramienta `consultar_recibos` | F7 | 1 d | Tickets anonimizados |
| T10 | ~~Verificador de otro modelo, precondiciones contra efectos no pedidos, asesor obligatorio, triaje con ejemplos~~ Hecho y medido en la comparativa 3 | F7 | — | — |
| T11 | Tiempo máximo por llamada con reintento en otro modelo; reintentos y códigos HTTP como trazas | F7 | 1 d | — |
| T12 | ~~Saturación de cuota~~ Medida con cuota impuesta en la comparativa 4 | F7 | — | — |
| T13 | Agrupación semántica de tickets antes de repartir (mismo incidente, clientes distintos) | F7 | 1 d | — |
| T14 | `efectos_unicos` con restricción única en el almacén para varias instancias del motor | F8 | 0,5 d | T5 |
| T9 | Revisor con acceso a las salidas de herramientas (no solo al texto) para detectar acciones no hechas | F7 | 0,5 d | — |
| T2 | Prueba de humo en la nube elegida (D2): modelo, bus, secretos, artefactos, función serverless | F6 | 1–2 d | D2, cuenta de pruebas |
| T3 | Conjunto de evaluación por equipo y comando `agentica evaluar` (puntuación, coste, latencia por modo) | F7 | 2–3 d | T1 |
| T4 | Caché de prompts e instrucciones estables en el bucle de Claude; streaming para respuestas largas | F7 | 1 d | T1 |
| T5 | Almacén PostgreSQL con la misma interfaz y tests compartidos | F8 | 2 d | — |
| T6 | Exportador OpenTelemetry de las trazas | F8 | 1 d | — |
| T7 | Plantilla de caso de uso: carpeta `casos/<nombre>/` con config, herramientas, evaluación y documentación | F9 | 1 d | D1 |

## 4. Riesgos

| ID | Riesgo | Prob. | Impacto | Mitigación |
|---|---|---|---|---|
| R1 | Los buses y secretos de nube fallen al primer uso real (permisos, formatos) | Media | Medio | T2 antes de cualquier caso productivo |
| R2 | Coste alto de modos deliberativos (debate, reflexión, chat) | Alta | Medio | Presupuestos por ejecución y día; empezar por `unico`; T3 para medir |
| R3 | Un solo proceso con SQLite limita la escala | Media | Medio | Suficiente para pilotos; T5 antes de producción con varias instancias |
| R4 | Precios de modelos desactualizados → costes mal calculados | Media | Bajo | Aviso de modelos sin precio en el panel; `precios` en la config |
| R5 | Herramientas con efectos (pagos, envíos) usadas sin control | Baja | Alto | Aprobación humana obligatoria al darlas de alta (ver gobernanza.md) |

## 5. Decisiones pendientes

| ID | Decisión | Opciones | Recomendación |
|---|---|---|---|
| D1 | Primer caso de uso real | Comentarios CAP, lead scoring, atención/siniestros, otro | El que tenga datos y un usuario de negocio disponibles; atención/siniestros encaja directamente con el ejemplo |
| D2 | Nube de la primera validación | AWS, Google Cloud, Azure | La del entorno corporativo del caso D1 |
| D3 | Repositorio y propiedad | Repo personal, repo de la organización | Repo de la organización si se va a reutilizar entre proyectos |

## 6. Registro

| Fecha | Qué se hizo |
|---|---|
| 2026-12-04 | Versión 0.1.0: núcleo, 15 modos, gobernanza, eventos, observabilidad, panel, nubes (código), documentación y 59 tests |
| 2026-12-06 | Proveedor `databricks` (API nativa de Anthropic del workspace), secreto `databricks:perfil`, precios con prefijo `databricks-`, corrección de notas internas en el modo reflexión, primera ejecución real y comparativa de modelos |
| 2026-12-06 | Comunicación entre agentes: hechos, efectos idempotentes, asesor, verificaciones deterministas, modo `cascada`, `hereda`, `pasar: hechos`. Comparativa 2 de 7 arquitecturas (0,83 $ de ejecución + 1,05 $ de juez): Haiku con normas explícitas logra 4,61 de nota frente a 4,77 de Opus por 1/44 del coste |
| 2026-12-06 | Precondiciones en el motor (`gobernanza.precondiciones`), consultas al asesor registradas, comparativa 3 con 24 tickets simultáneos (1,06 $ + 0,77 $ de juez): router con ejemplos 4,82 y 11/11 por 0,0043 $/ticket; Opus también intentó reembolsos no pedidos y los paró la precondición. Bitácora de experimentos en `docs/experimentos/README.md` |
| 2026-12-06 | Cuotas de tokens por modelo (`gobernanza.cuotas`) y efectos únicos entre ejecuciones (`gobernanza.efectos_unicos`). Comparativa 4 (1,31 $): con cuota de Opus, los difíciles esperan 4× más si Opus atiende todo; las copias independientes ordenaron 3 reembolsos del mismo cobro y el registro compartido lo evitó al mismo coste |
