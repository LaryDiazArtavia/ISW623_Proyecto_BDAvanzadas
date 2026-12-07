"""Modelo de negocio sintético de la Aerolínea Regional (Grupo 5).

Este módulo concentra las reglas con las que se simulan las operaciones:
catálogo de aeropuertos, rutas, flota, tripulación, programación de vuelos,
clima, demanda, retrasos y reservas. Lo usan:

* ``generar_datos.py``: genera el histórico (enero-abril 2026) de las cuatro fuentes.
* ``streaming/productor.py``: continúa la operación en vivo (mayo 2026 en adelante,
  en tiempo acelerado) insertando vuelos en PostgreSQL, reservas en MongoDB y
  eventos en Kafka.

Todo es determinista a partir de la semilla del grupo (ver ``semilla_grupo``).
Los nombres y pasaportes son ficticios: el proyecto no usa datos personales reales.
"""

from __future__ import annotations

import hashlib
import math
import os
import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

# ---------------------------------------------------------------------------
# Semilla del grupo
# ---------------------------------------------------------------------------

# Semilla acordada por el grupo a partir de los carnés de sus integrantes.
# Si se define la variable de entorno CARNES_GRUPO (carnés separados por comas),
# la semilla se recalcula con la fórmula documentada en el README:
#     semilla = suma de los carnés (como enteros) módulo 10 000
SEMILLA_BASE = 3205


def semilla_grupo() -> int:
    carnes = os.environ.get("CARNES_GRUPO", "").strip()
    if not carnes:
        return SEMILLA_BASE
    numeros = [int("".join(c for c in x if c.isdigit())) for x in carnes.split(",") if x.strip()]
    return sum(numeros) % 10_000


# ---------------------------------------------------------------------------
# Catálogos
# ---------------------------------------------------------------------------

# codigo_iata, nombre, ciudad, provincia, region
AEROPUERTOS = [
    ("SJO", "Aeropuerto Internacional Juan Santamaría", "Alajuela", "Alajuela", "Valle Central"),
    ("LIR", "Aeropuerto Internacional Daniel Oduber", "Liberia", "Guanacaste", "Pacífico Norte"),
    ("LIO", "Aeropuerto Internacional de Limón", "Limón", "Limón", "Caribe"),
    ("XQP", "Aeródromo de Quepos La Managua", "Quepos", "Puntarenas", "Pacífico Central"),
    ("PJM", "Aeródromo de Puerto Jiménez", "Puerto Jiménez", "Puntarenas", "Pacífico Sur"),
    ("TMU", "Aeródromo de Tambor", "Tambor", "Puntarenas", "Pacífico Norte"),
]

# Probabilidad diaria base de cada condición por región en la época seca
# (enero-abril). El Caribe llueve todo el año; el Pacífico Norte casi nunca.
CLIMA_REGION = {
    "Valle Central": {"Soleado": 0.55, "Nublado": 0.30, "Lluvia": 0.12, "Tormenta": 0.03},
    "Pacífico Norte": {"Soleado": 0.72, "Nublado": 0.20, "Lluvia": 0.06, "Tormenta": 0.02},
    "Caribe": {"Soleado": 0.22, "Nublado": 0.30, "Lluvia": 0.33, "Tormenta": 0.15},
    "Pacífico Central": {"Soleado": 0.50, "Nublado": 0.28, "Lluvia": 0.17, "Tormenta": 0.05},
    "Pacífico Sur": {"Soleado": 0.38, "Nublado": 0.27, "Lluvia": 0.25, "Tormenta": 0.10},
}
# En la época lluviosa (mayo en adelante) aumenta la lluvia en el Pacífico.
CLIMA_REGION_LLUVIOSA = {
    "Valle Central": {"Soleado": 0.30, "Nublado": 0.30, "Lluvia": 0.30, "Tormenta": 0.10},
    "Pacífico Norte": {"Soleado": 0.40, "Nublado": 0.27, "Lluvia": 0.25, "Tormenta": 0.08},
    "Caribe": {"Soleado": 0.30, "Nublado": 0.30, "Lluvia": 0.28, "Tormenta": 0.12},
    "Pacífico Central": {"Soleado": 0.28, "Nublado": 0.27, "Lluvia": 0.33, "Tormenta": 0.12},
    "Pacífico Sur": {"Soleado": 0.22, "Nublado": 0.25, "Lluvia": 0.38, "Tormenta": 0.15},
}

