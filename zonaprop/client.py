"""Cliente del endpoint interno de listados de Zonaprop.

Endpoint relevado el 2026-11-25 desde el frontend (RPLIS v8.330):
    POST https://www.zonaprop.com.ar/rplis-api/postings
    body JSON (ver BODY_TEMPLATE) -> {"listPostings": [...30], "paging": {...}, ...}

Anti-bot: Cloudflare. Se usa curl_cffi con impersonation de Chrome (TLS/JA3 + HTTP/2
iguales a un navegador). Si igual aparece el challenge, no se intenta resolverlo: se informa el bloqueo
(docs/TECNICO.md § Cloudflare). ZP_COOKIES / ZP_USER_AGENT permiten usar las de tu propia sesión.
"""
from __future__ import annotations

import json
import logging
import os
import random
import time
from collections.abc import Callable
from copy import deepcopy
from typing import Any

from curl_cffi import requests as cffi

log = logging.getLogger("zonaprop.client")

BASE_URL = "https://www.zonaprop.com.ar"
POSTINGS_PATH = "/rplis-api/postings"
MIN_DELAY_FLOOR = 1.0  # piso duro entre requests: el kit es para uso a bajo ritmo

# Body exacto que manda el frontend (capturado al paginar alquileres en CABA).
BODY_TEMPLATE: dict[str, Any] = {
    "q": None, "direccion": None, "moneda": "", "preciomin": None, "preciomax": None,
    "services": "", "general": "", "searchbykeyword": "", "amenidades": "",
    "caracteristicasprop": None, "comodidades": "", "disposicion": None, "roomType": "",
    "outside": "", "areaPrivativa": "", "areaComun": "", "multipleRets": "",
    "tipoDePropiedad": "", "subtipoDePropiedad": None, "tipoDeOperacion": "",
    "garages": None, "antiguedad": None, "expensasminimo": None, "expensasmaximo": None,
    "withoutguarantor": None, "habitacionesminimo": 0, "habitacionesmaximo": 0,
    "ambientesminimo": 0, "ambientesmaximo": 0, "banos": None, "superficieCubierta": 1,
    "idunidaddemedida": 1, "metroscuadradomin": None, "metroscuadradomax": None,
    "tipoAnunciante": "ALL", "grupoTipoDeMultimedia": "", "publicacion": None,
    "sort": "relevance", "etapaDeDesarrollo": "", "auctions": None, "polygonApplied": None,
    "idInmobiliaria": None, "excludePostingContacted": "", "banks": "", "places": "",
    "condominio": "", "preTipoDeOperacion": "", "pagina": 1, "city": None,
    "province": None, "zone": None, "valueZone": None, "subZone": None, "coordenates": None,
}


class ZonapropError(RuntimeError):
    pass


class BlockedError(ZonapropError):
    """Cloudflare (u otro WAF) devolvió un challenge o un bloqueo."""


def build_body(filters: dict[str, Any], page: int = 1) -> dict[str, Any]:
    body = deepcopy(BODY_TEMPLATE)
    unknown = set(filters) - set(body)
    if unknown:
        raise ValueError(f"Campos de filtro desconocidos: {sorted(unknown)}")
    body.update(filters)
    body["pagina"] = page
    return body


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        raise ZonapropError(f"{name} debe ser un número (segundos)") from None


