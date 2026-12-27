"""Parámetros temporales para evitar bloqueos de IP en Conexia.
Se editan desde la app (Facturación → Parámetros) y quedan guardados en la base."""
from __future__ import annotations

import asyncio
import random
import time
from collections import deque
from datetime import datetime
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

from ..config import settings

DEFAULTS: dict = {
    "pausa_entre_cuits": [6, 14],           # seg. entre CUIT de la misma credencial
    "pausa_entre_credenciales": [20, 45],   # seg. al cambiar de usuario de Conexia
    "pausa_larga_cada_logins": 15,          # cada N logins, una pausa larga
    "pausa_larga": [90, 180],               # seg.
    "max_logins_hora": 45,                  # tope de logins por hora
    "backoff_error_base": 30,               # seg.; se duplica con cada error seguido (máx. 10 min)
    "max_errores_consecutivos": 5,          # al llegar, el job se pausa solo (posible bloqueo)
    "reintentos_por_cuit": 2,
    "timeout_por_cuit": 420,                # seg.
    "reiniciar_navegador_cada": 25,         # tareas
    "ventana_horaria": [7, 22],             # horas locales permitidas; [] = sin restricción
}


def mezclar(p: dict | None) -> dict:
    out = dict(DEFAULTS)
    for k, v in (p or {}).items():
        if k in DEFAULTS:
            out[k] = v
    return out


class Throttle:
    def __init__(self, params: dict, log: Callable[[str], None], debe_parar: Callable[[], Awaitable[bool]]):
        self.p = mezclar(params)
        self.log = log
        self.debe_parar = debe_parar
        self.logins: deque[float] = deque()
        self.total_logins = 0
        self.errores_seguidos = 0

    async def dormir(self, seg: float, motivo: str = "") -> bool:
        """Duerme en tramos de 1 s para poder pausar/cancelar en cualquier momento. True = interrumpido."""
        if motivo and seg >= 5:
            self.log(f"Pausa {seg:.0f}s — {motivo}")
        fin = time.monotonic() + seg
        while time.monotonic() < fin:
            if await self.debe_parar():
                return True
            await asyncio.sleep(min(1.0, fin - time.monotonic()))
        return False

    def _rango(self, k: str) -> float:
        a, b = self.p[k]
        return random.uniform(float(a), float(b))

    async def antes_de_login(self) -> bool:
        vh = self.p.get("ventana_horaria") or []
        if len(vh) == 2:
            while True:
                h = datetime.now(ZoneInfo(settings.timezone)).hour
                if int(vh[0]) <= h < int(vh[1]):
                    break
                if await self.dormir(300, f"fuera de la ventana horaria {vh[0]}–{vh[1]} h"):
                    return True
        ahora = time.time()
        while self.logins and ahora - self.logins[0] > 3600:
            self.logins.popleft()
        tope = int(self.p["max_logins_hora"])
        if len(self.logins) >= tope:
            espera = 3600 - (ahora - self.logins[0]) + random.uniform(5, 30)
            if await self.dormir(espera, f"tope de {tope} logins por hora"):
                return True
        n = int(self.p["pausa_larga_cada_logins"])
        if self.total_logins and n and self.total_logins % n == 0:
            if await self.dormir(self._rango("pausa_larga"), f"pausa larga cada {n} logins"):
                return True
        self.logins.append(time.time())
        self.total_logins += 1
        return False

    async def entre_cuits(self) -> bool:
        return await self.dormir(self._rango("pausa_entre_cuits"), "siguiente CUIT")

    async def entre_credenciales(self) -> bool:
        return await self.dormir(self._rango("pausa_entre_credenciales"), "cambio de credencial")

    def registrar_error(self) -> None:
        self.errores_seguidos += 1

    async def por_error(self) -> bool:
        seg = min(600, float(self.p["backoff_error_base"]) * 2 ** (self.errores_seguidos - 1))
        return await self.dormir(seg, f"espera por error ({self.errores_seguidos} seguidos)")

    def exito(self) -> None:
        self.errores_seguidos = 0

    @property
    def demasiados_errores(self) -> bool:
        return self.errores_seguidos >= int(self.p["max_errores_consecutivos"])