# codigo_ruta, origen, destino, distancia_km, tarifa_base_usd, demanda_base (0-1)
RUTAS = [
    ("R01", "SJO", "LIR", 217, 95, 0.78),
    ("R02", "LIR", "SJO", 217, 95, 0.74),
    ("R03", "SJO", "LIO", 140, 85, 0.58),
    ("R04", "LIO", "SJO", 140, 85, 0.55),
    ("R05", "SJO", "XQP", 128, 80, 0.70),
    ("R06", "XQP", "SJO", 128, 80, 0.68),
    ("R07", "SJO", "PJM", 252, 115, 0.62),
    ("R08", "PJM", "SJO", 252, 115, 0.60),
    ("R09", "SJO", "TMU", 135, 90, 0.52),
    ("R10", "TMU", "SJO", 135, 90, 0.50),
]

# Programación semanal: (codigo_ruta, numero_vuelo, hora_salida, dias_semana ISO)
TODOS = (1, 2, 3, 4, 5, 6, 7)
PROGRAMACION = [
    ("R01", 101, time(6, 0), TODOS),
    ("R01", 103, time(14, 30), TODOS),
    ("R02", 102, time(8, 15), TODOS),
    ("R02", 104, time(17, 0), TODOS),
    ("R03", 201, time(6, 45), TODOS),
    ("R03", 203, time(15, 45), (1, 3, 5, 7)),
    ("R04", 202, time(8, 30), TODOS),
    ("R04", 204, time(17, 30), (1, 3, 5, 7)),
    ("R05", 301, time(7, 30), TODOS),
    ("R05", 303, time(16, 15), (4, 5, 6, 7)),
    ("R06", 302, time(9, 0), TODOS),
    ("R06", 304, time(18, 0), (4, 5, 6, 7)),
    ("R07", 401, time(10, 30), TODOS),
    ("R08", 402, time(12, 45), TODOS),
    ("R09", 501, time(11, 0), (1, 3, 5, 6, 7)),
    ("R10", 502, time(13, 15), (1, 3, 5, 6, 7)),
]

# matricula, modelo, capacidad, anio_fabricacion, factor_confiabilidad (>1 = más retrasos)
AERONAVES = [
    ("TI-ARA", "ATR 72-600", 70, 2016, 1.00),
    ("TI-ARB", "ATR 72-600", 70, 2018, 0.95),
    ("TI-ARC", "ATR 42-600", 48, 2014, 1.05),
    ("TI-ARD", "Dash 8-Q400", 78, 2012, 1.15),
    ("TI-ARE", "DHC-6 Twin Otter", 19, 2009, 1.45),
    ("TI-ARF", "Cessna 208B Grand Caravan", 12, 2015, 1.20),
]
# Asignación típica de flota por ruta (rutas de pista corta usan aviones pequeños)
FLOTA_POR_RUTA = {
    "R01": ["TI-ARA", "TI-ARB", "TI-ARD"],
    "R02": ["TI-ARA", "TI-ARB", "TI-ARD"],
    "R03": ["TI-ARC", "TI-ARD"],
    "R04": ["TI-ARC", "TI-ARD"],
    "R05": ["TI-ARE", "TI-ARF"],
    "R06": ["TI-ARE", "TI-ARF"],
    "R07": ["TI-ARE", "TI-ARF"],
    "R08": ["TI-ARE", "TI-ARF"],
    "R09": ["TI-ARF", "TI-ARE"],
    "R10": ["TI-ARF", "TI-ARE"],
}

