#!/usr/bin/env python3
"""Robot de publicaciones de Cam & Bay en Instagram.

Lee calendario.csv y publica lo que toca con la API oficial de Instagram (inicio de sesión con
Instagram). GitHub Actions lo ejecuta cada 15 minutos (.github/workflows/publicar.yml).

Variables de entorno
  IG_TOKEN     clave de acceso inicial (secreto del repositorio). También es la base de la clave
               que cifra la clave renovada que se guarda en estado/token.enc.
  MODO         "publicar" (por defecto) o "prueba": revisa la clave, la cuenta y los archivos,
               y prepara la próxima publicación sin publicarla.
  REPO, SHA    repositorio y commit; los pone GitHub Actions y sirven para armar los enlaces.
  MEDIA_BASE   opcional: dirección base de los archivos (por defecto, jsDelivr fijado al commit).
  AHORA        opcional, solo para pruebas: fecha y hora ISO que reemplaza al reloj.
  SIN_GIT      opcional, solo para pruebas: no hace commit ni push del estado.
  IG_API, IG_API_RAIZ  opcional, solo para pruebas.
"""
import base64
import csv
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
from cryptography.fernet import Fernet, InvalidToken

ZONA = ZoneInfo("America/Argentina/Buenos_Aires")
API = os.environ.get("IG_API", "https://graph.instagram.com/v25.0").rstrip("/")
API_RAIZ = os.environ.get("IG_API_RAIZ", "https://graph.instagram.com").rstrip("/")
RAIZ = Path(__file__).resolve().parent.parent
CALENDARIO = RAIZ / "calendario.csv"
CARPETA_ESTADO = RAIZ / "estado"
ESTADO = CARPETA_ESTADO / "estado.json"
TOKEN_CIFRADO = CARPETA_ESTADO / "token.enc"
REGISTRO = CARPETA_ESTADO / "registro.md"
MODO = (os.environ.get("MODO") or "publicar").strip().lower()
REPO = os.environ.get("REPO") or os.environ.get("GITHUB_REPOSITORY", "")
SHA = os.environ.get("SHA") or os.environ.get("GITHUB_SHA", "main")
TIPOS = {"historia", "post", "reel", "carrusel"}
VENTANA = {"historia": dt.timedelta(hours=6), "post": dt.timedelta(hours=24),
           "reel": dt.timedelta(hours=24), "carrusel": dt.timedelta(hours=24)}
MAX_POR_CORRIDA = 4
MAX_INTENTOS = 3
RENOVAR_CADA = dt.timedelta(days=6)
IMAGEN = (".jpg", ".jpeg")
VIDEO = (".mp4", ".mov")

_secretos = []
_resumen = []


# ---------------------------------------------------------------- utilidades
def ahora():
    v = os.environ.get("AHORA")
    if v:
        t = dt.datetime.fromisoformat(v)
        return t if t.tzinfo else t.replace(tzinfo=ZONA)
    return dt.datetime.now(dt.timezone.utc)


def ocultar(valor):
    """Registra un valor secreto: GitHub lo tapa en los registros y limpiar() lo saca de los mensajes."""
    if valor and valor not in _secretos:
        _secretos.append(valor)
        print(f"::add-mask::{valor}", flush=True)


def limpiar(texto):
    texto = str(texto)
    for s in _secretos:
        texto = texto.replace(s, "***")
    return texto[:600]


def log(msg):
    print(f"[{ahora().astimezone(ZONA):%d/%m %H:%M}] {limpiar(msg)}", flush=True)


def resumen(linea):
    _resumen.append(limpiar(linea))


def escribir_resumen():
    destino = os.environ.get("GITHUB_STEP_SUMMARY")
    texto = "\n".join(_resumen) + "\n"
    if destino:
        with open(destino, "a", encoding="utf-8") as f:
            f.write(texto)
    print(texto)


class ErrorAPI(Exception):
    def __init__(self, mensaje, codigo=None, subcodigo=None, http=None):
        super().__init__(limpiar(mensaje))
        self.codigo, self.subcodigo, self.http = codigo, subcodigo, http


