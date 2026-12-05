# Sistema Distribuido de Estacionamiento y Pagos con LogzAI

Aplicación distribuida compuesta por dos microservicios en **FastAPI** (`estacionamiento-service` y `pagos-service`) instrumentados con **LogzAI** (`logzai-otlp`) sobre **OpenTelemetry (OTLP/HTTP)** y orquestados con **Docker** y **Docker Compose**.

El sistema gestiona el ingreso y salida de vehículos en un parqueadero, calcula tarifas por zona y tipo de vehículo, procesa cobros de forma remota entre microservicios y propaga el contexto W3C Trace Context (`traceparent`) para correlacionar trazas y logs estructurados en una misma operación distribuida.

## Arquitectura del sistema

```text
Cliente / simulador
   │
   │  POST /vehiculos/entrada
   │  POST /vehiculos/salida
   ▼
┌───────────────────────────────┐      OTLP/HTTP (/logs, /traces)
│   estacionamiento-service     ├──────────────────────────────────┐
│         (puerto 8001)         │                                  │
└──────────────┬────────────────┘                                  ▼
               │  POST /pagos/procesar                     ┌───────────────┐
               │  (inyecta cabecera W3C traceparent)       │    LogzAI     │
               ▼                                           │ ingest.logzai │
┌───────────────────────────────┐      OTLP/HTTP           │     .com      │
│         pagos-service         ├─────────────────────────►└───────┬───────┘
│         (puerto 8002)         │                                  │
└───────────────────────────────┘                                  ▼
                                                         Panel Web LogzAI
                                                      (Logs, Trazas, SQL, IA)
```

### Servicios implementados

1. **`estacionamiento-service` (puerto `8001`):**
   - Administra plazas por zona (`A`, `B`, `VIP`), tarifas base por hora y tickets de estadía.
   - Expone `/health`, `/plazas`, `/tickets`, `/tickets/{ticket_id}`, `/vehiculos/entrada` y `/vehiculos/salida`.
   - Calcula el monto según duración y factor del vehículo (`motocicleta`, `automovil`, `camioneta`), inyecta la cabecera W3C `traceparent` mediante OpenTelemetry y llama por HTTP (`httpx`) a `pagos-service`.
   - Registra advertencias por capacidad baja o estancias prolongadas (`>= 300` min), respuestas lentas del servicio de pagos y errores por timeouts (`504`) o fallos de conexión (`503`).

2. **`pagos-service` (puerto `8002`):**
   - Extrae el `traceparent` entrante para continuar el mismo `trace_id` iniciado en `estacionamiento-service`.
   - Expone `/health`, `/pagos/procesar`, `/pagos` y `/pagos/{pago_id}`.
   - Simula operaciones exitosas (`tarjeta`, `efectivo`, `billetera_digital`), latencia elevada en pasarela (`WARNING`) y fallos controlados (`402` por fondos insuficientes y `500` con `logzai.exception` y *stack trace* completo).

3. **`simulador` (perfil opcional `sim` en Docker Compose):**
   - Ejecuta una batería reproducible de escenarios (`INFO`, `WARNING` y `ERROR`), imprime el `X-Trace-ID` de cada petición y deja las plazas liberadas al finalizar.

## Observabilidad implementada con LogzAI

- **Logs estructurados por severidad:**
  - `INFO`: consultas de plazas y tickets, entradas de vehículos, cálculo de tarifas, cobros aprobados y cierre exitoso de salidas.
  - `WARNING`: capacidad baja de plazas, estancias prolongadas, latencia HTTP superior a `SLOW_REQUEST_THRESHOLD_MS` (`800` ms por defecto), entradas duplicadas (`409`) y consultas a registros inexistentes (`404`).
  - `ERROR`: rechazos de pago (`402`), excepciones internas con traza completa (`exception.type`, `exception.message`, `exception.stacktrace`), errores de servidor (`500`) y timeouts entre servicios (`504`).
- **Trazabilidad distribuida:** cada petición HTTP abre un *span* en `shared/telemetry.py` junto con sub-spans de negocio (`asignar_plaza_estacionamiento`, `calcular_tarifa_estacionamiento`, `invocar_pagos_service`, `validar_reglas_pago`, `autorizar_pasarela_pago`) enlazados entre ambos contenedores mediante `traceparent`.

## Estructura del repositorio

```text
estacionamiento-logzai/
├── .dockerignore
├── .env.example
├── .gitignore
├── docker-compose.yml
├── README.md
├── docs/
│   └── screenshots/
├── shared/
│   ├── __init__.py
│   └── telemetry.py
├── estacionamiento-service/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── app/
│       ├── __init__.py
│       ├── main.py
│       ├── models.py
│       └── store.py
├── pagos-service/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── app/
│       ├── __init__.py
│       ├── main.py
│       ├── models.py
│       └── processor.py
└── simulador/
    ├── Dockerfile
    ├── requirements.txt
    └── simulate.py
```

## Requisitos previos