NOMBRES = [
    "Ana", "Luis", "María", "José", "Sofía", "Carlos", "Valeria", "Diego", "Camila", "Andrés",
    "Daniela", "Javier", "Gabriela", "Fernando", "Lucía", "Mateo", "Isabel", "Ricardo", "Paula",
    "Esteban", "Natalia", "Pablo", "Mariana", "Sebastián", "Laura", "Emma", "Liam", "Olivia",
    "Noah", "Mia", "Lukas", "Hannah", "Pierre", "Chloé", "Marco", "Giulia",
]
APELLIDOS = [
    "Rojas", "Vargas", "Jiménez", "Mora", "Solano", "Araya", "Quesada", "Castro", "Chaves",
    "Alfaro", "Brenes", "Calderón", "Herrera", "Salas", "Ramírez", "Segura", "Smith", "Johnson",
    "Müller", "Schmidt", "Dubois", "Rossi", "García", "López", "Martínez", "Hernández",
]
NACIONALIDADES = [("CR", 0.46), ("US", 0.24), ("CA", 0.07), ("DE", 0.06), ("ES", 0.05),
                  ("FR", 0.04), ("IT", 0.03), ("MX", 0.03)]
CANALES = [("web", 0.48), ("app", 0.26), ("agencia", 0.16), ("call_center", 0.10)]
FACTOR_TARIFA_CANAL = {"web": 1.00, "app": 0.95, "agencia": 1.12, "call_center": 1.05}

CARGOS = ["Piloto"] * 12 + ["Copiloto"] * 12
TRIPULANTES = []


def _crear_tripulantes(rnd: random.Random):
    salida = []
    for i, cargo in enumerate(CARGOS, start=1):
        salida.append((
            f"T{i:03d}",
            rnd.choice(NOMBRES[:26]),
            f"{rnd.choice(APELLIDOS[:16])} {rnd.choice(APELLIDOS[:16])}",
            cargo,
            f"LIC-CR-{rnd.randint(10000, 99999)}",
        ))
    return salida


# Semana Santa 2026 (domingo de Ramos a domingo de Resurrección) y feriados de CR
SEMANA_SANTA_2026 = (date(2026, 3, 29), date(2026, 4, 5))
FERIADOS_CR = {
    date(2026, 1, 1): "Año Nuevo",
    date(2026, 4, 2): "Jueves Santo",
    date(2026, 4, 3): "Viernes Santo",
    date(2026, 4, 11): "Día de Juan Santamaría",
    date(2026, 5, 1): "Día del Trabajador",
    date(2026, 7, 25): "Anexión del Partido de Nicoya",
    date(2026, 8, 2): "Día de la Virgen de los Ángeles",
    date(2026, 8, 15): "Día de la Madre",
    date(2026, 8, 31): "Día de la Persona Negra y la Cultura Afrocostarricense",
    date(2026, 9, 15): "Día de la Independencia",
    date(2026, 12, 1): "Día de la Abolición del Ejército",
    date(2026, 12, 25): "Navidad",
}

RUTA = {r[0]: r for r in RUTAS}
AEROPUERTO = {a[0]: a for a in AEROPUERTOS}
AERONAVE = {a[0]: a for a in AERONAVES}


# ---------------------------------------------------------------------------
# Utilidades deterministas
# ---------------------------------------------------------------------------

def rnd_para(*partes) -> random.Random:
    """Generador aleatorio determinista para una combinación de claves.

    Permite que el histórico y la simulación en vivo produzcan siempre los mismos
    valores para el mismo vuelo, sin importar el orden en que se generen.
    """
    texto = "|".join(str(p) for p in (semilla_grupo(), *partes))
    return random.Random(int(hashlib.sha256(texto.encode()).hexdigest()[:16], 16))


def elegir_ponderado(rnd: random.Random, opciones):
    return rnd.choices([o[0] for o in opciones], weights=[o[1] for o in opciones])[0]


def es_epoca_lluviosa(dia: date) -> bool:
    return 5 <= dia.month <= 11


