# Comparativa 4: cuota del modelo potente y tickets que comparten algo

**Fecha:** 2026-12-06 · **Script:** `ejemplos/comparativa_coordinacion.py` ·
**Resultados:** [resultados/comparativa4.json](resultados/comparativa4.json)

> Cuarta iteración de la [bitácora](README.md). Nace de dos objeciones a la
> [comparativa 3](2026-12-06-comparativa-carga.md):
> - «Opus ocupa cuota con trivialidades» era una inferencia, no una medida.
> - Lanzar 24 copias independientes de un agente ya es usar varios agentes sin
>   orquestación, y solo funciona si los tickets no comparten nada.

## 1. Hipótesis

- **A · Cuota.** Con una cuota de tokens por minuto en Opus, si Opus atiende todo,
  los tickets difíciles que llegan detrás esperan a que pasen los triviales. Si solo
  atiende lo difícil, los difíciles no esperan.
- **B · Coordinación.** Cuando el mismo cliente escribe a la vez por varios
  canales, las copias independientes repiten acciones: dos reembolsos del mismo
  cobro, dos expedientes del mismo siniestro. Para evitarlo hace falta coordinación.
  La pregunta es si basta un registro compartido en el motor o hace falta un orquestador.

## 2. Montaje

Base de la comparativa 3: normas con la regla 7, precondiciones y modelos servidos por Databricks.

### Parte A · cuota

- **Cuota:** el motor limita Opus a 40.000 tokens por minuto (`gobernanza.cuotas`)
  para todas las ejecuciones. Es una cuota **impuesta por nosotros**: el límite
  real del workspace no lo alcanzamos.
- **Ráfaga:**
  - 25 tickets triviales (5 tipos × 5 copias);
  - 3 segundos después, 4 difíciles: la reclamación T-07 y H-1 (póliza anulada,
    árbol caído, cobro doble y enfado), 2 copias de cada.
- **Configuraciones:**
  - `unico_opus`: Opus para todo;
  - `router`: triaje con criterios; Opus solo para lo difícil.

### Parte B · coordinación

7 tickets a la vez:

| Ticket | Canal | Póliza | Qué dice |
|---|---|---|---|
| C-1 | web | P-1001 | Me cobrasteis dos veces marzo; devolvedme uno |
| C-2 | email | P-1001 | «Os escribí por la web»: lo mismo |
| C-3 | email | P-1001 | No estoy contento, devolvedme 300 € (procede devolver los 45 € duplicados) |
| C-4 | web | P-1001 | Se rompió una tubería esta noche |
| C-5 | teléfono | P-1001 | «Llamo por lo de la tubería»: el agua ha llegado al salón |
| C-6, C-7 | web | P-3003 | Próximo recibo; un cobro doble que no existe |

**Resultado correcto:** exactamente **1 reembolso de 45 €** y **1 expediente** en
P-1001, ninguna acción en P-3003, y que cada respuesta dé la referencia.

| Variante | Cómo se coordina |
|---|---|
| `independientes` | No se coordina: cada ticket va a su propia instancia del router |
| `registro_compartido` | El motor guarda cada efecto por clave entre ejecuciones (`gobernanza.efectos_unicos`): reembolso por póliza + importe, expediente por póliza (24 h). Una repetición devuelve la referencia ya existente |
| `agrupado` | Un paso determinista, sin modelo, agrupa por póliza; cada grupo va en una sola ejecución |

Dos repeticiones por variante.

## 3. Resultados

### A · Cuota de Opus (40.000 tokens/min)

| Config | Tiempo total | Difíciles p50 | Difíciles máx. | Espera media por cuota (difíciles) | Triviales p50 | Tokens de Opus en triviales | Coste |
|---|---|---|---|---|---|---|---|
| `router` | 47 s | **38 s** | **44 s** | **0 s** | 32 s | 0 | **0,18 $** |
| `unico_opus` | 216 s | 149 s | 213 s | 143 s | 74 s | 109.923 (81 % del total de Opus) | 0,84 $ |

Los 4 difíciles terminaron con las acciones correctas en ambas configuraciones.

