# Sistema por eventos

## Evento

```json
{"id": "…", "tema": "tickets.nuevo", "payload": {…}, "origen": "servicio:crm",
 "correlacion": "…", "causa": "…", "clave": "crm-4711", "creado": 1733300000.0, "profundidad": 0}
```

- `tema`: con puntos, para usar patrones (`tickets.*`).
- `origen`: quién lo escribió: `api:usuario`, `agente:x`, `equipo:x`, `servicio:x`.
- `clave`: idempotencia. Dos eventos con la misma clave son el mismo evento.
- `correlacion` y `causa`: trazabilidad de la cadena completa.
- `profundidad`: longitud de la cadena causal; corta los bucles.

## Quién puede escribir eventos

| Productor | Cómo |
|---|---|
| Un agente | Herramienta `emitir_evento` (si la tiene asignada). |
| Una suscripción | `publicar_resultado_en`: el resultado de la ejecución sale como evento. |
| Una persona | Panel → Lanzar → Publicar un evento. |
| Un servicio | `POST /api/eventos` con token de operador. |
| Una función serverless | `agentica.serverless.lambda_handler`, `gcp_handler` o `azure_handler` (reenvían a la API o ejecutan dentro de la función). |
| Un bus de nube | Publicando directamente en la cola, tema o stream configurado. |

## Buses

| `eventos.bus.tipo` | Opciones | Notas |
|---|---|---|
| `memoria` | `concurrencia` | Pruebas y demos. Se pierde al reiniciar. |
| `sqlite` | `intervalo`, `concurrencia` | Por defecto. Duradero, sin infraestructura. |
| `redis` | `url`, `stream`, `grupo` | Streams con grupo de consumidores. |
| `sqs` | `cola_url`, `region` | Admite también mensajes que llegan por SNS. |
| `eventbridge` | `bus_nombre`, `fuente`, `cola_url` | Publica con `detail-type = tema`. Para consumir, regla de EventBridge → cola SQS. |
| `pubsub` | `proyecto`, `tema`, `suscripcion` | Atributo `tema` en cada mensaje. |
| `servicebus` | `cola` o `tema` + `suscripcion`; `conexion` o `espacio` | Identidad gestionada si se usa `espacio`. |

Todos entregan «al menos una vez». El disparador garantiza que cada evento se
procese una sola vez aunque llegue repetido.

## Suscripciones

```yaml
eventos:
  suscripciones:
    - tema: siniestros.*              # patrón
      filtro: {ramo: hogar}           # igualdad sobre el payload (admite a.b.c)
      equipo: peritaje                # agente o equipo
      entrada: "Siniestro {payload.id}: {payload.descripcion}"
      publicar_resultado_en: siniestros.peritado
      reintentos: 2                   # espera exponencial desde espera_reintento_s
```

## Estados de un evento

`pendiente` → `procesando` → `hecho` | `muerto` | `sin_suscriptor`. Los de la
coreografía interna de un equipo quedan como `interno`. Los `muerto` y
`sin_suscriptor` se pueden reintentar desde el panel.

## Coreografía dentro de un equipo

El modo `coreografia` monta un bus privado para una ejecución: cada agente
escucha temas (`escucha`) y publica otros, sin coordinador, hasta que se publica
el tema final. Esos eventos quedan registrados con la ejecución como
correlación.