class Sesion:
    def __init__(self, token):
        self.token = token
        self.s = requests.Session()

    def _llamar(self, metodo, url, datos):
        datos = dict(datos)
        datos["access_token"] = self.token
        ultimo = None
        for intento in range(4):
            try:
                if metodo == "GET":
                    r = self.s.get(url, params=datos, timeout=60)
                else:
                    r = self.s.post(url, data=datos, timeout=120)
            except requests.RequestException as e:
                ultimo = ErrorAPI(f"sin respuesta de Instagram ({type(e).__name__})")
                time.sleep(3 * (intento + 1))
                continue
            try:
                j = r.json()
            except ValueError:
                j = {}
            if r.status_code < 400 and "error" not in j:
                return j
            err = j.get("error") or {}
            ultimo = ErrorAPI(err.get("error_user_msg") or err.get("message") or r.text or f"HTTP {r.status_code}",
                              err.get("code"), err.get("error_subcode"), r.status_code)
            transitorio = r.status_code >= 500 or err.get("code") in (1, 2, 4, 17, 32, 613) or err.get("is_transient")
            if not transitorio:
                break
            time.sleep(5 * (intento + 1))
        raise ultimo

    def get(self, ruta, **datos):
        return self._llamar("GET", f"{API}/{ruta}", datos)

    def post(self, ruta, **datos):
        return self._llamar("POST", f"{API}/{ruta}", datos)


# ---------------------------------------------------------------- estado y calendario
def leer_estado():
    if ESTADO.exists():
        return json.loads(ESTADO.read_text(encoding="utf-8") or "{}")
    return {}


def guardar_estado(estado, mensaje=None):
    CARPETA_ESTADO.mkdir(exist_ok=True)
    ESTADO.write_text(json.dumps(estado, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    if mensaje:
        git_guardar(mensaje)


def anotar_registro(fila):
    CARPETA_ESTADO.mkdir(exist_ok=True)
    cab = "| Cuándo | Qué | Resultado |\n|---|---|---|\n"
    filas = []
    if REGISTRO.exists():
        lineas = REGISTRO.read_text(encoding="utf-8").splitlines()
        filas = [l for l in lineas if l.startswith("| ") and not l.startswith("| Cuándo")]
    filas.insert(0, fila)
    REGISTRO.write_text("# Registro de publicaciones\n\nLo más nuevo arriba.\n\n" + cab + "\n".join(filas[:300]) + "\n",
                        encoding="utf-8")


def git_guardar(mensaje):
    if os.environ.get("SIN_GIT"):
        return
    try:
        subprocess.run(["git", "add", "estado"], cwd=RAIZ, check=True, capture_output=True)
        if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=RAIZ).returncode == 0:
            return
        subprocess.run(["git", "commit", "-q", "-m", f"{mensaje} [skip ci]"], cwd=RAIZ, check=True, capture_output=True)
        rama = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=RAIZ, capture_output=True,
                              text=True).stdout.strip() or "main"
        for intento in range(4):
            if subprocess.run(["git", "push", "-q", "origin", f"HEAD:{rama}"], cwd=RAIZ, capture_output=True).returncode == 0:
                return
            subprocess.run(["git", "pull", "--rebase", "-q", "origin", rama], cwd=RAIZ, capture_output=True)
            time.sleep(3 * (intento + 1))
        log("Aviso: no se pudo subir el estado a GitHub; se reintenta en la próxima corrida.")
    except subprocess.CalledProcessError as e:
        log(f"Aviso: falló git ({e.stderr.decode(errors='ignore')[:200]})")


