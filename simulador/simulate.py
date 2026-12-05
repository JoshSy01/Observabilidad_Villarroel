"""Simulador reproducible de trafico distribuido: exitos, latencia y excepciones."""

import os
import sys
import time
import uuid

import httpx

ESTACIONAMIENTO_URL = os.getenv("ESTACIONAMIENTO_URL", "http://localhost:8001").rstrip("/")
PAGOS_URL = os.getenv("PAGOS_URL", "http://localhost:8002").rstrip("/")


def esperar_servicios(client: httpx.Client) -> None:
    """Espera a que ambos microservicios respondan /health antes de simular."""
    for nombre, url in [("pagos-service", PAGOS_URL), ("estacionamiento-service", ESTACIONAMIENTO_URL)]:
        for intento in range(1, 21):
            try:
                r = client.get(f"{url}/health", timeout=2.0)
                if r.status_code == 200:
                    print(f"[OK] {nombre} disponible en {url}")
                    break
            except httpx.RequestError:
                pass
            if intento == 20:
                raise RuntimeError(f"No fue posible conectar con {nombre} en {url}")
            time.sleep(1.0)


def imprimir_resultado(escenario: str, response: httpx.Response) -> None:
    trace_id = response.headers.get("X-Trace-ID", "N/A")
    print(f"\n--- {escenario} ---")
    print(f"Status HTTP: {response.status_code} | X-Trace-ID: {trace_id}")
    try:
        print(f"Respuesta:   {response.json()}")
    except Exception:
        print(f"Respuesta:   {response.text}")


def ejecutar_simulacion() -> None:
    run_id = uuid.uuid4().hex[:4].upper()
    with httpx.Client(timeout=10.0) as client:
        esperar_servicios(client)

        # 1. Consulta inicial de plazas (INFO)
        r_plazas = client.get(f"{ESTACIONAMIENTO_URL}/plazas")
        imprimir_resultado("1. Consulta de plazas disponibles (INFO)", r_plazas)

        # 2. Ingreso y salida exitosa - Automovil con tarjeta (INFO)
        placa_1 = f"PBC-{run_id}"
        r_in1 = client.post(
            f"{ESTACIONAMIENTO_URL}/vehiculos/entrada",
            json={"placa": placa_1, "tipo_vehiculo": "automovil", "zona": "A"},
        )
        imprimir_resultado("2a. Entrada exitosa automovil zona A (INFO)", r_in1)
        ticket_1 = r_in1.json()["ticket_id"]

        r_out1 = client.post(
            f"{ESTACIONAMIENTO_URL}/vehiculos/salida",
            json={"ticket_id": ticket_1, "metodo_pago": "tarjeta", "minutos_simulados": 95},
        )
        imprimir_resultado("2b. Salida y pago exitoso con tarjeta (INFO)", r_out1)

        # 3. Ingreso y salida exitosa con latencia alta simulada (WARNING)
        placa_2 = f"GBA-{run_id}"
        r_in2 = client.post(
            f"{ESTACIONAMIENTO_URL}/vehiculos/entrada",
            json={"placa": placa_2, "tipo_vehiculo": "camioneta", "zona": "VIP"},
        )
        imprimir_resultado("3a. Entrada exitosa camioneta zona VIP (INFO)", r_in2)
        ticket_2 = r_in2.json()["ticket_id"]

        r_out2 = client.post(
            f"{ESTACIONAMIENTO_URL}/vehiculos/salida",
            json={
                "ticket_id": ticket_2,
                "metodo_pago": "billetera_digital",
                "minutos_simulados": 360,
                "simular_latencia_ms": 1350,
            },
        )
        imprimir_resultado(
            "3b. Estancia prolongada + latencia alta en pagos-service (WARNING)", r_out2
        )

        # 4. Ingreso de motocicleta para probar fallos controlados (ERROR) y luego reintento exitoso
        placa_3 = f"MOT-{run_id}"
        r_in3 = client.post(
            f"{ESTACIONAMIENTO_URL}/vehiculos/entrada",
            json={"placa": placa_3, "tipo_vehiculo": "motocicleta", "zona": "B"},
        )
        imprimir_resultado("4a. Entrada exitosa motocicleta zona B (INFO)", r_in3)
        ticket_3 = r_in3.json()["ticket_id"]

        # 4b. Intento duplicado de la misma placa (WARNING 409)
        r_dup = client.post(
            f"{ESTACIONAMIENTO_URL}/vehiculos/entrada",
            json={"placa": placa_3, "tipo_vehiculo": "motocicleta", "zona": "B"},
        )
        imprimir_resultado("4b. Intento de entrada duplicada (WARNING 409)", r_dup)

        # 4c. Tarjeta rechazada en pagos-service (ERROR 402)
        r_rej = client.post(
            f"{ESTACIONAMIENTO_URL}/vehiculos/salida",
            json={
                "ticket_id": ticket_3,
                "metodo_pago": "tarjeta",
                "minutos_simulados": 60,
                "simular_error": "tarjeta_rechazada",
            },
        )
        imprimir_resultado("4c. Pago rechazado por fondos insuficientes (ERROR 402)", r_rej)

        # 4d. Excepcion interna simulada en pagos-service (ERROR 500 + stacktrace)
        r_exc = client.post(
            f"{ESTACIONAMIENTO_URL}/vehiculos/salida",
            json={
                "ticket_id": ticket_3,
                "metodo_pago": "tarjeta",
                "minutos_simulados": 60,
                "simular_error": "excepcion_interna",
            },
        )
        imprimir_resultado("4d. Excepcion interna en pasarela de pagos (ERROR 500)", r_exc)

        # 4e. Timeout de comunicacion entre servicios (ERROR 504)
        r_to = client.post(
            f"{ESTACIONAMIENTO_URL}/vehiculos/salida",
            json={
                "ticket_id": ticket_3,
                "metodo_pago": "tarjeta",
                "minutos_simulados": 60,
                "simular_latencia_ms": 3800,
            },
        )
        imprimir_resultado("4e. Timeout esperando respuesta de pagos-service (ERROR 504)", r_to)

        # 4f. Reintento exitoso en efectivo para liberar la plaza (INFO)
        r_ok3 = client.post(
            f"{ESTACIONAMIENTO_URL}/vehiculos/salida",
            json={"ticket_id": ticket_3, "metodo_pago": "efectivo", "minutos_simulados": 60},
        )
        imprimir_resultado("4f. Reintento exitoso en efectivo liberando plaza (INFO)", r_ok3)

        # 5. Consulta de ticket inexistente (WARNING 404)
        r_404 = client.get(f"{ESTACIONAMIENTO_URL}/tickets/TKT-9999")
        imprimir_resultado("5. Consulta de ticket inexistente (WARNING 404)", r_404)

        # 6. Listado final de pagos registrados en pagos-service
        r_pagos = client.get(f"{PAGOS_URL}/pagos")
        imprimir_resultado("6. Historial final de pagos aprobados (INFO)", r_pagos)

    print("\nSimulacion completada. Revisa los logs y trazas en el panel de LogzAI.")


if __name__ == "__main__":
    try:
        ejecutar_simulacion()
    except Exception as error:
        print(f"[ERROR] {error}", file=sys.stderr)
        sys.exit(1)
