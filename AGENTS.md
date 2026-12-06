# Reglas para trabajar en este repo

## Prioridades

1. **Resultado correcto**: cada cambio lleva su test; `uv run pytest` en verde.
2. **Coste y tiempo**: ningún cambio debe multiplicar llamadas al modelo ni
   romper los límites de gobernanza.
3. **Compatibilidad**: la configuración YAML es un contrato. Un cambio que rompe
   configuraciones existentes necesita ADR y nota en `docs/plan.md`.

## Normas

- Los controles de gobernanza se implementan en el motor, nunca solo en prompts.
- Código de nube y de proveedores: dependencias opcionales e importación tardía.
- El proveedor simulado debe poder ejecutar cualquier configuración; si un modo
  nuevo no termina con él, el modo tiene un bucle sin tope.
- Nada de llamadas reales a modelos ni a nubes en los tests.
- Al cambiar un módulo, actualiza en el mismo bloque de trabajo su documento en
  `docs/` y el estado de `docs/plan.md`.
- Commits pequeños, en español, sin atribuciones a la IA; solo cuando se pidan.

## Trabajo con varios agentes

Para desarrollar este repo con varios agentes de Claude Code en paralelo, usa la
plantilla `plantilla-orquestador-agentes` (reserva de ficheros, tablero,
revisor independiente). Zonas que conviene reservar juntas: `motor.py` +
`gobernanza.py`; cada fichero de `modos/`; `eventos/`; `web/`.
