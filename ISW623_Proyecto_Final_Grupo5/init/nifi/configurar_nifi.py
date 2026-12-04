"""Despliega en NiFi el flujo exportado (nifi/flujo_aerolinea.json) y lo pone en marcha.

1. Importa la definición versionada si el grupo aún no existe (idempotente).
2. Inyecta los secretos en el contexto de parámetros (no viajan en el archivo exportado).
3. Habilita los servicios de controlador y arranca todos los procesadores.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nifi_api import NiFi  # noqa: E402

DEFINICION = Path(__file__).resolve().parents[2] / "nifi" / "flujo_aerolinea.json"
NOMBRE_GRUPO = "Aerolinea Regional - Ingesta a raw"
CONTEXTO = "Aerolinea - secretos"
SECRETOS = {
    "PG_PW_NIFI": os.environ["PG_PW_NIFI"],
    "MONGO_PW_NIFI": os.environ["MONGO_PW_NIFI"],
    "MINIO_USUARIO_NIFI": os.environ.get("MINIO_USUARIO_NIFI", "nifi-ingesta"),
    "MINIO_CLAVE_NIFI": os.environ["MINIO_CLAVE_NIFI"],
}


def importar(nifi: NiFi, raiz: str) -> str:
    with DEFINICION.open("rb") as f:
        r = nifi.s.post(f"{nifi.url}/process-groups/{raiz}/process-groups/upload",
                        data={"groupName": NOMBRE_GRUPO, "positionX": "0", "positionY": "0",
                              "clientId": nifi.cliente, "disconnectedNodeAcknowledged": "false"},
                        files={"file": ("flujo_aerolinea.json", f, "application/json")}, timeout=120)
    if r.status_code >= 400:
        raise RuntimeError(f"No se pudo importar el flujo: {r.status_code} {r.text[:500]}")
    print(f"flujo importado desde {DEFINICION.name}", flush=True)
    return r.json()["id"]


def cargar_secretos(nifi: NiFi):
    contextos = nifi.get("/flow/parameter-contexts")["parameterContexts"]
    ctx = next(c for c in contextos if c["component"]["name"] == CONTEXTO)
    entidad = nifi.get(f"/parameter-contexts/{ctx['id']}")
    solicitud = nifi.post(f"/parameter-contexts/{ctx['id']}/update-requests", {
        "id": ctx["id"], "revision": entidad["revision"],
        "component": {"id": ctx["id"], "parameters": [
            {"parameter": {"name": k, "sensitive": True, "value": v}} for k, v in SECRETOS.items()]}})
    rid = solicitud["request"]["requestId"]
    for _ in range(60):
        estado = nifi.get(f"/parameter-contexts/{ctx['id']}/update-requests/{rid}")["request"]
        if estado["complete"]:
            break
        time.sleep(1)
    nifi.delete(f"/parameter-contexts/{ctx['id']}/update-requests/{rid}")
    if estado.get("failureReason"):
        raise RuntimeError(f"Error al cargar secretos: {estado['failureReason']}")
    print("secretos cargados en el contexto de parámetros", flush=True)


def main():
    nifi = NiFi()
    raiz = nifi.raiz()
    grupo = nifi.buscar_grupo(raiz, NOMBRE_GRUPO)
    pg = grupo["id"] if grupo else importar(nifi, raiz)
    cargar_secretos(nifi)
    nifi.estado_servicios(pg, "ENABLED")
    errores = nifi.validar(pg)
    if errores:
        raise SystemExit("El flujo tiene errores de validación:\n" + json.dumps(errores, ensure_ascii=False, indent=2))
    nifi.estado_procesadores(pg, "RUNNING")
    time.sleep(3)
    corriendo = [p["component"]["name"] for p in nifi.procesadores(pg) if p["component"]["state"] == "RUNNING"]
    print(f"NiFi listo: {len(corriendo)} procesadores en ejecución en '{NOMBRE_GRUPO}'", flush=True)


if __name__ == "__main__":
    main()
