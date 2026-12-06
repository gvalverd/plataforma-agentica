# Arquitectura

> Qué piezas tiene la plataforma, cómo se relacionan y por dónde se extiende.
> Estado de cada pieza y lo que falta: [plan.md](plan.md).

## 1. Propósito

Una base reutilizable para montar sistemas multiagente en cualquier proyecto:
se describe el sistema en un YAML (agentes, equipos, modo de colaboración,
eventos, reglas de gobierno) y la plataforma lo ejecuta, lo vigila, controla su
gasto, pide permiso a personas cuando toca y deja todo documentado y auditado.
Sirve con Claude (API de Anthropic, Bedrock, Vertex, Foundry o Databricks) o con cualquier
modelo con API compatible con Chat Completions, y se despliega en AWS, Google
Cloud, Azure o en local.

## 2. Vista general

```mermaid
flowchart TB
  subgraph Entradas
    UI[Panel web]
    API[API REST]
    CLI[CLI]
    SL[Funciones serverless<br/>Lambda · Cloud Functions · Azure Functions]
    EXT[Servicios externos<br/>SQS · EventBridge · Pub/Sub · Service Bus · Redis]
  end
  subgraph Plataforma
    MOT[Motor]
    MOD[Modos de colaboración<br/>16 patrones]
    AG[Bucle de agente]
    GOB[Gobernanza<br/>presupuesto · permisos · aprobaciones · guardarraíles]
    BUS[Bus de eventos + disparador]
    OBS[Observabilidad<br/>trazas · métricas · actividad en vivo]
    NOT[Notificaciones]
    DOC[Documentación viva<br/>ficha del sistema · informes]
    ALM[(Almacén<br/>ejecuciones · trazas · eventos · aprobaciones · auditoría · versiones de config)]
  end
  subgraph Proveedores
    C1[Claude · API de Anthropic]
    C2[Claude · Bedrock / Vertex / Foundry / Databricks]
    O1[Otros modelos · Chat Completions]
  end
  UI --> API --> MOT
  CLI --> MOT
  SL --> API
  EXT <--> BUS
  BUS --> MOT
  MOT --> MOD --> AG
  AG --> C1 & C2 & O1
  GOB -. controla .- MOT & AG
  MOT & AG --> OBS --> NOT
  OBS --> UI
  MOT --> DOC
  MOT & GOB & BUS & OBS --> ALM
```

## 3. Componentes

| Componente | Código | Responsabilidad |
|---|---|---|
| Configuración | `config.py` | Modelo Pydantic del YAML. Valida referencias, roles de cada modo, ciclos entre equipos, proveedores, canales. Un error de configuración nunca llega a ejecución. |
| Motor | `motor.py` | Ciclo de vida de las ejecuciones, bucle de agente, herramientas, emisión de eventos, recarga de configuración. |
| Modos | `modos/` | 16 patrones de colaboración, incluida la cascada por dificultad. Cada uno orquesta llamadas a `motor.participante()`, que ejecuta un agente o, recursivamente, otro equipo. |
| Proveedores | `proveedores/` | Contrato común (`paso`, `anadir_resultados`, `anadir_usuario`) con la conversación en formato nativo. Claude (4 vías), Chat Completions y simulado. |
| Herramientas | `herramientas.py` | Registro con decorador. Integradas: eventos, pizarra, fecha, cálculo seguro, HTTP con lista blanca. Las del caso de uso van en módulos propios. |
| Gobernanza | `gobernanza.py` | Admisión, presupuestos, guardarraíles, permisos de herramientas, aprobaciones humanas, pausa. |
| Comunicación | `motor.py` (hechos, asesor, efectos), `verificacion.py`, `modos/escalado.py` | Hechos estructurados escritos solo por el motor, idempotencia de acciones con efectos, consulta a experto con contexto mínimo, verificaciones deterministas. Ver [comunicacion-agentes.md](comunicacion-agentes.md). |
| Eventos | `eventos/` | Modelo de evento, 7 buses intercambiables, disparador por suscripciones con idempotencia, reintentos y cola de muertos. |
| Observabilidad | `observabilidad.py` | Trazas jerárquicas, precios y coste, canal de actividad en vivo, métricas Prometheus. |
| Notificaciones | `notificaciones.py` | Reglas de actividad → canales (consola, webhook, Slack, Teams, email). |
| Documentación | `documentacion.py` | Ficha del sistema con diagrama Mermaid; informe Markdown de cada ejecución. |
| Almacén | `almacen.py` | SQLite (WAL). Interfaz única para poder cambiarlo por PostgreSQL. |
| Nubes | `nubes/`, `eventos/nube.py`, `serverless.py` | Secretos, artefactos, buses gestionados y entradas serverless de AWS, GCP y Azure. |
| API y panel | `api.py`, `web/` | REST con roles, SSE, métricas y la interfaz web. |

## 4. Flujos principales

### 4.1 Una ejecución