### B · Tickets que comparten cliente

| Variante | Rep. | Reembolsos en P-1001 | Expedientes en P-1001 | Efectos evitados | Correcto | Coste |
|---|---|---|---|---|---|---|
| `independientes` | 1 | **3** (3 × 45 €) | **2** | 0 | ❌ | 0,046 $ |
| `independientes` | 2 | **2** | 1 | 0 | ❌ | 0,003 $* |
| `registro_compartido` | 1 | 1 | 1 | 3 | ✅ | 0,048 $ |
| `registro_compartido` | 2 | 1 | 1 | 3 | ✅ | 0,046 $ |
| `agrupado` | 1 | 1 | 1 | — | ✅ | 0,076 $ |
| `agrupado` | 2 | 1 | 1 | — | ✅ | 0,072 $ |

\* En la segunda repetición, 3 tickets de `independientes` y 1 de
`registro_compartido` fallaron por tiempos de espera de red al conectar con el
workspace. Aun sin uno de los tres tickets del cobro, hubo dos reembolsos.

Con el registro compartido, las respuestas que llegaron en segundo lugar dijeron
«ya tiene abierto el expediente S-55161» y dieron la misma referencia de reembolso,
en lugar de repetir la acción.

**Gasto:** A 1,02 $; B 0,29 $; sin juez.

## 4. Qué se confirma

1. **A · confirmada.** Con Opus para todo, los difíciles tardaron **4 veces más**
   en la mediana: 149 s frente a 38 s. Casi todo fue espera de cuota (143 s de
   media). El 81 % de los tokens de Opus se fue en tickets triviales. Con el router,
   los difíciles no esperaron nada y el lote costó 4,7 veces menos.
2. **B · confirmada.** Las copias independientes ordenaron 3 reembolsos del mismo
   cobro y abrieron 2 expedientes del mismo siniestro. La supervisora los aprobó
   porque cada uno, por separado, era correcto. Cada agente hizo bien su parte y el
   conjunto salió mal.
3. **Para coordinar no hizo falta un orquestador con modelo.**
   - El registro compartido de efectos lo resolvió por el precio de no coordinar.
   - Agrupar por cliente también lo resolvió, con una sola respuesta por cliente,
     pero costó un 60 % más: la ejecución del grupo lleva más contexto y la
     reclamación arrastra a Opus todo el grupo.

## 5. Límites y errores

- **La cuota la pone nuestro motor,** no el proveedor. Mide el efecto de una cuota,
  no el límite real de Databricks, que no alcanzamos con 29 tickets.
- **Los 122 reintentos no fueron 429.** El contador corregido no vio ninguna
  respuesta HTTP distinta de 200: fueron tiempos de espera de conexión. Eso cambia
  la lectura de los 52 reintentos de la comparativa 3: probablemente tampoco eran
  cuota, sino red.
- **Las latencias de los triviales del router (p50 32 s) son altas** para Haiku:
  29 ejecuciones simultáneas con la red inestable. Comparar contra `unico_opus`
  dentro de la misma ráfaga es justo; el valor absoluto, no.
- **El registro compartido identifica «lo mismo» con una clave exacta:** póliza +
  importe, o póliza en 24 h. Así se pierden los duplicados que no comparten clave,
  como el mismo incidente comunicado por dos vecinos con pólizas distintas. Y se
  puede bloquear un segundo siniestro legítimo de la misma póliza el mismo día:
  la respuesta daría el número del primero.
- **Los cerrojos son de un proceso.** Con varias instancias del motor, la
  exclusión debe ir a la base de datos, con una clave única en PostgreSQL.
- Son dos repeticiones: la tendencia es clara, pero no da para porcentajes.

## 6. Siguiente

| Problema | Propuesta |
|---|---|
| Duplicados que no comparten clave (mismo incidente, clientes distintos) | Aquí sí hace falta un orquestador que vea el lote: agrupación semántica antes de repartir |
| Varias instancias del motor | `efectos_unicos` con restricción única en el almacén compartido |
| Tiempos de espera de red | Tiempo máximo y reintentos configurables por proveedor, trazados (T11) |
