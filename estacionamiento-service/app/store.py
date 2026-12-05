"""Almacen en memoria para plazas y tickets de estacionamiento."""

import math
from datetime import datetime, timezone
from typing import Dict, List, Optional

from .models import (
    EstadoTicket,
    Plaza,
    TipoVehiculo,
    TicketEstacionamiento,
    ZonaParqueo,
)


class PlazasAgotadasError(Exception):
    """Se lanza cuando no existen plazas libres en la zona solicitada."""


class VehiculoYaIngresadoError(Exception):
    """Se lanza cuando una placa ya cuenta con un ticket activo."""


class TicketNoEncontradoError(Exception):
    """Se lanza cuando no existe el identificador de ticket consultado."""


class TicketYaPagadoError(Exception):
    """Se lanza cuando se intenta cobrar un ticket ya liquidado."""


TARIFA_FACTOR_VEHICULO = {
    TipoVehiculo.MOTOCICLETA: 0.6,
    TipoVehiculo.AUTOMOVIL: 1.0,
    TipoVehiculo.CAMIONETA: 1.25,
}


class ParqueaderoStore:
    """Gestiona la ocupacion de plazas y el ciclo de vida de tickets."""

    def __init__(self) -> None:
        self.plazas: Dict[str, Plaza] = {
            "A-01": Plaza(codigo="A-01", zona=ZonaParqueo.A, tarifa_hora=2.0),
            "A-02": Plaza(codigo="A-02", zona=ZonaParqueo.A, tarifa_hora=2.0),
            "A-03": Plaza(codigo="A-03", zona=ZonaParqueo.A, tarifa_hora=2.0),
            "B-01": Plaza(codigo="B-01", zona=ZonaParqueo.B, tarifa_hora=2.5),
            "B-02": Plaza(codigo="B-02", zona=ZonaParqueo.B, tarifa_hora=2.5),
            "VIP-01": Plaza(codigo="VIP-01", zona=ZonaParqueo.VIP, tarifa_hora=4.0),
            "VIP-02": Plaza(codigo="VIP-02", zona=ZonaParqueo.VIP, tarifa_hora=4.0),
        }
        self.tickets: Dict[str, TicketEstacionamiento] = {}
        self._secuencia_ticket = 1

    def listar_plazas(self) -> List[Plaza]:
        return list(self.plazas.values())

    def resumen_ocupacion(self) -> Dict[str, int]:
        total = len(self.plazas)
        ocupadas = sum(1 for p in self.plazas.values() if p.ocupada)
        return {"total": total, "ocupadas": ocupadas, "disponibles": total - ocupadas}

    def registrar_entrada(
        self,
        placa: str,
        tipo_vehiculo: TipoVehiculo,
        zona_preferida: Optional[ZonaParqueo] = None,
    ) -> TicketEstacionamiento:
        placa_norm = placa.strip().upper()
        for t in self.tickets.values():
            if t.placa == placa_norm and t.estado != EstadoTicket.PAGADO:
                raise VehiculoYaIngresadoError(
                    f"El vehiculo {placa_norm} ya tiene el ticket activo {t.ticket_id}"
                )

        candidatas = [
            p
            for p in self.plazas.values()
            if not p.ocupada and (zona_preferida is None or p.zona == zona_preferida)
        ]
        if not candidatas:
            zona_msg = zona_preferida.value if zona_preferida else "todas las zonas"
            raise PlazasAgotadasError(f"No hay plazas disponibles en {zona_msg}")

        plaza = candidatas[0]
        plaza.ocupada = True
        plaza.placa_actual = placa_norm

        ticket_id = f"TKT-{self._secuencia_ticket:04d}"
        self._secuencia_ticket += 1

        ticket = TicketEstacionamiento(
            ticket_id=ticket_id,
            placa=placa_norm,
            tipo_vehiculo=tipo_vehiculo,
            plaza_codigo=plaza.codigo,
            zona=plaza.zona,
            tarifa_hora=plaza.tarifa_hora,
            hora_entrada=datetime.now(timezone.utc),
        )
        self.tickets[ticket_id] = ticket
        return ticket

    def obtener_ticket(self, ticket_id: str) -> TicketEstacionamiento:
        ticket = self.tickets.get(ticket_id)
        if not ticket:
            raise TicketNoEncontradoError(f"Ticket {ticket_id} no encontrado")
        return ticket

    def listar_tickets(self) -> List[TicketEstacionamiento]:
        return list(self.tickets.values())

    def calcular_monto(
        self, ticket_id: str, minutos_simulados: Optional[int] = None
    ) -> tuple[TicketEstacionamiento, int, float]:
        ticket = self.obtener_ticket(ticket_id)
        if ticket.estado == EstadoTicket.PAGADO:
            raise TicketYaPagadoError(f"El ticket {ticket_id} ya fue pagado")

        if minutos_simulados is not None:
            duracion_min = minutos_simulados
        else:
            delta = datetime.now(timezone.utc) - ticket.hora_entrada
            duracion_min = max(1, math.ceil(delta.total_seconds() / 60))

        horas_facturables = max(1, math.ceil(duracion_min / 60))
        factor = TARIFA_FACTOR_VEHICULO[ticket.tipo_vehiculo]
        monto_usd = round(horas_facturables * ticket.tarifa_hora * factor, 2)

        ticket.duracion_minutos = duracion_min
        ticket.monto_usd = monto_usd
        ticket.estado = EstadoTicket.PENDIENTE_PAGO
        return ticket, duracion_min, monto_usd

    def confirmar_salida(self, ticket_id: str, pago_id: str) -> TicketEstacionamiento:
        ticket = self.obtener_ticket(ticket_id)
        ticket.estado = EstadoTicket.PAGADO
        ticket.pago_id = pago_id
        ticket.hora_salida = datetime.now(timezone.utc)

        plaza = self.plazas.get(ticket.plaza_codigo)
        if plaza:
            plaza.ocupada = False
            plaza.placa_actual = None

        return ticket
