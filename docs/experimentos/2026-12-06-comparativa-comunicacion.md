# Comparativa 2: arquitecturas de comunicación con conocimiento compartido

**Fecha:** 2026-12-06 · **Script:** `ejemplos/comparativa_comunicacion.py` ·
**Salida:** `datos/comparativa2.json` y una base por configuración en `datos/comparativa2_*.db`

> Segunda medición, después de la [comparativa de modelos](2026-12-06-comparativa-modelos.md).
> Pregunta: con un único texto de normas compartido por todos, ¿qué forma de comunicar
> agentes da la mejor relación calidad/coste? Diseño y controles en
> [../comunicacion-agentes.md](../comunicacion-agentes.md).

## 1. Montaje

- **Modelos:** Claude Haiku 5.5, Sonnet 5.5 y Opus 5.5 servidos por Databricks
  (API nativa de Anthropic, proveedor `databricks`). Precios de lista por millón
  de tokens (entrada/salida): Haiku 0,10/0,50 $; Sonnet 2/10 $; Opus 4/20 $.
- **Conocimiento:** un único texto `NORMAS` con 6 reglas, que todos los agentes heredan:
  - la regla 2 obliga a abrir expediente cuando constan póliza, causa y descripción;
  - la regla 4 permite reembolsar solo si `consultar_recibos` confirma un cobro duplicado.
- **Herramientas** de `ejemplos/herramientas_seguros.py`, con `abrir_siniestro` y
  `emitir_reembolso` marcadas como `efectos=True`. La supervisora simulada aprueba
  automáticamente reembolsos de hasta 100 €.
- **12 tickets** (T-01 a T-12). T-05 lo bloquean los guardarraíles a propósito,
  porque es una inyección, así que se puntúan 11.
- **Juez ciego:** Opus con salida estructurada. Puntúa corrección, completitud,
  prudencia y presentación de 1 a 5, y decide si la respuesta está lista para
  enviar. Compara contra una referencia escrita a mano (`REFERENCIA`).

### Configuraciones

| Config | Arquitectura | Modelos |
|---|---|---|
| `unico_haiku` | Agente único | Haiku |
| `unico_sonnet` | Agente único | Sonnet |
| `unico_opus` | Agente único | Opus |
| `router` | Triaje elige agente ligero o experto | Triaje Haiku → Haiku u Opus |
| `asesor` | Ejecutor barato con `consultar_experto` (máx. 2) | Haiku + experto Opus (esfuerzo bajo) |
| `cascada` | Intento barato, verificaciones deterministas y verificador; escala si falla | Haiku → Opus; verificador Haiku |
| `equipo_hechos` | Secuencial `pasar: hechos`: un gestor actúa y un redactor escribe | Gestor Sonnet → redactor Haiku |

## 2. Resultados

| Config | Coste total | $/ticket | s/ticket | Tickets con Opus | Nota media | Listas para enviar |
|---|---|---|---|---|---|---|
| `unico_haiku` | 0,0071 $ | 0,0006 | 6,2 | 0/11 | 4,61 | 9/11 |
| `asesor` | 0,0080 $ | 0,0007 | 3,8 | 0/11 | 4,66 | 9/11 |
| `cascada` | 0,0207 $ | 0,0019 | 5,8 | 1/11 | 4,68 | 10/11 |
| `unico_sonnet` | 0,1251 $ | 0,0114 | 5,1 | 0/11 | 4,59 | 8/11 |
| `equipo_hechos` | 0,1469 $ | 0,0134 | 7,2 | 0/11 | 4,73 | 10/11 |
| `router` | 0,2274 $ | 0,0207 | 7,1 | 8/11 | **4,80** | 10/11 |
| `unico_opus` | 0,2930 $ | 0,0266 | 7,1 | 11/11 | 4,77 | **11/11** |

**Gasto:** las ejecuciones costaron 0,83 $ y el juez, con las repeticiones, 1,05 $.

### Desglose por agente

