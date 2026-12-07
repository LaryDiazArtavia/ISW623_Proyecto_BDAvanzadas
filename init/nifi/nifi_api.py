"""Cliente mínimo de la API REST de Apache NiFi 2.x usado por los scripts del proyecto."""

from __future__ import annotations

import os
import time
import uuid

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


class NiFi:
    def __init__(self, url: str | None = None, usuario: str | None = None, clave: str | None = None):
        self.url = (url or os.environ.get("NIFI_URL", "https://localhost:8443/nifi-api")).rstrip("/")
        self.usuario = usuario or os.environ.get("NIFI_USUARIO", "admin")
        self.clave = clave or os.environ.get("NIFI_CLAVE", "Admin123456789")
        self.s = requests.Session()
        self.s.verify = False
        self.cliente = str(uuid.uuid4())
        self.autenticar()

    def autenticar(self, intentos: int = 90):
        for i in range(intentos):
            try:
                r = self.s.post(f"{self.url}/access/token",
                                data={"username": self.usuario, "password": self.clave}, timeout=10)
                if r.status_code == 201:
                    self.s.headers["Authorization"] = f"Bearer {r.text}"
                    return
            except requests.RequestException:
                pass
            if i % 10 == 0:
                print("esperando a NiFi...", flush=True)
            time.sleep(3)
        raise RuntimeError("No fue posible autenticarse en NiFi")

    # -- HTTP --------------------------------------------------------------
    def get(self, ruta, **kw):
        r = self.s.get(f"{self.url}{ruta}", timeout=60, **kw)
        r.raise_for_status()
        return r.json()

    def post(self, ruta, cuerpo=None, **kw):
        r = self.s.post(f"{self.url}{ruta}", json=cuerpo, timeout=120, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"POST {ruta}: {r.status_code} {r.text[:500]}")
        return r.json()

    def put(self, ruta, cuerpo):
        r = self.s.put(f"{self.url}{ruta}", json=cuerpo, timeout=120)
        if r.status_code >= 400:
            raise RuntimeError(f"PUT {ruta}: {r.status_code} {r.text[:500]}")
        return r.json()

    def delete(self, ruta, **params):
        r = self.s.delete(f"{self.url}{ruta}", params=params, timeout=60)
        if r.status_code >= 400:
            raise RuntimeError(f"DELETE {ruta}: {r.status_code} {r.text[:500]}")
        return r.json()

    def rev(self, version=0):
        return {"clientId": self.cliente, "version": version}

    # -- Utilidades --------------------------------------------------------
    def raiz(self) -> str:
        return self.get("/flow/process-groups/root")["processGroupFlow"]["id"]

    def grupos_hijos(self, pg: str):
        return self.get(f"/process-groups/{pg}/process-groups")["processGroups"]

    def buscar_grupo(self, pg: str, nombre: str):
        for g in self.grupos_hijos(pg):
            if g["component"]["name"] == nombre:
                return g
        return None

    def servicios(self, pg: str, descendientes: bool = True):
        return self.get(f"/flow/process-groups/{pg}/controller-services",
                        params={"includeAncestorGroups": "false",
                                "includeDescendantGroups": str(descendientes).lower()})["controllerServices"]

    def procesadores(self, pg: str):
        salida = []
        flujo = self.get(f"/flow/process-groups/{pg}")["processGroupFlow"]["flow"]
        salida += flujo["processors"]
        for g in flujo["processGroups"]:
            salida += self.procesadores(g["id"])
        return salida

    def actualizar_servicio(self, servicio: dict, propiedades: dict):
        ent = self.get(f"/controller-services/{servicio['id']}")
        return self.put(f"/controller-services/{servicio['id']}", {
            "revision": ent["revision"],
            "component": {"id": servicio["id"], "properties": propiedades},
        })

    def estado_servicios(self, pg: str, estado: str = "ENABLED"):
        """Habilita (o deshabilita) todos los servicios de un grupo y sus descendientes."""
        self.put(f"/flow/process-groups/{pg}/controller-services", {"id": pg, "state": estado})
        for _ in range(60):
            pendientes = [s for s in self.servicios(pg) if s["component"]["state"] != estado]
            if not pendientes:
                return
            time.sleep(2)
        invalidos = [(s["component"]["name"], s["component"].get("validationErrors")) for s in self.servicios(pg)
                     if s["component"]["state"] != estado]
        raise RuntimeError(f"Servicios sin pasar a {estado}: {invalidos}")

    def estado_procesadores(self, pg: str, estado: str = "RUNNING"):
        self.put(f"/flow/process-groups/{pg}", {"id": pg, "state": estado})

    def validar(self, pg: str):
        errores = []
        for p in self.procesadores(pg):
            c = p["component"]
            if c.get("validationErrors"):
                errores.append((c["name"], c["validationErrors"]))
        for s in self.servicios(pg):
            c = s["component"]
            if c.get("validationErrors") and c["state"] != "ENABLED":
                errores.append((c["name"], c["validationErrors"]))
        return errores