- **Docker** y **Docker Compose** (Docker Desktop activo en Windows/macOS o Docker Engine en Linux).
- Una cuenta y *ingest token* en el panel web de [LogzAI](https://logzai.com).

## Instalación y configuración

1. Clonar el repositorio y entrar al directorio del proyecto:

```bash
git clone <URL_DE_TU_REPOSITORIO>
cd estacionamiento-logzai
```

2. Crear el archivo `.env` a partir de la plantilla `.env.example`:

```bash
cp .env.example .env
```

En PowerShell:

```powershell
Copy-Item .env.example .env
```

3. Editar `.env` y colocar tu token de LogzAI:

```env
LOGZAI_INGEST_TOKEN=tu-ingest-token-real
LOGZAI_INGEST_ENDPOINT=https://ingest.logzai.com
LOGZAI_ENVIRONMENT=development
SLOW_REQUEST_THRESHOLD_MS=800
PAGOS_TIMEOUT_SECONDS=2.5
```

> **Nota sobre el endpoint de LogzAI:** algunos fragmentos iniciales del panel web muestran `http://localhost:10000` como dirección de ejemplo local. Si vas a visualizar la telemetría en el panel web alojado de LogzAI, debes usar `https://ingest.logzai.com`. Si ejecutas un servidor local propio de LogzAI en el puerto `10000` de tu equipo anfitrión, los contenedores Docker deben apuntar a `http://host.docker.internal:10000`.

## Ejecución con Docker Compose

### 1. Construir e iniciar los microservicios

```bash
docker compose up -d --build
```

Verificar que ambos contenedores pasen a estado `healthy`:

```bash
docker compose ps
```

Documentación interactiva Swagger disponible en:
- `estacionamiento-service`: [http://localhost:8001/docs](http://localhost:8001/docs)
- `pagos-service`: [http://localhost:8002/docs](http://localhost:8002/docs)

### 2. Ejecutar la simulación automática de escenarios

El contenedor `simulador` ejecuta en secuencia entradas exitosas, estancia prolongada con latencia alta (`WARNING`), rechazo de pago (`402`), excepción interna (`500`), *timeout* entre servicios (`504`), consulta `404` y reintento exitoso:

```bash
docker compose --profile sim run --rm simulador
```

Para revisar los logs locales en consola además del panel de LogzAI:

```bash
docker compose logs -f
```

### 3. Pruebas manuales rápidas con `curl`

Registrar entrada de un vehículo (genera `TKT-0001` si el servicio acaba de iniciar):

```bash
curl -X POST http://localhost:8001/vehiculos/entrada \
  -H "Content-Type: application/json" \
  -d '{"placa": "PBC-1020", "tipo_vehiculo": "automovil", "zona": "A"}'
```

Simular excepción interna en `pagos-service` (`ERROR` con *stack trace*, mantiene el ticket pendiente para reintentar):

```bash
curl -X POST http://localhost:8001/vehiculos/salida \
  -H "Content-Type: application/json" \
  -d '{"ticket_id": "TKT-0001", "metodo_pago": "tarjeta", "minutos_simulados": 60, "simular_error": "excepcion_interna"}'
```

Simular salida con latencia elevada (`WARNING` al superar `800` ms, liquidando el ticket):

```bash
curl -X POST http://localhost:8001/vehiculos/salida \
  -H "Content-Type: application/json" \
  -d '{"ticket_id": "TKT-0001", "metodo_pago": "tarjeta", "minutos_simulados": 120, "simular_latencia_ms": 1350}'
```

Registrar otro vehículo y simular salida normal exitosa (`INFO`):

```bash
curl -X POST http://localhost:8001/vehiculos/entrada \
  -H "Content-Type: application/json" \
  -d '{"placa": "GBA-2045", "tipo_vehiculo": "camioneta", "zona": "B"}'

curl -X POST http://localhost:8001/vehiculos/salida \
  -H "Content-Type: application/json" \
  -d '{"ticket_id": "TKT-0002", "metodo_pago": "billetera_digital", "minutos_simulados": 90}'
```

### 4. Detener los servicios

```bash
docker compose down
```

## Análisis de resultados en LogzAI

Una vez ejecutado el simulador, espera unos segundos para que el procesador por lotes OTLP envíe los eventos y abre tu panel de LogzAI (`https://logzai.com`):

1. **Filtro por servicio y severidad:** filtra los registros de `estacionamiento-service` y `pagos-service` por los niveles `INFO`, `WARNING` y `ERROR`.
2. **Atributos estructurados y trazabilidad:**
   - Busca por `evento` (`vehiculo.entrada`, `salida.pagos_latencia_alta`, `pago.rechazado`, `pago.excepcion_interna`, `salida.pagos_timeout`), `ticket_id`, `placa` o `latencia_ms`.
   - Toma el `X-Trace-ID` que imprime el simulador en consola y úsalo en el filtro o en el constructor SQL (DuckDB) del panel para ver los eventos correlacionados de ambos microservicios bajo la misma operación distribuida.
3. **Consultas en lenguaje natural con el agente IA:** prueba preguntas sobre los incidentes generados, por ejemplo acerca de las causas de los errores en `pagos-service` o las peticiones que superaron los `800 ms` en `estacionamiento-service`.

## Capturas de pantalla

Guarda las capturas tomadas desde tu panel web de LogzAI dentro de `docs/screenshots/` con los siguientes nombres para que se muestren automáticamente aquí:

### 1. Contenedores en ejecución (`docker compose ps` y salida del simulador)
<img width="1917" height="1017" alt="Captura de pantalla 2026-12-04 222244" src="https://github.com/user-attachments/assets/2fe55ee1-7901-4ec6-82d1-639740172360" />
<img width="1917" height="1002" alt="Captura de pantalla 2026-12-04 222257" src="https://github.com/user-attachments/assets/efc73dfc-93d5-4958-9ae2-69874aa5c8db" />


### 2. Vista general de logs estructurados en LogzAI (`INFO`, `WARNING`, `ERROR`)
<img width="1852" height="962" alt="Captura de pantalla 2026-12-04 222421" src="https://github.com/user-attachments/assets/2f24461f-5c86-4b8c-a1d0-0a39f43b23ff" />



### 3. Detalle de advertencias por latencia y errores con *stack trace*
<img width="1861" height="957" alt="Captura de pantalla 2026-12-04 222632" src="https://github.com/user-attachments/assets/90bcb1c4-e80b-401f-bf6a-59b879fd39cc" />

