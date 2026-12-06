# Plataforma agéntica

Base reutilizable para montar **sistemas multiagente gobernados** en cualquier
proyecto: describes agentes, equipos y eventos en un YAML y la plataforma los
ejecuta, los vigila, controla su gasto, pide permiso a una persona cuando toca y
lo documenta todo. Funciona con Claude (API de Anthropic, Bedrock, Vertex o
Foundry, o los endpoints de Claude de un workspace de Databricks) o con cualquier
modelo con API compatible con Chat Completions, y se
despliega en AWS, Google Cloud, Azure o en local.

- **16 modos de colaboración**, anidables: único, secuencial, paralelo, router,
  mapa-reduce, supervisor, jerárquico, planificar-ejecutar, enjambre, reflexión,
  debate, votación, chat de grupo, pizarra, coreografía por eventos y cascada por
  dificultad.
- **Comunicación eficiente entre agentes**: hechos estructurados, asesor experto
  con contexto mínimo, herencia de conocimiento, verificaciones sin modelo y
  acciones con efectos que nunca se duplican.
- **Sistema por eventos**: los escriben agentes, personas, servicios, funciones
  serverless o buses de nube (SQS, EventBridge, Pub/Sub, Service Bus, Redis),
  con idempotencia, reintentos, cola de muertos y límite de cascada.
- **Gobernanza**: roles, presupuestos por ejecución y por día, permisos de
  herramientas, aprobaciones humanas, guardarraíles, redacción de datos
  personales, pausa general y auditoría encadenada con hash.
- **Monitorización y costes**: traza de cada ejecución, coste por equipo,
  agente, modelo y día, actividad en vivo y métricas Prometheus.
- **Panel web** para configurar, lanzar, aprobar y vigilar.
- **Documentación viva**: ficha del sistema con diagrama e informe de cada ejecución.

## Arranque en un minuto (sin claves)

```bash
uv sync                       # o: pip install -e ".[anthropic]"
uv run agentica servir --config ejemplos/demo.yaml
# → http://127.0.0.1:8000
```

La demo usa un proveedor simulado y tiene un equipo por cada modo. Prueba a
publicar un evento `tickets.nuevo` con `{"texto": "No puedo pagar"}` desde
**Lanzar** y míralo en **Panel** y **Ejecuciones**.

## Con Claude

```bash
export ANTHROPIC_API_KEY=…            # o `ant auth login`
export AGENTICA_TOKEN_ADMIN=$(openssl rand -hex 24)
PYTHONPATH=. uv run agentica servir --config ejemplos/soporte-claude.yaml
```

Atención a clientes de seguros: triaje → especialista con herramientas →
redacción revisada, disparado por eventos y con reembolsos aprobados por una
persona. Por defecto usa `claude-opus-5-5` con el fallback de rechazos en
servidor activado.

## Montar tu caso de uso

1. Copia `ejemplos/soporte-claude.yaml` y describe tus agentes y equipos
   (elige el modo con [docs/modos.md](docs/modos.md)).
2. Escribe tus herramientas con `@herramienta` (ver
   `ejemplos/herramientas_seguros.py`) y decláralas en `modulos_herramientas`.
3. Pon reglas de aprobación a toda herramienta con efectos.
4. `agentica validar mi.yaml` y `agentica doc mi.yaml > SISTEMA.md`.
5. Pruébalo con el proveedor simulado y un guion (ver `tests/test_caso_seguros.py`).
6. Despliega con la imagen Docker en tu nube ([docs/despliegue-nubes.md](docs/despliegue-nubes.md)).

## Órdenes

```
agentica servir   --config X.yaml [--host --port]
agentica ejecutar --config X.yaml OBJETIVO "entrada"
agentica validar  X.yaml
agentica doc      X.yaml
agentica modos
agentica emitir   --url URL TEMA '{"json": 1}' [--token T]
```

## Documentación

| Documento | Contenido |
|---|---|
| [docs/arquitectura.md](docs/arquitectura.md) | Componentes, flujos, ejes transversales, extensión, límites |
| [docs/plan.md](docs/plan.md) | Estado por fases, siguientes tareas, riesgos y decisiones |
| [docs/modos.md](docs/modos.md) | Catálogo de modos y cómo elegir |
| [docs/comunicacion-agentes.md](docs/comunicacion-agentes.md) | Arquitecturas de comunicación, problemas y controles |
| [docs/experimentos/](docs/experimentos/README.md) | Bitácora de experimentos reales: hipótesis, errores y resultados |
| [docs/gobernanza.md](docs/gobernanza.md) | Controles, auditoría y procedimientos |
| [docs/eventos.md](docs/eventos.md) | Modelo de evento, buses, suscripciones |
| [docs/despliegue-nubes.md](docs/despliegue-nubes.md) | AWS, Google Cloud, Azure, serverless, escalado |
| [docs/adr/](docs/adr/) | Decisiones de diseño |

## Tests

```bash
uv run pytest            # 78 tests, sin red ni claves
```
