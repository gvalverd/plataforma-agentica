"""Sistema de eventos: modelo, buses intercambiables y disparador por suscripciones."""
from .bus import Bus, BusMemoria, BusSondeo, BusSQLite, crear_bus
from .disparador import Disparador, renderizar
from .modelo import Evento

__all__ = ["Bus", "BusMemoria", "BusSQLite", "BusSondeo", "Disparador", "Evento", "crear_bus", "renderizar"]