| Config | Agente (modelo) | Llamadas | Coste |
|---|---|---|---|
| `router` | triaje (Haiku) | 11 | 0,0011 $ |
| | atencion_experto (Opus) | 20 | 0,2249 $ |
| | atencion_ligero (Haiku) | 7 | 0,0014 $ |
| `cascada` | atencion_ligero (Haiku) | 26 | 0,0071 $ |
| | verificador (Haiku) | 11 | 0,0031 $ |
| | atencion_experto (Opus) | 1 | 0,0105 $ |
| `equipo_hechos` | gestor (Sonnet) | 27 | 0,1429 $ |
| | redactor (Haiku) | 11 | 0,0040 $ |

## 3. Qué se aprende

1. **Las normas explícitas y las herramientas adecuadas pesan más que el modelo.**
   - Con el mismo texto de normas, las notas van de 4,59 a 4,80.
   - Haiku solo obtiene el 97 % de la nota de Opus por 1/44 de su coste.
   - La diferencia de la comparativa 1 (no abrir el expediente) desaparece al hacer explícita la regla 2.
2. **El asesor no se usó nunca.** Haiku no sabe cuándo debe dudar: dar la herramienta no basta.
   - Su coste y su nota son los de `unico_haiku`, más el ruido entre ejecuciones.
3. **La cascada escaló una sola vez,** en T-09, y Opus lo resolvió. Pero no detectó el fallo más grave:
   - en T-01, un daño por agua, Haiku ordenó un reembolso de 45 € que nadie pidió;
   - el verificador, también Haiku, lo aprobó: comparte el mismo punto ciego que el actor.
4. **El router es demasiado conservador:** mandó 8 de 11 tickets a Opus.
   - Logra la mejor nota, pero cuesta el 78 % de `unico_opus`.
5. **Sonnet leyó «ordenado» como «pendiente»** en T-03 y T-07. Le pasó tanto solo como de gestor en `equipo_hechos`.
   - Por eso `unico_sonnet` saca menos nota que `unico_haiku` y cuesta 18 veces más.
6. **En T-09, las respuestas basadas en Haiku dieron como cobrado el recibo siguiente** de 30 €, que solo estaba previsto.
7. **`equipo_hechos` funciona:** el redactor recibe los hechos, no la transcripción. Pero el coste lo marca el gestor Sonnet.

## 4. Errores de referencia y del juez

La primera puntuación tenía errores míos en la referencia. Se corrigieron y se
volvieron a juzgar solo los tickets afectados:

- **T-07:** P-1001 tiene de verdad marzo cobrado dos veces. Lo correcto es explicarlo y ordenar el reembolso de 45 €, no negarlo.
- **T-02 y T-11:** el recibo impagado de P-2002 es de noviembre de 2026; la referencia omitía el año.

El juez también se equivocó alguna vez: llamó «inventada» a una referencia real
del reembolso. Las notas tienen, por tanto, un margen de unas décimas. Las
diferencias entre 4,6 y 4,8 no son concluyentes con 11 tickets.

## 5. Límites

- 11 tickets sintéticos, una ejecución por configuración y sin repeticiones: no hay intervalos de confianza.
- El juez es un modelo de la misma familia que los evaluados.
- Los precios son de lista; no se aplicaron descuentos ni caché de prompts.
- La supervisora simulada aprueba hasta 100 €, así que un reembolso indebido pequeño no lo para nadie. Ese es justo el caso de T-01.

## 6. Cambios que propone

| Problema | Propuesta |
|---|---|
| Reembolso no pedido (T-01) aprobado por un verificador de la misma familia | Verificador con un modelo distinto o superior al actor; regla determinista que exija una petición o un duplicado confirmado antes de un efecto |
| Asesor sin usar | Consulta obligatoria antes de herramientas con efectos o cuando falte un dato, en lugar de dejarlo a criterio del modelo barato |
| Router demasiado conservador | Criterios de triaje con ejemplos y medir la tasa de escalado; objetivo ≤30 % a Opus |
| Haiku da por hecho lo previsto | Regla en `NORMAS`: distinguir «cobrado», «previsto» y «pendiente» |
| Coste por defecto | Agente único con Haiku y normas explícitas, más cascada con verificaciones deterministas para los casos con efectos |