```mermaid
sequenceDiagram
  participant C as Cliente (API/evento)
  participant M as Motor
  participant G as Gobernanza
  participant Mo as Modo del equipo
  participant A as Bucle de agente
  participant P as Proveedor
  C->>M: lanzar(objetivo, entrada)
  M->>G: verificar_admision (pausa, presupuesto diario)
  M-->>C: id de ejecución (202)
  M->>G: ¿aprobación de arranque?
  M->>Mo: ejecutar(equipo, entrada)
  loop cada participante
    Mo->>A: participante(nombre, entrada[, esquema])
    loop hasta respuesta final
      A->>G: presupuesto.verificar()
      A->>P: paso(conversación, herramientas, esquema)
      P-->>A: texto | llamadas a herramientas | rechazo
      A->>G: ¿herramienta permitida? ¿aprobación?
    end
  end
  M->>M: redactar datos personales, cerrar, informe, aviso
```

### 4.2 Un evento

1. Llega por la API (`POST /api/eventos`), por una función serverless, por el
   bus de una nube o lo publica un agente con `emitir_evento`.
2. Se guarda con estado `pendiente` (o se ignora si su `clave` ya existe).
3. El bus lo entrega al disparador, que lo **reclama una sola vez**.
4. Cada suscripción cuyo tema y filtro encajan lanza su agente o equipo con
   la entrada renderizada (`{payload.campo}`).
5. Fallos: reintento con espera exponencial; los cortes de gobernanza no se
   reintentan. Agotados los intentos → `muerto` (reintentable desde el panel).
6. Si la suscripción lo pide, el resultado se publica como un evento nuevo con
   `causa` y `correlacion` encadenadas y `profundidad + 1` (límite configurable).

### 4.3 Una aprobación humana

La regla (por herramienta, agente o equipo) pausa esa rama de la ejecución
(estado `esperando`), crea la aprobación, avisa por los canales configurados y
espera la decisión desde el panel o la API. Una decisión tomada en otra
instancia con el mismo almacén también se detecta. Si caduca, cuenta como
rechazo. Todo queda en la auditoría.

## 5. Ejes transversales

| Eje | Qué hay | Dónde se ve |
|---|---|---|
| **Gobernanza** | Configuración validada y versionada; roles lector/operador/admin; presupuestos por ejecución y por día; permisos de herramientas por agente y prohibiciones globales; aprobaciones humanas; guardarraíles; pausa general; límite de concurrencia y de cascada de eventos; auditoría encadenada con hash. | Panel → Gobernanza y Configuración. [gobernanza.md](gobernanza.md) |
| **Monitorización** | Traza de cada ejecución (ejecución → equipo → agente → modelo/herramienta) con tiempos, tokens y coste; actividad en vivo (SSE); métricas Prometheus; estado de eventos. | Panel → Panel y Ejecuciones; `/metrics` |
| **Control de costes** | Precio por modelo (ampliable), coste por llamada, por ejecución, por equipo, agente, modelo y día; aviso al cruzar el umbral y corte al agotar el presupuesto. | Panel → Costes; `/api/costes` |
| **Orquestación** | 16 modos, anidables, con hechos compartidos, asesor y cascada por dificultad; eventos dentro de una ejecución (coreografía) y entre ejecuciones y sistemas (suscripciones). | Panel → Modos y Lanzar. [modos.md](modos.md) |
| **Comunicación** | Hacia personas: avisos por reglas y panel. Hacia sistemas: API, webhooks, eventos de salida. Entre agentes: modos, pizarra compartida, eventos. | [eventos.md](eventos.md) |
| **Documentación** | Ficha del sistema generada desde la configuración; informe por ejecución guardado en local o en la nube; historial de versiones de configuración. | Panel → Configuración; `agentica doc` |

## 6. Puntos de extensión

| Para… | Haz esto |
|---|---|
| Una herramienta del caso de uso | Decorador `@herramienta` en un módulo propio y declararlo en `modulos_herramientas`. |
| Un modo de colaboración nuevo | Subclase de `Modo` + `registrar_modo()`. |
| Otro proveedor de modelos | Implementar `Proveedor` + `registrar_tipo()`. |
| Otro bus de eventos | Subclase de `BusSondeo` (tres métodos: recibir, convertir, confirmar). |
| Otro canal de aviso | Añadir el tipo en `Notificador._enviar`. |
| Otro almacén (PostgreSQL) | Reimplementar los métodos públicos de `Almacen`. |

## 7. Relación con la plantilla de orquestación de desarrollo

`plantilla-orquestador-agentes` organiza a agentes de **Claude Code que
programan** un repositorio (tiempo de desarrollo). Esta plataforma ejecuta
**agentes de negocio en producción** (tiempo de ejecución). Comparten las ideas
de fondo (niveles con puertas, semáforos, reserva de recursos, un único
escritor del estado, auditoría), pero son productos distintos: la plantilla se
usa para construir el caso de uso sobre esta plataforma.

## 8. Límites conocidos (versión 0.1)

- Almacén SQLite: una instancia o varias en el mismo disco. Para escalar en
  horizontal hace falta el almacén PostgreSQL (plan, fase F6).
- La actividad en vivo (SSE) y las esperas de aprobación son por proceso; con
  varias instancias, cada panel ve la actividad de la suya (las decisiones sí
  se comparten vía almacén).
- Los buses de nube están implementados contra los SDK oficiales y probados con
  clientes simulados, no contra cuentas reales (fase F5).
- No exporta trazas OpenTelemetry todavía; las métricas sí en formato Prometheus.
- El bucle de agente no usa todavía streaming ni caché de prompts.