def clima_del_dia(codigo_iata: str, dia: date) -> dict:
    """Condición meteorológica diaria de un aeropuerto."""
    region = AEROPUERTO[codigo_iata][4]
    tabla = CLIMA_REGION_LLUVIOSA if es_epoca_lluviosa(dia) else CLIMA_REGION
    rnd = rnd_para("clima", codigo_iata, dia.isoformat())
    condicion = elegir_ponderado(rnd, list(tabla[region].items()))
    precipitacion = {
        "Soleado": 0.0,
        "Nublado": round(rnd.uniform(0, 2), 1),
        "Lluvia": round(rnd.uniform(5, 30), 1),
        "Tormenta": round(rnd.uniform(30, 90), 1),
    }[condicion]
    viento = round({
        "Soleado": rnd.uniform(5, 20),
        "Nublado": rnd.uniform(8, 25),
        "Lluvia": rnd.uniform(12, 35),
        "Tormenta": rnd.uniform(30, 70),
    }[condicion] + (10 if region == "Pacífico Norte" and dia.month <= 3 else 0), 1)
    visibilidad = round({"Soleado": 10, "Nublado": 8, "Lluvia": 4, "Tormenta": 1.5}[condicion]
                        * rnd.uniform(0.8, 1.0), 1)
    return {
        "condicion": condicion,
        "precipitacion_mm": precipitacion,
        "viento_kmh": viento,
        "visibilidad_km": visibilidad,
    }


@dataclass
class Vuelo:
    id_operacion: str
    codigo_vuelo: str
    fecha: date
    hora_salida: time
    codigo_ruta: str
    matricula: str
    id_piloto: str
    id_copiloto: str
    capacidad: int
    pasajeros: int
    cancelado: bool
    retraso_minutos: int  # retraso real de despegue (puede ser negativo si sale antes)
    clima_origen: str


def programacion_del_dia(dia: date):
    return [p for p in PROGRAMACION if dia.isoweekday() in p[3]]


def factor_demanda(codigo_ruta: str, dia: date) -> float:
    """Demanda esperada (0-1+) según ruta, día de la semana y temporada."""
    _, origen, destino, _, _, base = RUTA[codigo_ruta]
    playa = {"XQP", "PJM", "TMU", "LIR"}
    factor = base
    dow = dia.isoweekday()
    if dow in (5, 7):  # viernes y domingo: viajes de fin de semana
        factor += 0.10
    if dow == 2 or dow == 3:
        factor -= 0.07
    if (destino in playa and dow in (4, 5)) or (origen in playa and dow == 7):
        factor += 0.08
    if SEMANA_SANTA_2026[0] <= dia <= SEMANA_SANTA_2026[1]:
        factor += 0.20
    if dia.month in (1, 2, 3):  # temporada alta turística (época seca)
        factor += 0.05
    if es_epoca_lluviosa(dia):
        factor -= 0.10
    return max(0.15, min(1.15, factor))


