# Gobernanza, control y auditoría

## 1. Principio

Los controles viven en el motor, no en las instrucciones del modelo. Un agente
no puede saltarse un presupuesto, usar una herramienta que no tiene asignada ni
ejecutar una acción que exige aprobación, diga lo que diga su prompt o la
entrada que reciba.

## 2. Controles

| Control | Configuración | Qué pasa al saltar |
|---|---|---|
| Acceso | `seguridad.tokens` (lector < operador < admin) | 401/403. Sin tokens: modo desarrollo, avisado en rojo en el panel. |
| Pausa general | Panel o `POST /api/sistema/pausar` (admin) | No se admiten ejecuciones nuevas (423); las en curso terminan. |
| Presupuesto diario | `presupuesto.max_coste_usd_dia` | No se admiten ejecuciones (429) y se avisa. |
| Presupuesto por ejecución | `max_coste_usd_ejecucion`, `max_tokens_ejecucion`, `max_pasos_ejecucion`, `max_segundos_ejecucion` | Aviso al cruzar `aviso_pct`; corte al llegar al límite. |
| Concurrencia | `max_ejecuciones_concurrentes` | Las nuevas esperan turno. |
| Cascada de eventos | `max_profundidad_eventos` | El evento que la supera no se publica y el origen pasa a la cola de muertos. |
| Herramientas por agente | `agentes.<n>.herramientas` | Llamada denegada, devuelta al modelo como error y auditada. |
| Herramientas prohibidas | `herramientas_prohibidas` | Igual que la anterior, para todos los agentes. |
| HTTP saliente | `dominios_http_permitidos` | `http_get` rechaza el dominio. |
| Aprobación humana | `aprobaciones` por `herramienta` (y opcionalmente `agente`) o por `equipo`/`agente` al arrancar | La rama espera; rechazo o caducidad → la herramienta devuelve error o la ejecución falla. |
| Guardarraíles de entrada | `guardarrailes.bloquear_patrones`, `max_caracteres_entrada` | La ejecución falla con `Bloqueado`. |
| Guardarraíles de salida | Mismos patrones en la respuesta de cada agente | Falla con `Bloqueado`. |
| Datos personales | `guardarrailes.redactar_pii` | Email, teléfono, DNI/NIE, IBAN y tarjeta se sustituyen en la salida final, las trazas y los avisos. Entre agentes no se redactan, porque pueden necesitarlos para trabajar. |
| Acciones con efectos | `@herramienta(..., efectos=True)` | Una llamada idéntica en la misma ejecución (reintento, escalado, traspaso) no se repite ni pide otra aprobación: se devuelve el resultado anterior y se audita `efecto_repetido_evitado`. |
| Precondiciones | `gobernanza.precondiciones` | Se comprueban **antes** de ejecutar una herramienta: la petición original debe pedirlo (`si_entrada`), otra herramienta debe haberse usado antes (`exige_hecho`) o, si el agente tiene asesor, debe haberlo consultado (`exige_consulta`). Si no se cumple, no se ejecuta, el agente recibe el motivo, se audita `precondicion_incumplida` y queda en `_bloqueos`. Las verificaciones llegan tarde para un efecto: un reembolso ya emitido no se deshace. |
| Cuotas por modelo | `gobernanza.cuotas` | Tokens por minuto de un modelo, compartidos por todas las ejecuciones. Al agotarse, la llamada espera; la espera queda en la traza (`espera_cuota_s`). |
| Efectos únicos entre ejecuciones | `gobernanza.efectos_unicos` | Un efecto con la misma clave (p. ej. póliza + importe) en la ventana no se repite aunque venga de otra ejecución: se devuelve el resultado anterior, se audita `efecto_compartido_evitado` y el hecho queda marcado `compartido`. Cerrojo por proceso; con varias instancias hace falta restricción única en el almacén. |
| Verificaciones deterministas | `verificaciones` (por agente o equipo) | Sin modelo: patrones prohibidos, resultados de herramientas que deben comunicarse, herramientas exigidas. `reintentar` (una vez, con los fallos) o `marcar`; queda en `_verificaciones` de la ejecución y avisa con `sistema.verificacion.fallida`. |
| Asesor | `agentes.<n>.asesor`, `asesor_max_usos` | El experto responde sin herramientas ni asesor propio; pasado el tope, la consulta se rechaza y el agente decide solo. |
| Cambios de configuración | `PUT /api/config` (admin) | Se valida antes de aplicar; cada versión queda guardada con autor y hash. |

## 3. Auditoría

Cada acción relevante (lanzar, cancelar, aprobar, rechazar, pausar, configurar,
reintentar un evento, herramienta denegada) se escribe en una tabla en la que
cada registro incluye el hash del anterior. `GET /api/auditoria/verificar` (o
el botón del panel) recorre la cadena y detecta cualquier modificación o
borrado intermedio. Para custodia externa, exporta periódicamente el último
hash a un almacenamiento inmutable (S3 Object Lock, Azure immutable blob, GCS
con retención).

## 4. Procedimientos

- **Incidente (comportamiento inesperado, gasto anómalo):** pausar el sistema,
  revisar la traza de las ejecuciones afectadas, corregir la configuración
  (queda versionada) y reanudar.
- **Alta de una herramienta con efectos (pagos, envíos, borrados):** siempre
  con regla de aprobación al principio; se retira cuando haya historial
  suficiente y con decisión registrada (ADR).
- **Nuevo modelo o proveedor:** añadir su precio en `precios` (el panel avisa
  de los modelos sin precio, cuyo coste contaría como 0).

## 5. Responsabilidades (plantilla)

| Rol | Persona | Puede |
|---|---|---|
| admin | <propietario del sistema> | Configurar, pausar, gestionar tokens |
| operador | <equipo de negocio> | Lanzar, publicar eventos, aprobar, cancelar, reintentar |
| lector | <auditoría, dirección> | Ver todo |