def leer_calendario():
    items, problemas = [], []
    with open(CALENDARIO, encoding="utf-8-sig", newline="") as f:
        for n, fila in enumerate(csv.DictReader(f), start=2):
            fila = {k.strip(): (v or "").strip() for k, v in fila.items() if k}
            if not fila.get("id") or fila["id"].startswith("#"):
                continue
            try:
                cuando = dt.datetime.strptime(f"{fila['fecha']} {fila['hora']}", "%Y-%m-%d %H:%M").replace(tzinfo=ZONA)
            except ValueError:
                problemas.append(f"fila {n} ({fila['id']}): fecha u hora inválida")
                continue
            tipo = fila.get("tipo", "").lower()
            archivos = [a.strip() for a in fila.get("archivos", "").split("|") if a.strip()]
            if tipo not in TIPOS:
                problemas.append(f"fila {n} ({fila['id']}): tipo '{tipo}' desconocido")
                continue
            if not archivos:
                problemas.append(f"fila {n} ({fila['id']}): sin archivos")
                continue
            if tipo == "carrusel" and not 2 <= len(archivos) <= 10:
                problemas.append(f"fila {n} ({fila['id']}): un carrusel lleva de 2 a 10 imágenes")
                continue
            if tipo in ("historia", "post", "reel") and len(archivos) != 1:
                problemas.append(f"fila {n} ({fila['id']}): {tipo} lleva un solo archivo")
                continue
            items.append({"id": fila["id"], "cuando": cuando, "tipo": tipo, "archivos": archivos,
                          "texto": fila.get("texto", ""), "portada_ms": fila.get("portada_ms", "")})
    vistos = set()
    for it in items:
        if it["id"] in vistos:
            problemas.append(f"id repetido: {it['id']}")
        vistos.add(it["id"])
    return sorted(items, key=lambda x: x["cuando"]), problemas


# ---------------------------------------------------------------- clave de acceso
def _fernet():
    base = os.environ["IG_TOKEN"].strip().encode()
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"cambay-ig|" + base).digest()))


def obtener_sesion():
    """Devuelve (sesion, datos de la cuenta). Prueba primero la clave renovada y después la original."""
    original = os.environ.get("IG_TOKEN", "").strip()
    ocultar(original)
    candidatos = []
    if TOKEN_CIFRADO.exists():
        try:
            renovada = _fernet().decrypt(TOKEN_CIFRADO.read_text().strip().encode()).decode()
            ocultar(renovada)
            candidatos.append(renovada)
        except (InvalidToken, ValueError):
            log("La clave guardada no corresponde al secreto actual; uso la del secreto.")
    candidatos.append(original)
    error = None
    for tok in dict.fromkeys(candidatos):
        ses = Sesion(tok)
        try:
            yo = ses.get("me", fields="user_id,username,account_type")
            return ses, yo
        except ErrorAPI as e:
            error = e
    raise error


def renovar_si_toca(ses, estado):
    info = estado.setdefault("_clave", {})
    ultima = info.get("renovada")
    if ultima and ahora() - dt.datetime.fromisoformat(ultima) < RENOVAR_CADA:
        return
    try:
        r = requests.get(f"{API_RAIZ}/refresh_access_token",
                         params={"grant_type": "ig_refresh_token", "access_token": ses.token}, timeout=60)
        j = r.json()
    except (requests.RequestException, ValueError) as e:
        log(f"No se pudo renovar la clave ahora ({type(e).__name__}); se reintenta más tarde.")
        return
    nueva = j.get("access_token")
    if not nueva:
        log(f"Instagram no renovó la clave todavía: {limpiar((j.get('error') or {}).get('message', j))}")
        return
    ocultar(nueva)
    TOKEN_CIFRADO.parent.mkdir(exist_ok=True)
    TOKEN_CIFRADO.write_text(_fernet().encrypt(nueva.encode()).decode())
    ses.token = nueva
    vence = ahora() + dt.timedelta(seconds=int(j.get("expires_in") or 0))
    info.update({"renovada": ahora().isoformat(), "vence": vence.astimezone(ZONA).strftime("%d/%m/%Y")})
    log(f"Clave renovada; vence el {info['vence']}.")
    guardar_estado(estado, "Clave de acceso renovada")


# ---------------------------------------------------------------- archivos
def url_archivo(ruta):
    base = os.environ.get("MEDIA_BASE")
    if not base:
        base = f"https://cdn.jsdelivr.net/gh/{REPO}@{SHA}/"
    return base.rstrip("/") + "/" + quote(ruta)