def construir_vuelo(dia: date, prog) -> Vuelo:
    codigo_ruta, numero, hora, _ = prog
    rnd = rnd_para("vuelo", dia.isoformat(), numero)
    id_operacion = f"OP-{dia.strftime('%Y%m%d')}-{numero}"
    matricula = rnd.choice(FLOTA_POR_RUTA[codigo_ruta])
    capacidad = AERONAVE[matricula][2]
    pilotos = [t for t in TRIPULANTES if t[3] == "Piloto"]
    copilotos = [t for t in TRIPULANTES if t[3] == "Copiloto"]
    piloto = rnd.choice(pilotos)[0]
    copiloto = rnd.choice(copilotos)[0]

    origen = RUTA[codigo_ruta][1]
    clima = clima_del_dia(origen, dia)["condicion"]
    clima_destino = clima_del_dia(RUTA[codigo_ruta][2], dia)["condicion"]

    demanda = factor_demanda(codigo_ruta, dia)
    ocupacion = max(0.05, min(1.0, rnd.gauss(demanda, 0.12)))
    pasajeros = min(capacidad, max(1, round(capacidad * ocupacion)))

    prob_cancelacion = {"Soleado": 0.004, "Nublado": 0.008, "Lluvia": 0.025, "Tormenta": 0.10}[clima]
    if clima_destino == "Tormenta":
        prob_cancelacion += 0.04
    cancelado = rnd.random() < prob_cancelacion

    # Retraso: base por clima (origen y destino), congestión de la tarde,
    # confiabilidad de la aeronave y efecto en cascada de rotaciones tardías.
    media, desv = {"Soleado": (4, 6), "Nublado": (8, 8), "Lluvia": (24, 14), "Tormenta": (48, 22)}[clima]
    if clima_destino in ("Lluvia", "Tormenta"):
        media += 6
    if hora.hour >= 14:
        media += 9 + (hora.hour - 14) * 1.5  # acumulación de rotaciones
    media *= AERONAVE[matricula][4]
    retraso = round(rnd.gauss(media, desv))
    if rnd.random() < 0.015:  # incidentes técnicos aislados
        retraso += rnd.randint(90, 240)
    retraso = max(-8, retraso)

    return Vuelo(
        id_operacion=id_operacion,
        codigo_vuelo=f"RA{numero}",
        fecha=dia,
        hora_salida=hora,
        codigo_ruta=codigo_ruta,
        matricula=matricula,
        id_piloto=piloto,
        id_copiloto=copiloto,
        capacidad=capacidad,
        pasajeros=0 if cancelado else pasajeros,
        cancelado=cancelado,
        retraso_minutos=retraso,
        clima_origen=clima,
    )


def vuelos_del_dia(dia: date):
    return [construir_vuelo(dia, p) for p in programacion_del_dia(dia)]


def _pasaporte(rnd: random.Random, nacionalidad: str) -> str:
    if nacionalidad == "CR":
        return f"{rnd.randint(1, 7)}{rnd.randint(1000, 9999):04d}{rnd.randint(1000, 9999):04d}"
    letras = "ABCDEFGHJKLMNPRSTUVWXYZ"
    return f"{nacionalidad}{rnd.choice(letras)}{rnd.randint(1000000, 9999999)}"


def reservas_del_vuelo(v: Vuelo, base_pasajeros: int | None = None):
    """Reservas (documentos MongoDB) que suman los pasajeros embarcados del vuelo.

    Además de las confirmadas se generan reservas canceladas y de no presentación
    (no_show), que no ocupan asiento pero sí generan ingreso parcial o total.
    """
    rnd = rnd_para("reservas", v.id_operacion)
    tarifa = RUTA[v.codigo_ruta][4]
    pendientes = v.pasajeros if base_pasajeros is None else base_pasajeros
    salida = []
    secuencia = 0

    def nueva(estado: str, cantidad: int):
        nonlocal secuencia
        secuencia += 1
        canal = elegir_ponderado(rnd, CANALES)
        anticipacion = max(0, int(rnd.expovariate(1 / 21)))
        if canal == "agencia":
            anticipacion += 10
        fecha_reserva = datetime.combine(v.fecha, v.hora_salida) - timedelta(
            days=anticipacion, hours=rnd.randint(1, 20), minutes=rnd.randint(0, 59))
        # Tarifa dinámica: más cara cerca de la fecha de salida
        factor_anticipacion = 1.35 if anticipacion < 3 else 1.15 if anticipacion < 10 else 1.0 if anticipacion < 30 else 0.88
        precio_unitario = tarifa * FACTOR_TARIFA_CANAL[canal] * factor_anticipacion * rnd.uniform(0.92, 1.08)
        pasajeros = []
        for _ in range(cantidad):
            nac = elegir_ponderado(rnd, NACIONALIDADES)
            pasajeros.append({
                "nombre": f"{rnd.choice(NOMBRES)} {rnd.choice(APELLIDOS)} {rnd.choice(APELLIDOS)}",
                "pasaporte": _pasaporte(rnd, nac),
                "nacionalidad": nac,
                "fecha_nacimiento": date(rnd.randint(1950, 2020), rnd.randint(1, 12), rnd.randint(1, 28)).isoformat(),
                "correo": f"pasajero{rnd.randint(100000, 999999)}@correo.example",
                "telefono": f"+506 {rnd.randint(6000, 8999)}-{rnd.randint(1000, 9999)}",
                "asiento": None,
            })
        monto = round(precio_unitario * cantidad, 2)
        if estado == "cancelada":
            monto = round(monto * 0.15, 2)  # penalidad retenida
        return {
            "id_reserva": f"RES-{v.id_operacion[3:]}-{secuencia:03d}",
            "id_operacion": v.id_operacion,
            "codigo_vuelo": v.codigo_vuelo,
            "canal": canal,
            "estado": estado,
            "fecha_reserva": fecha_reserva.isoformat(timespec="seconds"),
            "monto_usd": monto,
            "moneda": "USD",
            "equipaje": {"documentado": rnd.randint(0, cantidad), "mano": cantidad},
            "pasajeros": pasajeros,
            "actualizado_en": fecha_reserva.isoformat(timespec="seconds"),
        }

    while pendientes > 0:
        tamanio = min(pendientes, rnd.choices([1, 2, 3, 4], weights=[45, 33, 13, 9])[0])
        salida.append(nueva("confirmada", tamanio))
        pendientes -= tamanio
    # reservas que no viajan
    for _ in range(int(rnd.gauss(max(1, v.capacidad * 0.04), 1))):
        salida.append(nueva(rnd.choice(["cancelada", "cancelada", "no_show"]), rnd.choice([1, 1, 2])))
    for i, r in enumerate(salida):
        for j, p in enumerate(r["pasajeros"]):
            if r["estado"] == "confirmada":
                p["asiento"] = f"{(i * 2 + j) // 4 + 1}{'ABCD'[(i * 2 + j) % 4]}"
    return salida


