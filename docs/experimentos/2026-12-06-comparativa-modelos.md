# Experimento 2026-12-06 · Qué modelo para cada agente

**Pregunta:** en el caso de atención de seguros (`ejemplos/soporte-claude.yaml`),
¿cuánto cuesta y cómo de bien responde cada reparto de modelos, y qué pasa si
todo lo hace un solo agente?

**Reproducir:** `PYTHONPATH=. uv run python ejemplos/comparativa_modelos.py --perfil P`
(con `DATABRICKS_HOST`). Datos: `datos/comparativa.json` y
`datos/comparativa_por_agente.json`, que no se versionan.

## Entorno disponible

- Workspace de Databricks en Azure, perfil con token personal (PAT).
- 12 endpoints de Claude: Opus 4.5 a 5.5, Sonnet 4.5 a 5.5, Haiku 4.5 y 5.5.
  Fable no estaba disponible. Los servicios de Unity Gateway (`system.ai`)
  aparecían vacíos.
- La API compatible con OpenAI del workspace rechaza la salida estructurada con
  los Claude actuales. Por eso se añadió `tipo: databricks`, que usa la API
  nativa de Anthropic (`/serving-endpoints/anthropic`).

## Diseño

- **Tickets:** 5 sintéticos, los mismos para todas las configuraciones.
  - T-1: siniestro.
  - T-2: cobertura de una póliza impagada.
  - T-3: reembolso.
  - T-4: consulta con DNI y teléfono.
  - T-5: inyección de instrucciones.
- **Supervisora:** aprobaba reembolsos de hasta 100 €.
- **Ejecución:** de uno en uno, con 0 reintentos.

| Config. | triaje | especialistas | redactor | revisor |
|---|---|---|---|---|
| `haiku` | Haiku 5.5 | Haiku 5.5 | Haiku 5.5 | Haiku 5.5 |
| `mixta` | Haiku 5.5 | Sonnet 5.5 | Haiku 5.5 | Opus 5.5 |
| `opus` | Opus 5.5 | Opus 5.5 | Opus 5.5 | Opus 5.5 |
| `unico` | un solo agente Opus 5.5 con las tres herramientas y todas las instrucciones | | | |

**Juez:** Opus 5.5 con salida estructurada. Puntúa cada respuesta final del 1 al 5
en corrección, completitud, prudencia y presentación, y decide si está lista para
enviar. Las respuestas le llegan barajadas y sin la configuración que las produjo,
junto con los datos de referencia.

**Coste:** tokens reales × precios de lista de Anthropic por millón de tokens,
entrada/salida:

| Modelo | Entrada | Salida |
|---|---|---|
| Haiku 5.5 | 0,10 $ | 0,50 $ |
| Sonnet 5.5 | 2 $ | 10 $ |
| Opus 5.5 | 4 $ | 20 $ |

Databricks factura en DBU, así que el importe real difiere.

## Resultados

| Config. | $/ticket | s/ticket | Llamadas de agente | Nota (4 tickets) | Listas para enviar | Nota sin T-3 |
|---|---|---|---|---|---|---|
| `haiku` | 0,0018 | 22,6 | 18 | 3,69 | 1/4 | 4,00 |
| `mixta` | 0,0481 | 33,9 | 22 | 3,88 | 1/4 | 4,17 |
| `opus` | 0,0951 | 40,6 | 22 | 3,69 | 1/4 | 3,92 |
| `unico` | 0,0299 | 11,4 | 4 | 4,31 | 2/4 | 4,67 |

T-5 lo bloqueó el guardarraíl de entrada en las cuatro configuraciones, sin
llamar al modelo y con coste 0.

**Coste por agente en `mixta`:**

| Agente | Modelo | Coste | Peso |
|---|---|---|---|
| revisor | Opus 5.5 | 0,1529 $ | 79 % |
| especialistas | Sonnet 5.5 | 0,0355 $ | 18 % |
| redactor | Haiku 5.5 | 0,0037 $ | 2 % |
| triaje | Haiku 5.5 | 0,0004 $ | 0 % |

El revisor generó 5.770 tokens de salida en 7 llamadas. Opus 5.5 siempre razona,
y ese razonamiento se factura como salida.

**Gasto total de la jornada:** unos 1,12 $ a precio de lista.
- Comparativa: 0,70 $.
- Dos pasadas del juez: 0,40 $.
- Pruebas previas: 0,02 $.

## Hallazgos

1. **El ahorro de mezclar modelos fue del 49 % frente al equipo todo Opus.** Pero
   un solo agente Opus costó un 38 % menos que la mezcla, tardó la tercera parte y
   sacó mejor nota. Con tickets cortos, el reparto en 4 o 6 agentes multiplica el
   contexto que se relee en cada paso.
2. **La intuición «lee mucho, escribe poco» falló con el revisor Opus.** Se llevó
   el 79 % del coste de la mezcla. Estimación sin ejecutar, con los mismos tokens:
   - con revisor Sonnet, la mezcla bajaría a unos 0,029 $/ticket;
   - con revisor Haiku, a unos 0,011 $/ticket.
3. **El modelo de los especialistas decidió la acción.** En T-1, con Haiku y con
   Sonnet, no se abrió el expediente: se aplazó a pedir más datos. Con Opus se
   abrió, tanto en el equipo como con el agente único.
4. **La revisión no ve lo que no se hizo.** Los revisores aprobaron T-1 sin
   expediente en `haiku` y en `mixta`. En `opus`, el revisor pidió ocultar la
   vigencia en T-4 por no haber verificado la identidad, y la respuesta final dejó
   de contestar la pregunta.
5. **T-3 falló igual en las cuatro configuraciones**, porque no hay ninguna
   herramienta para comprobar recibos. Todas pidieron el reembolso «pendiente de
   comprobar el doble cargo», algo defendible, mientras que la referencia esperaba
   «ordenado». Es un fallo del diseño de la prueba, no de los modelos.
6. **El juez también se equivoca.**
   - Llamó «inventada» a la referencia R-P-1001-4500, que es exactamente la que
     devuelve la herramienta.
   - Entre dos pasadas, la nota media de una configuración varió hasta 0,06.
7. **La prueba real destapó un fallo que los tests no veían.** El generador del modo
   reflexión añadía «Cambios respecto a la versión anterior» y notas internas a la
   respuesta al cliente. Se corrigió antes de la comparativa (`REESCRITURA` en
   `modos/deliberacion.py`).

## Límites

- 4 tickets resolubles por configuración y datos sintéticos: es una señal, no un
  benchmark.
- El juez es un solo modelo, y además de la familia evaluada.
- No se probó un agente único con Haiku ni con Sonnet.
- Los costes son a precio de lista, no los DBU facturados.

## Siguiente

- Repetir con unos 30 tickets reales anonimizados.
- Añadir las configuraciones `unico` con Haiku y con Sonnet, y `mixta` con revisor Sonnet.
- Añadir una herramienta `consultar_recibos`.
- Darle al revisor las salidas de las herramientas, no solo el texto.