def verificar_url(url):
    """Comprueba que Instagram va a poder bajar el archivo (200 y tipo imagen o video)."""
    for intento in range(3):
        try:
            r = requests.get(url, headers={"Range": "bytes=0-1023"}, timeout=60, stream=True)
            tipo = r.headers.get("Content-Type", "")
            r.close()
            if r.status_code in (200, 206) and (tipo.startswith("image/") or tipo.startswith("video/")):
                return True, tipo
            motivo = f"HTTP {r.status_code}, tipo '{tipo}'"
        except requests.RequestException as e:
            motivo = type(e).__name__
        time.sleep(4 * (intento + 1))
    return False, motivo


def es_video(ruta):
    return ruta.lower().endswith(VIDEO)


# ---------------------------------------------------------------- publicación
def esperar(ses, contenedor, limite_s):
    fin = time.time() + limite_s
    while True:
        j = ses.get(contenedor, fields="status_code,status")
        estado = j.get("status_code")
        if estado in ("FINISHED", "PUBLISHED"):
            return estado
        if estado in ("ERROR", "EXPIRED"):
            raise ErrorAPI(f"Instagram no pudo procesar el archivo ({estado}: {j.get('status', '')})")
        if time.time() > fin:
            raise ErrorAPI("Instagram tardó demasiado en procesar el archivo")
        time.sleep(5)


def crear_contenedor(ses, ig, item):
    tipo, archivos = item["tipo"], item["archivos"]
    for a in archivos:
        if not a.lower().endswith(IMAGEN + VIDEO):
            raise ErrorAPI(f"formato no admitido: {a} (usar JPG o MP4)")
    urls = []
    for a in archivos:
        u = url_archivo(a)
        ok, detalle = verificar_url(u)
        if not ok:
            raise ErrorAPI(f"no se puede bajar {a}: {detalle}")
        urls.append(u)
    if tipo == "carrusel":
        hijos = []
        for a, u in zip(archivos, urls):
            datos = {"is_carousel_item": "true"}
            if es_video(a):
                datos.update(video_url=u, media_type="VIDEO")
            else:
                datos.update(image_url=u)
            hijo = ses.post(f"{ig}/media", **datos)["id"]
            esperar(ses, hijo, 600 if es_video(a) else 180)
            hijos.append(hijo)
        datos = {"media_type": "CAROUSEL", "children": ",".join(hijos)}
        if item["texto"]:
            datos["caption"] = item["texto"]
        c = ses.post(f"{ig}/media", **datos)["id"]
        esperar(ses, c, 180)
        return c
    a, u = archivos[0], urls[0]
    if tipo == "historia":
        datos = {"media_type": "STORIES", ("video_url" if es_video(a) else "image_url"): u}
    elif tipo == "reel":
        if not es_video(a):
            raise ErrorAPI("un reel tiene que ser un video MP4")
        datos = {"media_type": "REELS", "video_url": u, "share_to_feed": "true"}
        if item["portada_ms"]:
            datos["thumb_offset"] = item["portada_ms"]
        if item["texto"]:
            datos["caption"] = item["texto"]
    else:  # post
        if es_video(a):
            raise ErrorAPI("para publicar un video en el feed usá el tipo reel")
        datos = {"image_url": u}
        if item["texto"]:
            datos["caption"] = item["texto"]
    c = ses.post(f"{ig}/media", **datos)["id"]
    esperar(ses, c, 900 if es_video(a) else 180)
    return c


def publicar_contenedor(ses, ig, contenedor):
    for intento in range(6):
        try:
            return ses.post(f"{ig}/media_publish", creation_id=contenedor)["id"]
        except ErrorAPI as e:
            if e.codigo == 9007 or "not ready" in str(e).lower():
                time.sleep(10)
                continue
            raise
    raise ErrorAPI("Instagram no dejó publicar el archivo a tiempo")


def enlace(ses, media_id):
    try:
        return ses.get(media_id, fields="permalink").get("permalink", "")
    except ErrorAPI:
        return ""


def nombre(item):
    return f"{item['tipo']} {item['cuando'].astimezone(ZONA):%d/%m %H:%M} · {item['id']}"


