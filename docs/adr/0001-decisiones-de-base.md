# ADR 0001 · Decisiones de base

**Fecha:** 2026-12-04 · **Estado:** aceptada

## Contexto

Se necesita una base reutilizable para sistemas multiagente en proyectos
distintos, independiente de nube y de proveedor de modelos, con gobernanza y
monitorización desde el primer día.

## Decisiones

1. **Configuración declarativa (YAML + Pydantic) como contrato.** El sistema
   entero se describe en un fichero validado; cambiar de modo, de modelo o de
   bus no exige tocar código. Las herramientas del caso de uso son el único
   código propio.
2. **Bucle de agente propio, no el de un SDK.** La gobernanza tiene que
   intervenir antes de cada llamada al modelo y a cada herramienta (presupuesto,
   permisos, aprobaciones) y el bucle debe ser el mismo para cualquier
   proveedor. Por eso no se usa el tool runner del SDK de Anthropic ni Managed
   Agents; ambos siguen siendo buenas opciones para agentes sueltos fuera de
   esta plataforma.
3. **Claude por el SDK oficial `anthropic`**, con sus clientes dedicados para
   Bedrock (Mantle), Vertex y Foundry. Modelo por defecto `claude-opus-5-5`.
   Fallback de rechazos en servidor activado por defecto en la API de Anthropic
   para los modelos que lo admiten. Otros fabricantes, por Chat Completions.
4. **Conversación en formato nativo del proveedor.** Evita perder bloques
   (razonamiento, resultados de herramientas) al traducir entre formatos.
5. **Roles de decisión con salida estructurada** (JSON Schema validado por el
   proveedor) en lugar de analizar texto libre.
6. **Eventos «al menos una vez» con idempotencia en el disparador.** Es lo que
   garantizan todos los buses gestionados; la deduplicación se hace una vez, en
   el almacén.
7. **SQLite por defecto**, detrás de una interfaz única, para que la plantilla
   arranque sin infraestructura. PostgreSQL cuando haga falta escalar.
8. **Panel sin dependencias externas** (JavaScript plano), para que funcione
   en redes corporativas cerradas.
9. **Proveedor simulado determinista** para tests, demos y CI sin claves ni coste.

## Consecuencias

- Hay que mantener el bucle de agente al día con la API de cada proveedor.
- Escalar en horizontal exige el almacén PostgreSQL (plan, F8).
