"""Herramientas de ejemplo de un caso de uso (seguros). En un proyecto real,
estas funciones llamarían a vuestras APIs o bases de datos.

Se cargan declarando el módulo en la configuración:
    modulos_herramientas: [ejemplos.herramientas_seguros]
y arrancando con el directorio del proyecto en el PYTHONPATH (PYTHONPATH=.).
"""
from agentica.herramientas import herramienta

_POLIZAS = {
    "P-1001": {"titular": "Ana Pérez", "producto": "Hogar", "estado": "vigente", "franquicia": 150,
               "coberturas": ["daños por agua", "incendio", "robo", "responsabilidad civil"]},
    "P-2002": {"titular": "Luis Gómez", "producto": "Auto", "estado": "impagada", "franquicia": 300,
               "coberturas": ["responsabilidad civil", "lunas", "asistencia en viaje"]},
    "P-3003": {"titular": "Marta Ruiz", "producto": "Vida", "estado": "vigente", "franquicia": 0,
               "coberturas": ["fallecimiento", "invalidez absoluta"]},
    "P-4004": {"titular": "Jorge Sanz", "producto": "Hogar", "estado": "anulada", "franquicia": 150,
               "coberturas": [], "anulada_desde": "2026-06-30"},
}

_RECIBOS = {
    "P-1001": {"recibos": [{"mes": "2026-03", "importe": 45, "cobros": 2}, {"mes": "2026-04", "importe": 45,
                                                                           "cobros": 1}],
               "proximo_recibo": "2027-01-05"},
    "P-2002": {"recibos": [{"mes": "2026-11", "importe": 62, "cobros": 0, "estado": "impagado"}],
               "proximo_recibo": None},
    "P-3003": {"recibos": [{"mes": "2026-04", "importe": 30, "cobros": 1}], "proximo_recibo": "2027-04-01"},
    "P-4004": {"recibos": [], "proximo_recibo": None},
}


@herramienta("consultar_poliza", "Devuelve producto, estado, franquicia y coberturas de una póliza.",
             {"type": "object", "properties": {"poliza": {"type": "string", "description": "p. ej. P-1001"}},
              "required": ["poliza"]})
def consultar_poliza(args, ctx):
    return _POLIZAS.get(args["poliza"].upper(), {"error": "Póliza no encontrada"})


@herramienta("consultar_recibos", "Devuelve los recibos de una póliza (importe y número de cobros por mes) y "
             "la fecha del próximo recibo.",
             {"type": "object", "properties": {"poliza": {"type": "string"}}, "required": ["poliza"]})
def consultar_recibos(args, ctx):
    return _RECIBOS.get(args["poliza"].upper(), {"error": "Póliza no encontrada"})


@herramienta("abrir_siniestro", "Abre un expediente de siniestro y devuelve su número.",
             {"type": "object", "properties": {"poliza": {"type": "string"}, "causa": {"type": "string"},
                                               "descripcion": {"type": "string"}},
              "required": ["poliza", "causa", "descripcion"]}, efectos=True)
async def abrir_siniestro(args, ctx):
    numero = f"S-{abs(hash((args['poliza'], args['causa']))) % 100000:05d}"
    await ctx.emitir("siniestros.abierto", {"siniestro": numero, **args})
    return {"siniestro": numero, "estado": "abierto"}


@herramienta("emitir_reembolso", "Ordena un reembolso al cliente. Requiere aprobación humana.",
             {"type": "object", "properties": {"poliza": {"type": "string"}, "importe": {"type": "number"},
                                               "motivo": {"type": "string"}},
              "required": ["poliza", "importe", "motivo"]}, efectos=True)
def emitir_reembolso(args, ctx):
    return {"orden": f"R-{args['poliza']}-{int(args['importe'] * 100)}", "estado": "ordenado"}
