"""Demostración en vivo de ServiLibros sobre la URL PÚBLICA del BFF (o local).

    python scripts/demo.py basico --bff https://servilibros-bff.onrender.com
    python scripts/demo.py caos   --bff https://servilibros-bff.onrender.com

Los tokens se firman aquí mismo con la clave privada de .claves/ (tools/emitir_token.py),
incluidos los tokens de ATAQUE (otra audiencia, vencido, alg none, kid ajeno).
Cada corrida deja su salida, con fecha, en evidencias/demo_<comando>.txt
"""

from __future__ import annotations

import argparse
import pathlib
import sys
import time
from datetime import datetime

import httpx
import jwt

RAIZ = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
from tools.emitir_token import ROLES, emitir  # noqa: E402

_salida: list[str] = []


def decir(texto: str = "") -> None:
    print(texto)
    _salida.append(texto)


def titulo(texto: str) -> None:
    decir(f"\n=== {texto} " + "=" * max(0, 70 - len(texto)))


def h(t: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {t}"}


def mostrar(r: httpx.Response, *cabeceras: str, nota: str = "") -> None:
    extra = " ".join(f"{k}={r.headers.get(k)}" for k in cabeceras if k in r.headers)
    decir(f"  {r.request.method} {r.request.url.path} -> {r.status_code} {extra} {nota}".rstrip())


def tok(sub: str, rol: str = "lector", **kw: object) -> str:
    return emitir(sub, ROLES[rol], 3600, **kw)  # type: ignore[arg-type]


def basico(c: httpx.Client) -> None:
    ana, beto = tok("ana"), tok("beto")

    titulo("A1 · el BFF responde por HTTPS (la 1.ª vez puede tardar ~1 min)")
    t0 = time.perf_counter()
    mostrar(c.get("/health/ready"), nota=f"({time.perf_counter() - t0:.1f} s)")

    titulo("C1/C3 · llamada completa por el BFF con token")
    r = c.get("/v1/lector/inicio", headers=h(ana))
    mostrar(r, "X-Degradado", "X-Instancia")
    cuerpo = r.json() if r.status_code == 200 else {}
    decir(f"  libros={len(cuerpo.get('libros', []))} degradado={cuerpo.get('degradado')} "
          f"breakers={cuerpo.get('estado_breakers')}")

    titulo("A2 · se guarda un préstamo en la base de préstamos (Neon)")
    r = c.post("/v1/lector/prestamos", json={"codigo_libro": "SL-002", "dias": 7}, headers=h(ana))
    mostrar(r)
    pid = r.json().get("id") if r.status_code == 201 else None
    if pid is None:
        decir(f"  ({r.json().get('detail')}: se usa un préstamo activo de ana)")
        lista = c.get("/v1/lector/prestamos", headers=h(ana)).json().get("prestamos", [])
        activos = [p for p in lista if p["estado"] == "ACTIVO"]
        pid = activos[0]["id"] if activos else None
    decir(f"  -> en Neon (SQL Editor): SELECT * FROM prestamos WHERE id = {pid};")

    titulo("B3 · códigos de dominio: 404, 409, 422")
    mostrar(c.post("/v1/lector/prestamos", json={"codigo_libro": "SL-999999", "dias": 3}, headers=h(ana)),
            nota="(libro inexistente: 404)")
    mostrar(c.post("/v1/lector/prestamos", json={"codigo_libro": "SL-002", "dias": 7}, headers=h(ana)),
            nota="(ya lo tiene: 409)")
    mostrar(c.post("/v1/lector/prestamos", json={"codigo_libro": "XX", "dias": 0}, headers=h(ana)),
            nota="(cuerpo inválido: 422)")

    titulo("C3 · anti-BOLA: beto pide el préstamo de ana")
    if pid:
        mostrar(c.get(f"/v1/lector/prestamos/{pid}", headers=h(ana)), nota="(ana: 200)")
        mostrar(c.get(f"/v1/lector/prestamos/{pid}", headers=h(beto)), nota="(beto: 404)")

    titulo("C3 · tokens de ataque")
    ahora = int(time.time())
    alg_none = jwt.encode({"sub": "ana", "iss": "x", "aud": "servilibros-api", "iat": ahora,
                           "nbf": ahora, "exp": ahora + 300, "scope": ROLES["lector"]},
                          None, algorithm="none")  # type: ignore[arg-type]
    casos = [
        ("sin token", {}),
        ("otra audiencia", h(emitir("ana", ROLES["lector"], 600, aud="otra-api"))),
        ("otro emisor", h(emitir("ana", ROLES["lector"], 600, iss="https://malo.example"))),
        ("vencido", h(emitir("ana", ROLES["lector"], -600))),
        ("alg none", h(alg_none)),
        ("kid ajeno", h(emitir("ana", ROLES["lector"], 600, kid="kid-falso"))),
    ]
    for nombre, cab in casos:
        mostrar(c.get("/v1/lector/inicio", headers=cab), nota=f"({nombre}: 401)")
    solo_leer = emitir("ana", "prestamos:leer", 600)
    mostrar(c.post("/v1/lector/prestamos", json={"codigo_libro": "SL-003", "dias": 3}, headers=h(solo_leer)),
            nota="(sin scope prestamos:escribir: 403)")
    mostrar(c.post("/v1/biblioteca/libros", json={}, headers=h(ana)), nota="(lector sin catalogo:admin: 403)")

    titulo("C1 · versión antigua con Deprecation y Sunset")
    mostrar(c.get("/v0/lector/inicio", headers=h(ana)), "Deprecation", "Sunset")


def caos(c: httpx.Client) -> None:
    titulo("EXPERIMENTO DE CAOS: se suspende el servicio préstamos en Render")
    decir("  Hipótesis: con préstamos suspendido, /v1/lector/inicio sigue en 200 con")
    decir("  X-Degradado=prestamos; el breaker pasa a OPEN y la respuesta degradada se acelera.")
    ana = tok("ana")
    mostrar(c.get("/v1/lector/inicio", headers=h(ana)), "X-Degradado")
    input("\n  >>> En Render: servilibros-prestamos -> Settings -> Suspend Web Service.\n"
          "      Cuando diga 'Suspended', presione Enter aquí... ")
    decir(f"  [{datetime.now():%H:%M:%S}] préstamos suspendido")
    for i in range(8):
        t0 = time.perf_counter()
        r = c.get("/v1/lector/inicio", headers=h(ana))
        ms = (time.perf_counter() - t0) * 1000
        b = r.json().get("estado_breakers", {}) if r.status_code == 200 else {}
        decir(f"  #{i + 1}: {r.status_code} X-Degradado={r.headers.get('X-Degradado')} "
              f"{ms:7.0f} ms  breaker_prestamos={b.get('prestamos')}")
    mostrar(c.get("/v1/lector/prestamos", headers=h(ana)), nota="(vista donde préstamos es CRÍTICO: 503)")
    input("\n  >>> En Render: servilibros-prestamos -> Resume Web Service.\n"
          "      Espere a que diga 'Live' y presione Enter... ")
    decir(f"  [{datetime.now():%H:%M:%S}] préstamos reanudado; se espera el reposo del breaker")
    time.sleep(20)
    for i in range(3):
        r = c.get("/v1/lector/inicio", headers=h(ana))
        b = r.json().get("estado_breakers", {}) if r.status_code == 200 else {}
        decir(f"  recuperación #{i + 1}: {r.status_code} X-Degradado={r.headers.get('X-Degradado')} "
              f"breaker_prestamos={b.get('prestamos')}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("comando", choices=["basico", "caos"])
    ap.add_argument("--bff", required=True, help="URL del BFF, p. ej. https://servilibros-bff.onrender.com")
    a = ap.parse_args()
    decir(f"ServiLibros · demo '{a.comando}' · {datetime.now():%Y-%m-%d %H:%M:%S} (hora local) · {a.bff}")
    with httpx.Client(base_url=a.bff.rstrip("/"), timeout=180) as c:
        basico(c) if a.comando == "basico" else caos(c)
    destino = RAIZ / "evidencias" / f"demo_{a.comando}.txt"
    destino.write_text("\n".join(_salida) + "\n", encoding="utf-8")
    print(f"\n(salida guardada en {destino.relative_to(RAIZ)})")


if __name__ == "__main__":
    main()