class ZonapropClient:
    def __init__(
        self,
        min_delay: float = 2.0,
        max_delay: float = 4.0,
        max_retries: int = 4,
        impersonate: str = "chrome",
        proxy: str | None = None,
        timeout: float = 30.0,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self.min_delay = max(MIN_DELAY_FLOOR, _env_float("ZP_MIN_DELAY", min_delay))
        self.max_delay = max(self.min_delay, _env_float("ZP_MAX_DELAY", max_delay))
        self.max_retries = max_retries
        self.timeout = timeout
        self.on_status = on_status
        proxy = proxy or os.getenv("ZP_PROXY")
        self.session = cffi.Session(
            impersonate=impersonate,
            proxies={"https": proxy, "http": proxy} if proxy else None,
        )
        ua = os.getenv("ZP_USER_AGENT")
        if ua:
            self.session.headers["User-Agent"] = ua
        cookies = os.getenv("ZP_COOKIES")  # "nombre=valor; otra=valor"
        if cookies:
            for part in cookies.split(";"):
                if "=" in part:
                    k, v = part.strip().split("=", 1)
                    self.session.cookies.set(k, v, domain=".zonaprop.com.ar")
        self._last_request = 0.0
        self._warmed = False

    # -- infra -------------------------------------------------------------
    def _wait(self, seconds: float, label: str = "esperando ritmo") -> None:
        if not self.on_status:
            time.sleep(seconds)
            return
        # ponytail: tick en el sleep del cliente; hilo aparte sólo si hiciera falta animar durante el I/O HTTP
        left = seconds
        while left > 0:
            self.on_status(f"{label} ({left:.1f} s)…")
            step = min(0.25, left)
            time.sleep(step)
            left -= step

    def _retry(self, err: ZonapropError, attempt: int, wait_s: float, msg: str = "%s (intento %d)") -> ZonapropError:
        if self.on_status:
            self.on_status("")
        log.warning(msg, err, attempt)
        self._wait(wait_s, f"reintento {attempt}/{self.max_retries}")
        return err

    def _throttle(self) -> None:
        # jitter de ritmo, no criptografía
        wait = random.uniform(self.min_delay, self.max_delay) - (time.monotonic() - self._last_request)  # noqa: S311  # nosec B311
        if wait > 0:
            self._wait(wait)
        self._last_request = time.monotonic()

    @staticmethod
    def _looks_blocked(resp) -> bool:
        if resp.status_code in (403, 429, 503):
            return True
        ctype = resp.headers.get("content-type", "")
        return "text/html" in ctype and ("cf-chl" in resp.text or "Just a moment" in resp.text)

    def warm_up(self) -> None:
        """GET a la home para obtener cookies de sesión como lo haría un navegador."""
        if self._warmed:
            return
        self._throttle()
        if self.on_status:
            self.on_status("abriendo sesión en Zonaprop…")
        r = self.session.get(BASE_URL + "/", timeout=self.timeout)
        if self._looks_blocked(r):
            raise BlockedError(f"Home bloqueada (HTTP {r.status_code}). Ver docs/TECNICO.md § Cloudflare.")
        self._warmed = True

    # -- API ---------------------------------------------------------------
    def fetch_page(self, filters: dict[str, Any], page: int = 1, referer_path: str = "/inmuebles.html") -> dict[str, Any]:
        self.warm_up()
        body = build_body(filters, page)
        headers = {
            "content-type": "application/json",
            "accept": "application/json",
            "origin": BASE_URL,
            "referer": BASE_URL + referer_path,
        }
        last_err: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            self._throttle()
            if self.on_status:
                self.on_status(f"consultando página {page}…")
            try:
                r = self.session.post(BASE_URL + POSTINGS_PATH, data=json.dumps(body),
                                      headers=headers, timeout=self.timeout)
            except Exception as e:  # red
                # sólo el tipo: el mensaje de curl puede incluir la URL del proxy con credenciales
                last_err = self._retry(ZonapropError(f"Error de red: {type(e).__name__}"), attempt, 2 ** attempt)
                continue
            if self._looks_blocked(r):
                last_err = self._retry(BlockedError(f"HTTP {r.status_code} en {POSTINGS_PATH} (página {page})"),
                                       attempt, min(30, 3 * 2 ** attempt), "%s; backoff (intento %d)")
                continue
            if r.status_code in (502, 504):  # caída transitoria del sitio: reintentar
                last_err = self._retry(ZonapropError(f"HTTP {r.status_code} transitorio en {POSTINGS_PATH}"),
                                       attempt, 2 ** attempt)
                continue
            if r.status_code == 500:
                # Un 500 estable es un filtro mal formado, no un bloqueo: no se reintenta.
                raise ZonapropError("HTTP 500: el endpoint rechazó el body (¿filtro inválido?)")
            try:
                data = r.json()
            except ValueError as e:
                raise ZonapropError(f"Respuesta no JSON (HTTP {r.status_code}): {r.text[:200]}") from e
            if "listPostings" not in data:
                raise ZonapropError(f"Respuesta sin listPostings; claves: {list(data)[:15]}")
            return data
        raise last_err or ZonapropError("Sin respuesta")

    def iter_pages(self, filters: dict[str, Any], max_pages: int = 1, start_page: int = 1,
                   referer_path: str = "/inmuebles.html"):
        """Itera páginas hasta max_pages o hasta la última. Devuelve (page, data)."""
        page = start_page
        while page < start_page + max_pages:
            data = self.fetch_page(filters, page, referer_path)
            yield page, data
            paging = data.get("paging") or {}
            if paging.get("lastPage") or not data.get("listPostings"):
                break
            page += 1
