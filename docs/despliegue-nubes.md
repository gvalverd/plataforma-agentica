# Despliegue en nubes y entornos

Una sola imagen (`Dockerfile`) y un YAML por entorno. Lo que cambia entre
nubes son cuatro piezas, todas por configuración:

| Pieza | AWS | Google Cloud | Azure | Local |
|---|---|---|---|---|
| Cómputo | ECS Fargate, App Runner, EKS | Cloud Run, GKE | Container Apps, AKS | Docker, `agentica servir` |
| Modelos (Claude) | `tipo: bedrock` | `tipo: vertex` | `tipo: foundry` | `tipo: anthropic` |
| Modelos (Claude) en Databricks | `tipo: databricks` | `tipo: databricks` | `tipo: databricks` | — |
| Bus de eventos | `sqs` / `eventbridge` | `pubsub` | `servicebus` | `sqlite` / `redis` |
| Secretos | `aws:id[#campo]` (Secrets Manager) | `gcp:projects/…/versions/latest` | `azure:https://vault…/nombre` | `env:VAR` |
| Artefactos (informes) | `s3://…` | `gs://…` | `https://cuenta.blob…/contenedor` | carpeta |
| Entrada serverless | Lambda → `lambda_handler` | Cloud Functions/Eventarc → `gcp_handler` | Functions → `azure_handler` | — |
| Métricas | `/metrics` → Prometheus administrado / CloudWatch Agent | Managed Prometheus | Azure Monitor (Prometheus) | Prometheus + Grafana |

Las credenciales salen siempre de la identidad del servicio (rol IAM, cuenta de
servicio, identidad gestionada). No hace falta poner claves en el YAML.

## Fragmentos de configuración

### AWS

```yaml
proveedores:
  claude: {tipo: bedrock, region: eu-west-1}
modelo_por_defecto: claude:claude-opus-5-5     # se envía como anthropic.claude-opus-5-5
precios: {claude-opus-5-5: [4.0, 20.0]}         # ajusta al precio de Bedrock de tu región
eventos:
  bus: {tipo: eventbridge, opciones: {bus_nombre: agentica, cola_url: "https://sqs.eu-west-1.amazonaws.com/123/agentica-entrada"}}
seguridad:
  tokens: [{token: "aws:agentica/tokens#admin", rol: admin}]
nube:
  artefactos: {tipo: s3, destino: s3://mi-bucket/agentica/informes}
```

Permisos del rol de la tarea: `bedrock:InvokeModel*`, `sqs:ReceiveMessage`,
`sqs:DeleteMessage`, `events:PutEvents`, `secretsmanager:GetSecretValue`,
`s3:PutObject`. Instalación: `pip install "agentica[anthropic,aws]"`.

### Google Cloud

```yaml
proveedores:
  claude: {tipo: vertex, proyecto: mi-proyecto, region: global}
modelo_por_defecto: claude:claude-opus-5-5
eventos:
  bus: {tipo: pubsub, opciones: {proyecto: mi-proyecto, tema: agentica, suscripcion: agentica-motor}}
seguridad:
  tokens: [{token: "gcp:projects/mi-proyecto/secrets/agentica-admin/versions/latest", rol: admin}]
nube:
  artefactos: {tipo: gcs, destino: gs://mi-bucket/agentica/informes}
```

Roles de la cuenta de servicio: `aiplatform.user`, `pubsub.publisher`,
`pubsub.subscriber`, `secretmanager.secretAccessor`, `storage.objectCreator`.
Instalación: `pip install "agentica[anthropic,gcp]"`.

### Azure

```yaml
proveedores:
  claude: {tipo: foundry, recurso: mi-recurso-foundry, api_key: "azure:https://mi-vault.vault.azure.net/foundry-key"}
modelo_por_defecto: claude:claude-opus-5-5
eventos:
  bus: {tipo: servicebus, opciones: {espacio: mi-espacio.servicebus.windows.net, cola: agentica}}
seguridad:
  tokens: [{token: "azure:https://mi-vault.vault.azure.net/agentica-admin", rol: admin}]
nube:
  artefactos: {tipo: azure_blob, destino: https://micuenta.blob.core.windows.net/agentica/informes}
```

Roles de la identidad gestionada: `Azure Service Bus Data Sender/Receiver`,
`Key Vault Secrets User`, `Storage Blob Data Contributor`.
Instalación: `pip install "agentica[anthropic,azure]"`.

### Otros modelos (cualquier nube)

```yaml
proveedores:
  azure_openai:
    tipo: openai_compat
    base_url: https://mi-recurso.openai.azure.com/openai/deployments/mi-despliegue
    cabeceras: {api-key: "azure:https://mi-vault.vault.azure.net/aoai-key"}
    parametros: {api-version: "2024-10-21"}
  local: {tipo: openai_compat, base_url: http://ollama:11434/v1}
agentes:
  clasificador: {modelo: "local:qwen2.5:14b"}
precios: {"qwen2.5:14b": [0, 0]}
```

## Claude en Databricks

Si la organización consume Claude a través de un workspace de Databricks (en
cualquier nube), usa los endpoints `databricks-claude-*` con `tipo: databricks`.
Verificado el 2026-12-06 contra un workspace de Azure con Haiku 5.5, Sonnet 5.5 y
Opus 5.5:

```yaml
proveedores:
  databricks:
    tipo: databricks
    base_url: https://adb-XXXX.azuredatabricks.net     # o DATABRICKS_HOST
    api_key: databricks:mi_perfil                     # PAT de ~/.databrickscfg; en servidor, env:DATABRICKS_TOKEN o un secreto
agentes:
  triaje: {modelo: "databricks:claude-haiku-5-5"}     # se llama al endpoint databricks-claude-haiku-5-5
```

- Usa la **API nativa de Anthropic** del workspace (`<host>/serving-endpoints/anthropic`).
  La API compatible con OpenAI (`/serving-endpoints/chat/completions`) **rechaza
  la salida estructurada** con los Claude actuales («requires forced tool use,
  which newer Anthropic models reject»), y los modos con roles de decisión la necesitan.
- Los servicios de Unity Gateway (`system.ai.*`) también exponen `/ai-gateway/anthropic`,
  pero solo si están publicados en el workspace; en el probado no lo estaban.
- El fallback de rechazos de Anthropic no se aplica por esta vía.
- El coste de la plataforma se calcula con precios de lista de Anthropic; Databricks
  factura en DBU con su tarifa. Para la cifra exacta, `system.billing.usage`.

## Serverless

**Reenvío** (recomendado): la función solo traduce el evento de la nube y lo
publica en la plataforma.

- AWS Lambda con disparador SQS, SNS, EventBridge, S3, Kinesis o URL de
  función: handler `agentica.serverless.lambda_handler`, variables
  `AGENTICA_URL` y `AGENTICA_TOKEN`.
- Google Cloud Functions (2.ª gen.) / Eventarc: `agentica.serverless.gcp_handler`.
- Azure Functions (Service Bus o Event Grid): `agentica.serverless.azure_handler`.

**Embebido**: sin `AGENTICA_URL`, la función ejecuta el equipo de
`AGENTICA_OBJETIVO` (o las suscripciones) con la config de `AGENTICA_CONFIG`.
Sirve para cargas puntuales; el almacén debe ser compartido o efímero.

## Escalado

Una instancia con SQLite cubre la mayoría de pilotos. Para varias instancias:
bus gestionado (SQS/Pub/Sub/Service Bus/Redis) + almacén compartido. El almacén
PostgreSQL está en el plan (F6); hasta entonces, una instancia por sistema con
disco persistente (EFS, Filestore, Azure Files).
