"""Modelos Pydantic para plazas, tickets y operaciones de estacionamiento."""

from datetime import datetime
from enum import Enum
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


class ZonaParqueo(str, Enum):
    A = "A"
    B = "B"
    VIP = "VIP"


class TipoVehiculo(str, Enum):
    AUTOMOVIL = "automovil"
    MOTOCICLETA = "motocicleta"
    CAMIONETA = "camioneta"


class MetodoPago(str, Enum):
    TARJETA = "tarjeta"
    EFECTIVO = "efectivo"
    BILLETERA_DIGITAL = "billetera_digital"


class EstadoTicket(str, Enum):
    ACTIVO = "activo"
    PENDIENTE_PAGO = "pendiente_pago"
    PAGADO = "pagado"


class Plaza(BaseModel):
    codigo: str
    zona: ZonaParqueo
    tarifa_hora: float
    ocupada: bool = False
    placa_actual: Optional[str] = None


class EntradaVehiculoRequest(BaseModel):
    placa: str = Field(..., min_length=5, max_length=12, examples=["PBC-4821"])
    tipo_vehiculo: TipoVehiculo = Field(default=TipoVehiculo.AUTOMOVIL)
    zona: Optional[ZonaParqueo] = Field(default=None)


class TicketEstacionamiento(BaseModel):
    ticket_id: str
    placa: str
    tipo_vehiculo: TipoVehiculo
    plaza_codigo: str
    zona: ZonaParqueo
    tarifa_hora: float
    hora_entrada: datetime
    hora_salida: Optional[datetime] = None
    duracion_minutos: Optional[int] = None
    estado: EstadoTicket = EstadoTicket.ACTIVO
    monto_usd: Optional[float] = None
    pago_id: Optional[str] = None


class SalidaVehiculoRequest(BaseModel):
    ticket_id: str = Field(..., min_length=4, examples=["TKT-0001"])
    metodo_pago: MetodoPago = Field(default=MetodoPago.TARJETA)
    minutos_simulados: Optional[int] = Field(
        default=None,
        ge=1,
        le=10080,
        description="Permite simular la duracion de estadia en minutos para pruebas.",
    )
    simular_latencia_ms: int = Field(
        default=0,
        ge=0,
        le=15000,
        description="Retardo artificial (ms) enviado al servicio de pagos.",
    )
    simular_error: Optional[str] = Field(
        default=None,
        description="Fallo controlado en pagos-service: tarjeta_rechazada o excepcion_interna.",
    )


class SalidaVehiculoResponse(BaseModel):
    mensaje: str
    ticket: TicketEstacionamiento
    pago: Dict[str, Any]
    trace_id: str