def procesar(ses, ig, cuenta, item, estado):
    reg = estado.setdefault(item["id"], {"estado": "pendiente", "intentos": 0})
    if reg.get("estado") == "en_curso" and reg.get("contenedor"):
        try:                                       # quedó a medias en una corrida anterior
            st = ses.get(reg["contenedor"], fields="status_code").get("status_code")
        except ErrorAPI:
            st = None
        if st == "PUBLISHED":
            reg.update(estado="publicada", cuando=ahora().astimezone(ZONA).isoformat(timespec="minutes"))
            guardar_estado(estado, f"Publicada: {item['id']}")
            return
        if st != "FINISHED":
            reg.pop("contenedor", None)
    if item["tipo"] == "historia" and str(cuenta.get("account_type", "")).upper() not in ("BUSINESS", ""):
        raise ErrorAPI("las historias solo se publican solas si la cuenta de Instagram es de Empresa")
    reg["intentos"] = reg.get("intentos", 0) + 1
    if not reg.get("contenedor"):
        reg["contenedor"] = crear_contenedor(ses, ig, item)
    reg["estado"] = "en_curso"
    guardar_estado(estado, f"Publicando: {item['id']}")
    media_id = publicar_contenedor(ses, ig, reg["contenedor"])
    link = enlace(ses, media_id)
    reg.update(estado="publicada", media_id=media_id, enlace=link,
               cuando=ahora().astimezone(ZONA).isoformat(timespec="minutes"))
    reg.pop("error", None)
    anotar_registro(f"| {ahora().astimezone(ZONA):%d/%m %H:%M} | {nombre(item)} | ✅ publicada {link} |")
    guardar_estado(estado, f"Publicada: {item['id']}")
    log(f"Publicada: {nombre(item)} {link}")
    resumen(f"- ✅ Publicada: {nombre(item)} {link}")


def correr_publicar(ses, cuenta, items, estado):
    ig = cuenta.get("user_id") or cuenta.get("id") or "me"
    renovar_si_toca(ses, estado)
    try:
        lim = ses.get(f"{ig}/content_publishing_limit", fields="quota_usage,config")
        d = (lim.get("data") or [{}])[0]
        usado, total = d.get("quota_usage", 0), (d.get("config") or {}).get("quota_total", 100)
        if usado >= total:
            log(f"Se llegó al límite diario de Instagram ({usado}/{total}); se sigue más tarde.")
            return 0
    except ErrorAPI as e:
        log(f"No se pudo leer el límite de publicaciones: {e}")
    t = ahora()
    hechas = errores = 0
    for item in items:
        reg = estado.get(item["id"], {})
        if reg.get("estado") in ("publicada", "vencida", "descartada"):
            continue
        if t < item["cuando"]:
            continue
        if t - item["cuando"] > VENTANA[item["tipo"]] and reg.get("estado") != "en_curso":
            estado.setdefault(item["id"], {}).update(estado="vencida")
            anotar_registro(f"| {t.astimezone(ZONA):%d/%m %H:%M} | {nombre(item)} | ⏭️ vencida (no se publicó a tiempo) |")
            guardar_estado(estado, f"Vencida: {item['id']}")
            resumen(f"- ⏭️ Vencida sin publicar: {nombre(item)}")
            continue
        if reg.get("intentos", 0) >= MAX_INTENTOS:
            continue
        if hechas >= MAX_POR_CORRIDA:
            break
        try:
            procesar(ses, ig, cuenta, item, estado)
            hechas += 1
        except ErrorAPI as e:
            errores += 1
            r = estado.setdefault(item["id"], {})
            r["error"] = str(e)
            if r.get("estado") != "en_curso":
                r["estado"] = "error" if r.get("intentos", 0) >= MAX_INTENTOS else "pendiente"
            anotar_registro(f"| {t.astimezone(ZONA):%d/%m %H:%M} | {nombre(item)} | ❌ intento {r.get('intentos', 1)}: {e} |")
            guardar_estado(estado, f"Error: {item['id']}")
            log(f"Error con {nombre(item)}: {e}")
            resumen(f"- ❌ Error: {nombre(item)}: {e}")
    if not hechas and not errores:
        prox = next((i for i in items if estado.get(i["id"], {}).get("estado") not in ("publicada", "vencida", "descartada")
                     and i["cuando"] > t), None)
        log("Nada para publicar ahora." + (f" Próxima: {nombre(prox)}." if prox else ""))
    return errores


