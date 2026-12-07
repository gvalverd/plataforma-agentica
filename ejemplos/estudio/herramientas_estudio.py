"""Las cuatro herramientas de seguros sobre la cartera sintética del estudio.

Mismos nombres y esquemas que `ejemplos/herramientas_seguros.py`, para que las
normas y precondiciones congeladas valgan sin cambios. No cargar los dos módulos
en el mismo proceso: registran los mismos nombres.
"""
from agentica.herramientas import herramienta
from ejemplos.estudio.cartera import POLIZAS, RECIBOS, numero_siniestro


def _id(args: dict) -> str:
    return str(args.get("poliza", "")).strip().upper()


@herramienta("consultar_poliza", "Devuelve producto, estado, franquicia y coberturas de una póliza.",
             {"type": "object", "properties": {"poliza": {"type": "string", "description": "p. ej. P-1001"}},
              "required": ["poliza"]})
def consultar_poliza(args, ctx):
    return POLIZAS.get(_id(args), {"error": "Póliza no encontrada"})


@herramienta("consultar_recibos", "Devuelve los recibos de una póliza (importe y número de cobros por mes) y "
             "la fecha del próximo recibo.",
             {"type": "object", "properties": {"poliza": {"type": "string"}}, "required": ["poliza"]})
def consultar_recibos(args, ctx):
    return RECIBOS.get(_id(args), {"error": "Póliza no encontrada"})


@herramienta("abrir_siniestro", "Abre un expediente de siniestro y devuelve su número.",
             {"type": "object", "properties": {"poliza": {"type": "string"}, "causa": {"type": "string"},
                                               "descripcion": {"type": "string"}},
              "required": ["poliza", "causa", "descripcion"]}, efectos=True)
async def abrir_siniestro(args, ctx):
    numero = numero_siniestro(_id(args), str(args.get("causa", "")))
    await ctx.emitir("siniestros.abierto", {"siniestro": numero, **args})
    return {"siniestro": numero, "estado": "abierto"}


@herramienta("emitir_reembolso", "Ordena un reembolso al cliente. Requiere aprobación humana.",
             {"type": "object", "properties": {"poliza": {"type": "string"}, "importe": {"type": "number"},
                                               "motivo": {"type": "string"}},
              "required": ["poliza", "importe", "motivo"]}, efectos=True)
def emitir_reembolso(args, ctx):
    return {"orden": f"R-{_id(args)}-{int(float(args['importe']) * 100)}", "estado": "ordenado"}