def eventos_del_vuelo(v: Vuelo):
    """Eventos operativos que el sistema de torre publica en Kafka."""
    rnd = rnd_para("eventos", v.id_operacion)
    programada = datetime.combine(v.fecha, v.hora_salida)
    base = {
        "id_operacion": v.id_operacion,
        "codigo_vuelo": v.codigo_vuelo,
        "codigo_ruta": v.codigo_ruta,
        "matricula": v.matricula,
        "aeropuerto_origen": RUTA[v.codigo_ruta][1],
        "aeropuerto_destino": RUTA[v.codigo_ruta][2],
        "hora_programada": programada.isoformat(timespec="seconds"),
    }
    eventos = []

    def evento(tipo, momento, **extra):
        eventos.append({
            "id_evento": f"EV-{v.id_operacion[3:]}-{len(eventos) + 1:02d}",
            "tipo_evento": tipo,
            "ts_evento": momento.isoformat(timespec="seconds"),
            **base,
            **extra,
        })

    evento("vuelo_programado", programada - timedelta(hours=3))
    if v.cancelado:
        evento("vuelo_cancelado", programada - timedelta(minutes=rnd.randint(20, 120)),
               motivo="Condiciones meteorológicas" if v.clima_origen in ("Lluvia", "Tormenta") else "Mantenimiento no programado")
        return eventos
    if v.retraso_minutos > 15:
        evento("retraso_anunciado", programada - timedelta(minutes=rnd.randint(10, 40)),
               retraso_estimado_min=max(15, v.retraso_minutos + rnd.randint(-10, 10)))
    salida_real = programada + timedelta(minutes=v.retraso_minutos)
    evento("embarque_iniciado", salida_real - timedelta(minutes=rnd.randint(25, 35)))
    evento("despegue", salida_real, pasajeros_a_bordo=v.pasajeros)
    duracion = int(RUTA[v.codigo_ruta][3] / 4.2) + rnd.randint(5, 15)
    evento("aterrizaje", salida_real + timedelta(minutes=duracion))
    return eventos


def inicializar(semilla: int | None = None):
    """Prepara catálogos dependientes de la semilla (tripulación)."""
    global TRIPULANTES
    rnd = random.Random(semilla if semilla is not None else semilla_grupo())
    TRIPULANTES = _crear_tripulantes(rnd)
    return TRIPULANTES


inicializar()