def correr_prueba(ses, cuenta, items, estado):
    ig = cuenta.get("user_id") or cuenta.get("id") or "me"
    resumen("## Prueba del robot de publicaciones\n")
    resumen(f"- ✅ La clave funciona. Cuenta: **@{cuenta.get('username', '?')}** (tipo: {cuenta.get('account_type', '?')})")
    if str(cuenta.get("account_type", "")).upper() not in ("BUSINESS",):
        resumen("- ⚠️ La cuenta no figura como **Empresa**: los posts y reels salen igual, pero las historias no. "
                "Cambiala en Instagram › Configuración › Tipo de cuenta y herramientas.")
    try:
        lim = ses.get(f"{ig}/content_publishing_limit", fields="quota_usage,config")
        d = (lim.get("data") or [{}])[0]
        resumen(f"- ✅ Permiso para publicar: sí (usadas hoy {d.get('quota_usage', 0)} de {(d.get('config') or {}).get('quota_total', '?')})")
    except ErrorAPI as e:
        resumen(f"- ❌ No hay permiso para publicar: {e}. Revisá que la app tenga instagram_business_content_publish.")
    t = ahora()
    pendientes = [i for i in items if estado.get(i["id"], {}).get("estado") not in ("publicada", "vencida", "descartada")
                  and t - i["cuando"] <= VENTANA[i["tipo"]]]
    rutas = sorted({a for i in pendientes for a in i["archivos"]})
    malos = []
    for a in rutas:
        if not (RAIZ / a).exists():
            malos.append(f"{a} (no está en el repositorio)")
            continue
        ok, det = verificar_url(url_archivo(a))
        if not ok:
            malos.append(f"{a} ({det})")
    resumen(f"- {'✅' if not malos else '❌'} Archivos de las próximas publicaciones: {len(rutas) - len(malos)} de {len(rutas)} accesibles")
    for m in malos[:20]:
        resumen(f"  - {m}")
    if pendientes:
        prox = pendientes[0]
        try:
            c = crear_contenedor(ses, ig, dict(prox, tipo=prox["tipo"]))
            resumen(f"- ✅ Instagram aceptó la próxima publicación ({nombre(prox)}) y la dejó lista, **sin publicarla** (contenedor {c}).")
        except ErrorAPI as e:
            resumen(f"- ❌ Instagram rechazó la próxima publicación ({nombre(prox)}): {e}")
        resumen(f"\nPróximas en el calendario: {len(pendientes)}. La primera: {nombre(prox)}.")
    else:
        resumen("\nNo hay publicaciones pendientes en el calendario.")
    return 0


def main():
    if not os.environ.get("IG_TOKEN", "").strip():
        log("Todavía no está cargado el secreto IG_TOKEN: no se publica nada.")
        resumen("Falta cargar el secreto **IG_TOKEN** en Settings › Secrets and variables › Actions.")
        escribir_resumen()
        return 0
    items, problemas = leer_calendario()
    for p in problemas:
        log(f"Calendario: {p}")
        resumen(f"- ⚠️ Calendario: {p}")
    estado = leer_estado()
    try:
        ses, cuenta = obtener_sesion()
    except ErrorAPI as e:
        log(f"La clave de acceso no funciona: {e}")
        resumen(f"## ❌ La clave de acceso no funciona\n\n{e}\n\nGenerá una nueva en Meta for Developers y "
                f"reemplazá el secreto IG_TOKEN.")
        escribir_resumen()
        return 1
    log(f"Cuenta: @{cuenta.get('username', '?')} ({cuenta.get('account_type', '?')}). Modo: {MODO}.")
    if MODO == "prueba":
        codigo = correr_prueba(ses, cuenta, items, estado)
    else:
        codigo = correr_publicar(ses, cuenta, items, estado)
    escribir_resumen()
    return 1 if codigo else 0


if __name__ == "__main__":
    sys.exit(main())
