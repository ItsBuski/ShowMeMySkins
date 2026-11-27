"""Overlay de skins para la selección de campeón de League of Legends.

Lee la LCU API (la API local que expone el propio cliente) y, cuando haces clic
en un campeón en la selección (sin bloquearlo), muestra qué skins tienes de él.
No modifica ni inyecta nada en el cliente: solo lee datos y pinta una ventana aparte.

Uso:
    python overlay.py          # modo normal (espera a la selección de campeón)
    python overlay.py --demo   # datos inventados, para ver la ventana sin el cliente
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import psutil
import requests
import urllib3
import websocket
from PySide6.QtCore import (
    Property, QBuffer, QByteArray, QEasingCurve, QIODevice, QLocale, QObject, QPoint, QPointF,
    QPropertyAnimation, QRect, QRectF, QSequentialAnimationGroup, Qt, QTimer, QUrl, Signal,
)
from PySide6.QtGui import (
    QAction, QColor, QCursor, QDesktopServices, QFont, QFontMetrics, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QProgressBar,
    QPushButton,
    QScrollArea, QSystemTrayIcon, QVBoxLayout, QWidget,
)

import i18n
from i18n import t

urllib3.disable_warnings()  # el cliente usa un certificado autofirmado

EVENT = "OnJsonApiEvent_lol-champ-select_v1_session"
PHASE_EVENT = "OnJsonApiEvent_lol-gameflow_v1_gameflow-phase"
APP_NAME = "ShowMeMySkins"
APP_VERSION = "1.3.0"
AUTHOR = "ItsBuski"
DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
CONFIG = DATA_DIR / "config.json"

# Aviso legal obligatorio de Riot (General Policies → Core Policies), visible para el jugador.
LEGAL_EN = (f"{APP_NAME} isn't endorsed by Riot Games and doesn't reflect the views or opinions "
            "of Riot Games or anyone officially involved in producing or managing Riot Games "
            "properties. Riot Games, and all associated properties are trademarks or registered "
            "trademarks of Riot Games, Inc.")
DEFAULT_LOCKFILES = [Path(r"C:\Riot Games\League of Legends\lockfile")]


# ----------------------------------------------------------------------------- config
# ----------------------------------------------------------------------------- actualizaciones
GITHUB_REPO = "ItsBuski/ShowMeMySkins"
RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
HTTP_HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": f"{APP_NAME}/{APP_VERSION}"}
UPDATE_DIR = Path(tempfile.gettempdir()) / f"{APP_NAME}_update"   # solo se usa/borra esta carpeta


def parse_version(text: str) -> tuple[int, int, int]:
    nums = [int(n) for n in re.findall(r"\d+", text)[:3]]
    return tuple(nums + [0] * (3 - len(nums)))  # type: ignore[return-value]


def current_version() -> str:
    # SMMS_PRETEND_VERSION solo sirve para probar el actualizador fingiendo una versión antigua.
    return os.environ.get("SMMS_PRETEND_VERSION") or APP_VERSION


def safe_extract(zip_path: Path, dest: Path) -> None:
    """Descomprime aceptando rutas con / o con \\ y sin dejar salir nada de dest."""
    dest = dest.resolve()
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            target = (dest / name).resolve()
            if target != dest and dest not in target.parents:
                raise OSError(f"ruta no válida en el zip: {name}")
            if name.endswith("/"):
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)


class UpdateChecker(QObject):
    """Mira en GitHub si hay versión nueva y la descarga verificando su SHA-256."""
    found = Signal(dict)        # info de la versión nueva
    up_to_date = Signal(str)    # solo en comprobaciones manuales
    check_failed = Signal()     # solo en comprobaciones manuales
    progress = Signal(int)      # 0-100
    downloaded = Signal(str)    # carpeta con la versión nueva ya descomprimida
    download_failed = Signal()

    def check(self, manual: bool = False) -> None:
        threading.Thread(target=self._check, args=(manual,), daemon=True).start()

    def _check(self, manual: bool) -> None:
        try:
            r = requests.get(RELEASES_API, headers=HTTP_HEADERS, timeout=10)
            r.raise_for_status()
            data = r.json()
            tag = data["tag_name"]
            asset = next(a for a in data.get("assets", []) if a["name"].endswith("-win64.zip"))
            if parse_version(tag) > parse_version(current_version()):
                self.found.emit({
                    "version": tag.lstrip("vV"),
                    "url": asset["browser_download_url"],
                    "size": int(asset.get("size") or 0),
                    "digest": asset.get("digest") or "",
                    "page": data.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases",
                    "manual": manual,
                })
            elif manual:
                self.up_to_date.emit(current_version())
        except Exception:
            if manual:
                self.check_failed.emit()

    def download(self, info: dict) -> None:
        threading.Thread(target=self._download, args=(info,), daemon=True).start()

    def _download(self, info: dict) -> None:
        try:
            base = UPDATE_DIR
            shutil.rmtree(base, ignore_errors=True)
            base.mkdir(parents=True)
            zip_path, sha, done = base / "update.zip", hashlib.sha256(), 0
            with requests.get(info["url"], headers={"User-Agent": HTTP_HEADERS["User-Agent"]},
                              stream=True, timeout=30) as r:
                r.raise_for_status()
                with open(zip_path, "wb") as f:
                    for chunk in r.iter_content(256 * 1024):
                        f.write(chunk)
                        sha.update(chunk)
                        done += len(chunk)
                        if info["size"]:
                            self.progress.emit(min(100, done * 100 // info["size"]))
            if info["size"] and done != info["size"]:
                raise OSError("descarga incompleta")
            digest = info["digest"]
            if digest.startswith("sha256:") and sha.hexdigest() != digest.split(":", 1)[1].lower():
                raise OSError("la huella SHA-256 no coincide")
            safe_extract(zip_path, base / "new")
            exe = next((base / "new").rglob(f"{APP_NAME}.exe"))
            if not (exe.parent / "_internal").is_dir():
                raise OSError("paquete incompleto")
            self.downloaded.emit(str(exe.parent))
        except Exception:
            self.download_failed.emit()


def launch_installer(new_dir: str) -> bool:
    """Deja preparado un script que espera a que se cierre la app, copia la versión nueva
    encima de la actual y la vuelve a abrir. Solo en el .exe compilado."""
    if not getattr(sys, "frozen", False):
        return False
    app_dir = Path(sys.executable).parent
    try:                                    # ¿se puede escribir en la carpeta del programa?
        probe = app_dir / ".smms_write_test"
        probe.write_text("x")
        probe.unlink()
    except OSError:
        return False
    pid, exe = os.getpid(), app_dir / f"{APP_NAME}.exe"
    bat = Path(tempfile.gettempdir()) / f"{APP_NAME}_update.bat"
    bat.write_text(
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        ":wait\r\n"
        f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul && '
        "(ping -n 2 127.0.0.1 >nul & goto wait)\r\n"
        # /E copia y sobrescribe sin borrar nada de la carpeta del usuario
        f'robocopy "{new_dir}" "{app_dir}" /E /R:10 /W:1 /NFL /NDL /NJH /NJS /NP >nul\r\n'
        "if errorlevel 8 goto fail\r\n"
        f'start "" "{exe}" --updated\r\n'
        "goto end\r\n"
        ":fail\r\n"
        f'start "" "{exe}" --update-failed\r\n'
        ":end\r\n"
        f'rmdir /s /q "{UPDATE_DIR}" 2>nul\r\n'
        '(goto) 2>nul & del "%~f0"\r\n',
        encoding="utf-8")
    subprocess.Popen(["cmd.exe", "/c", str(bat)], creationflags=subprocess.CREATE_NO_WINDOW,
                     close_fds=True)
    return True


# ----------------------------------------------------------------------------- inicio con Windows
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_command() -> str:
    """Comando que Windows ejecuta al iniciar sesión (exe compilado o script en desarrollo)."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --autostart'
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pyw if pyw.exists() else sys.executable}" "{Path(__file__).resolve()}" --autostart'


def autostart_enabled() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, APP_NAME)
        return True
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    """Activa/desactiva el inicio con Windows (solo para este usuario, sin permisos de admin)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
    except OSError:
        pass


def load_config() -> dict:
    old_appdata = DATA_DIR.parent / "SkinPeek" / "config.json"          # nombre anterior
    for path in (CONFIG, old_appdata, Path(__file__).with_name("config.json")):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
    return {}


def save_config(cfg: dict) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except Exception:
        pass


# ----------------------------------------------------------------------------- LCU
def _parse_lockfile(path: Path) -> tuple[int, str] | None:
    try:
        _name, _pid, port, password, _proto = path.read_text().strip().split(":")
        return int(port), password
    except Exception:
        return None


def find_credentials() -> tuple[int, str] | None:
    """Puerto y contraseña de la LCU API: primero por la línea de comandos del
    proceso LeagueClientUx, y si no se puede, por el archivo lockfile."""
    lockfiles = list(DEFAULT_LOCKFILES)
    for proc in psutil.process_iter(["name"]):
        if proc.info["name"] != "LeagueClientUx.exe":
            continue
        port = token = None
        try:
            for arg in proc.cmdline():
                if arg.startswith("--app-port="):
                    port = arg.split("=", 1)[1]
                elif arg.startswith("--remoting-auth-token="):
                    token = arg.split("=", 1)[1]
            lockfiles.insert(0, Path(proc.exe()).parent / "lockfile")
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            pass
        if port and token:
            return int(port), token
    for lock in lockfiles:
        if lock.exists() and (creds := _parse_lockfile(lock)):
            return creds
    return None


class Lcu:
    def __init__(self, port: int, token: str):
        self.port, self.token = port, token
        self.base = f"https://127.0.0.1:{port}"
        self.http = requests.Session()
        self.http.auth = ("riot", token)
        self.http.verify = False

    def get(self, path: str):
        r = self.http.get(self.base + path, timeout=5)
        r.raise_for_status()
        return r.json()

    def raw(self, path: str) -> bytes | None:
        try:
            r = self.http.get(self.base + path, timeout=5)
            return r.content if r.ok else None
        except requests.RequestException:
            return None


LOCKED = -1   # estado: el jugador ya ha bloqueado su campeón


def has_locked_in(session: dict) -> bool:
    """True si el jugador local ya ha hecho lock in de su campeón."""
    me = session.get("localPlayerCellId")
    return any(a.get("actorCellId") == me and a.get("type") == "pick" and a.get("completed")
               for group in session.get("actions", []) for a in group)


def current_champion(session: dict) -> int:
    """Campeón que el jugador local tiene seleccionado (clicado) o bloqueado."""
    me = session.get("localPlayerCellId")
    for group in session.get("actions", []):
        for action in group:
            if (action.get("actorCellId") == me and action.get("type") == "pick"
                    and action.get("isInProgress") and action.get("championId")):
                return action["championId"]
    for member in session.get("myTeam", []):
        if member.get("cellId") == me:
            return member.get("championId") or member.get("championPickIntent") or 0
    return 0


# ----------------------------------------------------------------------------- worker
class Bridge(QObject):
    status = Signal(str)                 # clave de texto (i18n) para la bandeja
    locale = Signal(str)                 # idioma del cliente, p. ej. "es_ES"
    waiting = Signal()                   # en selección, sin campeón clicado
    champion = Signal(int, str, list)    # generación, nombre, skins
    hidden = Signal()                    # fuera de la selección de campeón


class LcuWorker(threading.Thread):
    def __init__(self, bridge: Bridge, loader=None):
        super().__init__(daemon=True)
        self.bridge = bridge
        self.loader = loader
        self.lcu: Lcu | None = None
        self.summoner_id = 0
        self.current = None
        self.generation = 0
        self.cache: dict[int, tuple[str, list]] = {}

    def run(self) -> None:
        while True:
            creds = find_credentials()
            if not creds:
                self.bridge.status.emit("st_waiting")
                time.sleep(3)
                continue
            lcu = Lcu(*creds)
            try:
                self.summoner_id = lcu.get("/lol-summoner/v1/current-summoner")["summonerId"]
            except Exception:
                self.bridge.status.emit("st_starting")
                time.sleep(3)
                continue
            self.lcu, self.cache, self.current = lcu, {}, None
            if self.loader is not None:
                self.loader.lcu = lcu
            try:
                self.bridge.locale.emit(lcu.get("/riotclient/region-locale").get("locale", ""))
            except Exception:
                pass
            self.bridge.status.emit("st_connected")
            try:
                self.on_session(lcu.get("/lol-champ-select/v1/session"))
            except Exception:
                self.on_session(None)
            self.listen(lcu)
            self.on_session(None)
            time.sleep(2)

    def listen(self, lcu: Lcu) -> None:
        auth = base64.b64encode(f"riot:{lcu.token}".encode()).decode()
        ws = websocket.WebSocket(sslopt={"cert_reqs": ssl.CERT_NONE})
        try:
            ws.connect(f"wss://127.0.0.1:{lcu.port}/",
                       header=[f"Authorization: Basic {auth}"], suppress_origin=True)
            ws.send(json.dumps([5, EVENT]))
            ws.send(json.dumps([5, PHASE_EVENT]))
            ws.settimeout(2)
            while True:
                try:
                    msg = ws.recv()
                except websocket.WebSocketTimeoutException:
                    self.check_phase(lcu)   # red de seguridad por si se pierde algún evento
                    continue
                if not msg:
                    continue
                data = json.loads(msg)
                if len(data) != 3 or data[0] != 8:
                    continue
                payload = data[2]
                if data[1] == EVENT:
                    self.on_session(None if payload.get("eventType") == "Delete"
                                    else payload.get("data"))
                elif data[1] == PHASE_EVENT and payload.get("data") != "ChampSelect":
                    self.on_session(None)
        except Exception:
            self.bridge.status.emit("st_lost")
        finally:
            try:
                ws.close()
            except Exception:
                pass

    def check_phase(self, lcu: Lcu) -> None:
        if self.current is None:
            return
        try:
            phase = lcu.get("/lol-gameflow/v1/gameflow-phase")
        except Exception:
            phase = None
        if phase != "ChampSelect":
            self.on_session(None)

    def on_session(self, session: dict | None) -> None:
        if not session:
            if self.current is not None:
                self.current = None
                self.bridge.hidden.emit()
            return
        if self.current == LOCKED:
            return                      # ya bloqueado: no se vuelve a abrir hasta la próxima selección
        if has_locked_in(session):
            self.current = LOCKED
            self.generation += 1
            self.bridge.hidden.emit()
            return
        champ = current_champion(session)
        if champ == self.current:
            return
        self.current = champ
        self.generation += 1
        if not champ:
            self.bridge.waiting.emit()
            return
        threading.Thread(target=self.load, args=(champ, self.generation), daemon=True).start()

    def load(self, champ: int, gen: int) -> None:
        if champ in self.cache:
            name, skins = self.cache[champ]
        else:
            lcu = self.lcu
            try:
                data = lcu.get(f"/lol-champions/v1/inventories/{self.summoner_id}/champions/{champ}")
            except Exception:
                return
            skins = []
            for s in data.get("skins", []):
                if s.get("isBase"):
                    continue
                chromas = s.get("chromas") or []
                skins.append({
                    "name": s.get("name", "?"),
                    "owned": bool(s.get("ownership", {}).get("owned")),
                    "chromas_owned": sum(1 for c in chromas if c.get("ownership", {}).get("owned")),
                    "chromas_total": len(chromas),
                    "image": lcu.raw(s["tilePath"]) if s.get("tilePath") else None,
                    "splash": s.get("splashPath"),
                    "model": s.get("chromaPath"),   # render del modelo (solo skins con cromas)
                    "chromas": [{
                        "name": c.get("name", ""),
                        "owned": bool(c.get("ownership", {}).get("owned")),
                        "colors": c.get("colors") or [],
                        "path": c.get("chromaPath"),
                    } for c in chromas],
                })
            name = data.get("name", "?")
            self.cache[champ] = (name, skins)
        if gen == self.generation:
            self.bridge.champion.emit(gen, name, skins)


# ----------------------------------------------------------------------------- UI
TILE = 100            # lado de cada miniatura (px)
CELL_TEXT = 54        # alto reservado bajo la miniatura (nombre + cromas)
COLUMNS = 4
GAP = 10
GOLD = QColor("#c8aa6e")
GOLD_DARK = QColor("#463714")
TEXT = QColor("#f0e6d2")
TEXT_DIM = QColor("#a09b8c")
TEAL = QColor("#0ac8b9")
PANEL_BG = QColor(9, 12, 17, 242)


def ui_font(px: float, weight=QFont.DemiBold) -> QFont:
    f = QFont("Segoe UI")
    f.setPixelSize(int(px))
    f.setWeight(weight)
    f.setHintingPreference(QFont.PreferFullHinting)
    return f


def draw_text(p: QPainter, rect: QRectF, flags, text: str, color: QColor, font: QFont) -> None:
    """Texto con sombra negra para que se lea sobre cualquier fondo."""
    p.setFont(font)
    p.setPen(QColor(0, 0, 0, 210))
    p.drawText(rect.translated(0, 1.5), flags, text)
    p.setPen(color)
    p.drawText(rect, flags, text)


def draw_cover(p: QPainter, img, rect: QRectF) -> None:
    """Dibuja img (QPixmap/QImage) llenando rect y recortando lo que sobre, centrado."""
    iw, ih = img.width(), img.height()
    if not iw or not ih:
        return
    scale = max(rect.width() / iw, rect.height() / ih)
    sw, sh = rect.width() / scale, rect.height() / scale
    src = QRectF((iw - sw) / 2, (ih - sh) / 2, sw, sh)
    if isinstance(img, QPixmap):
        p.drawPixmap(rect, img, src)
    else:
        p.drawImage(rect, img, src)


def draw_contain(p: QPainter, img: QPixmap, rect: QRectF) -> None:
    scale = min(rect.width() / img.width(), rect.height() / img.height())
    w, h = img.width() * scale, img.height() * scale
    p.drawPixmap(QRectF(rect.center().x() - w / 2, rect.center().y() - h / 2, w, h),
                 img, QRectF(img.rect()))


def draw_lock(p: QPainter, c: QPointF, r: float = 10) -> None:
    """Candado pequeño dentro de un círculo oscuro, centrado en c."""
    p.save()
    p.setPen(QPen(QColor(120, 90, 40), 1.2))
    p.setBrush(QColor(8, 10, 14, 225))
    p.drawEllipse(c, r, r)
    s = r / 10
    p.setPen(QPen(TEXT, 1.7 * s, Qt.SolidLine, Qt.RoundCap))
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(c.x() - 3.3 * s, c.y() - 6.2 * s, 6.6 * s, 7.4 * s), 0, 180 * 16)
    p.drawLine(QPointF(c.x() - 3.3 * s, c.y() - 2.5 * s), QPointF(c.x() - 3.3 * s, c.y() - 1 * s))
    p.drawLine(QPointF(c.x() + 3.3 * s, c.y() - 2.5 * s), QPointF(c.x() + 3.3 * s, c.y() - 1 * s))
    p.setPen(Qt.NoPen)
    p.setBrush(TEXT)
    p.drawRoundedRect(QRectF(c.x() - 5 * s, c.y() - 1.2 * s, 10 * s, 7.6 * s), 1.6 * s, 1.6 * s)
    p.setBrush(QColor(8, 10, 14))
    p.drawEllipse(QPointF(c.x(), c.y() + 2.4 * s), 1.2 * s, 1.2 * s)
    p.restore()


def lerp_color(a: QColor, b: QColor, t: float) -> QColor:
    return QColor(int(a.red() + (b.red() - a.red()) * t),
                  int(a.green() + (b.green() - a.green()) * t),
                  int(a.blue() + (b.blue() - a.blue()) * t))


class WindowFader(QObject):
    """Fundido de opacidad de una ventana con una sola animación reutilizable
    (las animaciones que se autodestruyen no se pueden parar luego con seguridad)."""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.window = window
        self.hiding = False
        self.anim = QPropertyAnimation(window, b"windowOpacity", self)
        self.anim.finished.connect(self._finished)

    def fade_in(self, ms: int = 220) -> None:
        self.hiding = False
        self._run(1.0, ms, QEasingCurve.OutCubic)

    def fade_out(self, ms: int = 160) -> None:
        self.hiding = True
        self._run(0.0, ms, QEasingCurve.InCubic)

    def _run(self, end: float, ms: int, curve) -> None:
        self.anim.stop()
        self.anim.setDuration(ms)
        self.anim.setEasingCurve(curve)
        self.anim.setStartValue(self.window.windowOpacity())
        self.anim.setEndValue(end)
        self.anim.start()

    def _finished(self) -> None:
        if self.hiding:
            self.window.hide()
            self.hiding = False
            if hasattr(self.window, "on_hidden"):
                self.window.on_hidden()


def animate(target, prop: bytes, end, ms: int, curve=QEasingCurve.OutCubic, start=None):
    anim = QPropertyAnimation(target, prop, target)
    anim.setDuration(ms)
    anim.setEasingCurve(curve)
    if start is not None:
        anim.setStartValue(start)
    anim.setEndValue(end)
    anim.start(QPropertyAnimation.DeleteWhenStopped)
    return anim


class ImageLoader(QObject):
    """Descarga imágenes de la LCU en segundo plano y las guarda en caché."""
    ready = Signal(str)
    _raw = Signal(str, bytes)

    def __init__(self):
        super().__init__()
        self.lcu: Lcu | None = None
        self.cache: dict[str, QPixmap] = {}
        self.pending: set[str] = set()
        self._raw.connect(self._store)

    def get(self, path: str | None) -> QPixmap | None:
        if not path:
            return None
        if path in self.cache:
            return self.cache[path]
        if path not in self.pending and self.lcu is not None:
            self.pending.add(path)
            lcu = self.lcu
            threading.Thread(target=lambda: self._raw.emit(path, lcu.raw(path) or b""),
                             daemon=True).start()
        return None

    def _store(self, path: str, data: bytes) -> None:
        self.pending.discard(path)
        pm = QPixmap()
        if data and pm.loadFromData(data):
            self.cache[path] = pm
            self.ready.emit(path)


# --- miniatura de skin -------------------------------------------------------
class Tile(QWidget):
    hovered = Signal(object)
    unhovered = Signal(object)

    def __init__(self, skin: dict, parent=None):
        super().__init__(parent)
        self.skin = skin
        self.setFixedSize(TILE, TILE + CELL_TEXT)
        self.setAttribute(Qt.WA_Hover)
        self._zoom, self._glow, self._reveal = 1.0, 0.0, 0.0

        img = QImage()
        if not skin.get("image") or not img.loadFromData(skin["image"]):
            img = QImage(TILE, TILE, QImage.Format_RGB32)
            img.fill(QColor("#1e2328"))
        big = int(TILE * 1.3)
        img = img.scaled(big, big, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        skin["_qimg"] = img  # la usa la preview como imagen provisional
        self._img = img if skin["owned"] else img.convertToFormat(QImage.Format_Grayscale8)

    # propiedades animables
    def _get_zoom(self): return self._zoom
    def _set_zoom(self, v): self._zoom = v; self.update()
    def _get_glow(self): return self._glow
    def _set_glow(self, v): self._glow = v; self.update()
    def _get_reveal(self): return self._reveal
    def _set_reveal(self, v): self._reveal = v; self.update()
    zoom = Property(float, _get_zoom, _set_zoom)
    glow = Property(float, _get_glow, _set_glow)
    reveal = Property(float, _get_reveal, _set_reveal)

    def play_reveal(self, delay_ms: int) -> None:
        group = QSequentialAnimationGroup(self)
        group.addPause(delay_ms)
        a = QPropertyAnimation(self, b"reveal", group)
        a.setDuration(320)
        a.setStartValue(0.0)
        a.setEndValue(1.0)
        a.setEasingCurve(QEasingCurve.OutCubic)
        group.addAnimation(a)
        group.start(QSequentialAnimationGroup.DeleteWhenStopped)

    def enterEvent(self, e):
        animate(self, b"zoom", 1.14, 260)
        animate(self, b"glow", 1.0, 180)
        self.hovered.emit(self)

    def leaveEvent(self, e):
        animate(self, b"zoom", 1.0, 320)
        animate(self, b"glow", 0.0, 260)
        self.unhovered.emit(self)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform
                         | QPainter.TextAntialiasing)
        r = self._reveal
        p.setOpacity(r)
        p.translate(0, (1 - r) * 12)
        owned, g = self.skin["owned"], self._glow

        box = QRectF(1, 1, TILE - 2, TILE - 2)
        clip = QPainterPath()
        clip.addRoundedRect(box, 7, 7)
        p.save()
        p.setClipPath(clip)
        if not owned:
            p.setOpacity(r * (0.42 + 0.4 * g))
        size = TILE * self._zoom
        draw_cover(p, self._img, QRectF((TILE - size) / 2, (TILE - size) / 2, size, size))
        p.restore()

        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(lerp_color(GOLD_DARK, GOLD, g) if owned else QColor(60, 60, 60),
                      1.2 + 1.3 * g))
        p.drawRoundedRect(box, 7, 7)

        name_color = TEXT if owned else lerp_color(QColor("#7e7b74"), TEXT, g * 0.6)
        draw_text(p, QRectF(0, TILE + 5, TILE, 34), Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop,
                  self.skin["name"], name_color, ui_font(12.5))
        if self.skin["chromas_total"]:
            font = ui_font(11.5, QFont.Bold)
            text = QFontMetrics(font).elidedText(
                t("chromas", owned=self.skin["chromas_owned"], total=self.skin["chromas_total"]),
                Qt.ElideRight, TILE)
            draw_text(p, QRectF(0, TILE + 39, TILE, 16), Qt.AlignLeft | Qt.AlignTop,
                      text, TEAL, font)


# --- panel grande de preview ---------------------------------------------------
class Preview(QWidget):
    W = 540
    PAD = 14
    MODEL_COLS = 5
    MODEL_CELL = 92
    MODEL_TEXT = 18

    def __init__(self, loader: ImageLoader):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.loader = loader
        loader.ready.connect(self._on_ready)
        self.skin: dict | None = None
        self._old: QPixmap | None = None
        self._mix = 1.0
        self._arrived: dict[str, float] = {}
        self.fader = WindowFader(self)

    def _get_mix(self): return self._mix
    def _set_mix(self, v): self._mix = v; self.update()
    mix = Property(float, _get_mix, _set_mix)

    # --- geometría
    @property
    def splash_h(self) -> int:
        return int((self.W - 2 * self.PAD) * 9 / 16)

    def _models(self, skin: dict) -> list[tuple[str | None, bool, list]]:
        if not skin.get("model"):
            return []
        items = [(skin["model"], skin["owned"], [])]
        items += [(c["path"], c["owned"], c["colors"]) for c in skin.get("chromas", []) if c["path"]]
        return items

    def _height_for(self, skin: dict) -> int:
        n = len(self._models(skin))
        if not n:   # sin render del modelo: solo el splash
            return self.PAD + self.splash_h + self.PAD
        rows = (n + self.MODEL_COLS - 1) // self.MODEL_COLS
        body = rows * (self.MODEL_CELL + self.MODEL_TEXT + 8)
        return self.PAD + self.splash_h + 14 + 22 + body + self.PAD

    # --- mostrar / ocultar
    def show_skin(self, skin: dict, anchor: QRect) -> None:
        if skin is self.skin and self.isVisible() and not self._hiding:
            return
        self.loader.get(skin.get("splash"))
        for path, _, _ in self._models(skin):
            self.loader.get(path)

        was_visible = self.isVisible() and not self._hiding and self.skin is not None
        if was_visible:
            dpr = self.devicePixelRatioF()
            snap = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
            snap.setDevicePixelRatio(dpr)
            snap.fill(Qt.transparent)
            sp = QPainter(snap)
            sp.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            self._paint_content(sp, self.skin)
            sp.end()
            self._old = snap
            animate(self, b"mix", 1.0, 200, start=0.0)
        else:
            self._old, self._mix = None, 1.0

        self.skin = skin
        h = self._height_for(skin)
        screen = QApplication.screenAt(anchor.center()) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        x = anchor.left() - self.W - 12
        from_dx = 14
        if x < area.left():
            x, from_dx = anchor.right() + 12, -14
        y = max(area.top(), min(anchor.top(), area.bottom() - h))
        self.setFixedSize(self.W, h)

        if not was_visible:
            if not self.isVisible():
                self.setWindowOpacity(0.0)
                self.move(x + from_dx, y)
                self.show()
            self.fader.fade_in(180)
            animate(self, b"pos", QPoint(x, y), 240)
        else:
            self.move(x, y)
        self.update()

    @property
    def _hiding(self) -> bool:
        return self.fader.hiding

    def hide_soft(self) -> None:
        if not self.isVisible() or self._hiding:
            return
        self.fader.fade_out(150)

    def on_hidden(self) -> None:
        self.skin = None
        self._old = None

    def _on_ready(self, path: str) -> None:
        self._arrived[path] = time.monotonic()
        if self.skin and (path == self.skin.get("splash")
                          or any(path == m[0] for m in self._models(self.skin))):
            self.update()

    def _alpha(self, path: str) -> float:
        """Fundido de 250 ms para las imágenes que acaban de llegar."""
        t = self._arrived.get(path)
        if t is None:
            return 1.0
        a = (time.monotonic() - t) / 0.25
        if a < 1:
            QTimer.singleShot(16, self.update)
        return min(1.0, a)

    # --- dibujo
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform
                         | QPainter.TextAntialiasing)
        p.setPen(QPen(QColor("#785a28"), 1.2))
        p.setBrush(PANEL_BG)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        if self.skin is None:
            return
        if self._old is not None and self._mix < 1:
            p.setOpacity(1 - self._mix)
            p.drawPixmap(0, 0, self._old)
        p.setOpacity(self._mix)
        self._paint_content(p, self.skin)

    def _paint_content(self, p: QPainter, skin: dict) -> None:
        base_opacity = p.opacity()
        pad, w = self.PAD, self.W - 2 * self.PAD
        rect = QRectF(pad, pad, w, self.splash_h)
        clip = QPainterPath()
        clip.addRoundedRect(rect, 9, 9)
        p.save()
        p.setClipPath(clip)
        if skin.get("_qimg") is not None:
            draw_cover(p, skin["_qimg"], rect)          # provisional (miniatura ampliada)
        splash = self.loader.cache.get(skin.get("splash") or "")
        if splash:
            p.setOpacity(base_opacity * self._alpha(skin["splash"]))
            draw_cover(p, splash, rect)
            p.setOpacity(base_opacity)
        grad = QLinearGradient(0, rect.bottom() - 110, 0, rect.bottom())
        grad.setColorAt(0, QColor(0, 0, 0, 0))
        grad.setColorAt(1, QColor(0, 0, 0, 215))
        p.fillRect(QRectF(rect.left(), rect.bottom() - 110, rect.width(), 110), grad)
        p.restore()
        p.setPen(QPen(GOLD_DARK, 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect, 9, 9)

        draw_text(p, QRectF(rect.left() + 14, rect.bottom() - 62, rect.width() - 28, 30),
                  Qt.AlignLeft | Qt.AlignVCenter, skin["name"], QColor("#ffffff"),
                  ui_font(22, QFont.Bold))
        info = t("owned_yes") if skin["owned"] else t("owned_no")
        if skin.get("chromas_total"):
            info += "   ·   " + t("chromas", owned=skin["chromas_owned"], total=skin["chromas_total"])
        draw_text(p, QRectF(rect.left() + 14, rect.bottom() - 32, rect.width() - 28, 22),
                  Qt.AlignLeft | Qt.AlignVCenter, info, GOLD if skin["owned"] else TEXT_DIM,
                  ui_font(14))

        models = self._models(skin)
        if not models:
            return
        y = rect.bottom() + 14
        draw_text(p, QRectF(pad, y, w, 20), Qt.AlignLeft | Qt.AlignVCenter,
                  t("model"), TEXT_DIM, ui_font(12, QFont.Bold))
        y += 22
        cell, gap = self.MODEL_CELL, (w - self.MODEL_COLS * self.MODEL_CELL) / (self.MODEL_COLS - 1)
        for i, (path, owned, colors) in enumerate(models):
            cx = pad + (i % self.MODEL_COLS) * (cell + gap)
            cy = y + (i // self.MODEL_COLS) * (cell + self.MODEL_TEXT + 8)
            box = QRectF(cx, cy, cell, cell)
            p.setPen(QPen(GOLD if owned else QColor(55, 55, 55), 1.6 if owned else 1))
            p.setBrush(QColor("#1a1f26"))
            p.drawRoundedRect(box, 8, 8)
            pm = self.loader.cache.get(path or "")
            if pm:
                p.setOpacity(base_opacity * self._alpha(path) * (1.0 if owned else 0.6))
                draw_contain(p, pm, box.adjusted(4, 4, -4, -4))
                p.setOpacity(base_opacity)
            if not owned:
                draw_lock(p, QPointF(box.right() - 13, box.bottom() - 13))
            if i == 0:
                label_rect = QRectF(cx, cy + cell + 2, cell, self.MODEL_TEXT)
                draw_text(p, label_rect, Qt.AlignCenter, t("base"), TEXT if owned else TEXT_DIM,
                          ui_font(11.5))
            else:
                n = max(1, len(colors))
                for k, col in enumerate(colors or ["#555555"]):
                    dx = cx + cell / 2 + (k - (n - 1) / 2) * 14
                    p.setPen(QPen(QColor(0, 0, 0, 180), 1))
                    p.setBrush(QColor(col))
                    if not owned:
                        p.setOpacity(base_opacity * 0.45)
                    p.drawEllipse(QPointF(dx, cy + cell + 10), 5, 5)
                    p.setOpacity(base_opacity)


# --- ventana principal ---------------------------------------------------------
STYLE = """
#panel { background: rgba(9, 12, 17, 242); border: 1px solid #785a28; border-radius: 12px; }
QLabel { color: #f0e6d2; font-family: 'Segoe UI'; }
#title { font-size: 19px; font-weight: 700; color: #c8aa6e; }
#count { font-size: 14px; font-weight: 600; color: #cdbe91; }
#hint  { font-size: 15px; font-weight: 600; color: #cdbe91; padding: 20px 6px; }
QCheckBox { color: #cdbe91; font-family: 'Segoe UI'; font-size: 13px; font-weight: 600; spacing: 8px; }
QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid #785a28; border-radius: 3px; background: #1e2328; }
QCheckBox::indicator:checked { background: #c8aa6e; }
QPushButton#close { color: #a09b8c; background: transparent; border: none; font-size: 20px; }
QPushButton#close:hover { color: #f0e6d2; }
#credit { font-size: 12px; font-weight: 700; color: #c8aa6e; }
#legal { font-size: 11px; font-weight: 600; }
QScrollArea, #grid { background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 6px; }
QScrollBar::handle:vertical { background: #785a28; border-radius: 3px; min-height: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
"""


class Overlay(QWidget):
    def __init__(self, cfg: dict, loader: ImageLoader):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.cfg = cfg
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setStyleSheet(STYLE)
        self.generation = -1
        self.last: tuple[str, list] | None = None
        self._drag: QPoint | None = None
        self.fader = WindowFader(self)
        self.preview = Preview(loader)
        self._pending_skin: dict | None = None
        self._enter_timer = QTimer(self, singleShot=True, interval=90)
        self._enter_timer.timeout.connect(self._open_preview)
        self._leave_timer = QTimer(self, singleShot=True, interval=160)
        self._leave_timer.timeout.connect(self.preview.hide_soft)
        # Vigila el cursor: si sale del overlay, la preview se quita sí o sí
        # (Windows no siempre avisa del "leave" si el ratón sale muy rápido).
        self._cursor_timer = QTimer(self, interval=60)
        self._cursor_timer.timeout.connect(self._check_cursor)

        panel = QFrame(objectName="panel")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(panel)

        lay = QVBoxLayout(panel)
        lay.setContentsMargins(14, 10, 12, 12)
        lay.setSpacing(6)
        head = QHBoxLayout()
        self.title = QLabel("Skins", objectName="title")
        self.count = QLabel("", objectName="count")
        close = QPushButton("×", objectName="close", cursor=Qt.PointingHandCursor)
        close.clicked.connect(self.disappear)
        head.addWidget(self.title)
        head.addSpacing(6)
        head.addWidget(self.count)
        head.addStretch()
        head.addWidget(close)
        lay.addLayout(head)

        self.show_all = QCheckBox(cursor=Qt.PointingHandCursor)
        self.show_all.setChecked(cfg.get("show_unowned", False))
        self.show_all.toggled.connect(self._toggle_all)
        lay.addWidget(self.show_all)

        self.grid_host = QWidget(objectName="grid")
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 8, 0, 0)
        self.grid.setSpacing(GAP)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.grid_host)
        self.scroll.verticalScrollBar().valueChanged.connect(lambda _: self.preview.hide_soft())
        lay.addWidget(self.scroll)

        foot = QHBoxLayout()
        foot.setContentsMargins(0, 2, 0, 0)
        self.legal_link = QLabel(objectName="legal", wordWrap=True)
        self.legal_link.setTextInteractionFlags(Qt.LinksAccessibleByMouse)
        self.legal_link.setCursor(Qt.PointingHandCursor)
        credit = QLabel(f"Created by {AUTHOR}", objectName="credit")
        foot.addWidget(self.legal_link, 1)
        foot.addSpacing(8)
        foot.addWidget(credit, 0, Qt.AlignRight | Qt.AlignBottom)
        lay.addLayout(foot)
        self._hint_key: str | None = None
        self.retranslate()

        self.setFixedWidth(COLUMNS * TILE + (COLUMNS - 1) * GAP + 26 + 12)
        self.resize(self.width(), 500)
        if "pos" in cfg:
            self.move(*cfg["pos"])
        else:
            screen = QApplication.primaryScreen().availableGeometry()
            self.move(screen.right() - self.width() - 40, screen.top() + 140)
        self._home = self.pos()

    # --- aparecer / desaparecer con animación
    @property
    def _hiding(self) -> bool:
        return self.fader.hiding

    def appear(self) -> None:
        if self.isVisible() and not self._hiding:
            return
        if not self.isVisible():
            self.setWindowOpacity(0.0)
            self.move(self._home + QPoint(24, 0))
            self.show()
            animate(self, b"pos", self._home, 320)
        self.fader.fade_in(260)

    def disappear(self) -> None:
        self._mouse_out()
        if not self.isVisible() or self._hiding:
            return
        self.fader.fade_out(200)

    # --- contenido
    def _clear(self) -> None:
        self.preview.hide_soft()
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def retranslate(self) -> None:
        """Vuelve a poner todos los textos en el idioma actual."""
        self.show_all.setText(t("show_unowned"))
        self.legal_link.setText(f'<a href="#" style="color:#7e7b74; text-decoration:none;">'
                                f'{t("legal_link")}</a>')
        if self.last:
            self._render()
        elif self._hint_key:
            self.show_hint(self._hint_key, appear=False)
        else:
            self.title.setText(t("title"))
        self.preview.update()

    def show_hint(self, key: str, appear: bool = True) -> None:
        self.last = None
        self._hint_key = key
        self._clear()
        self.grid_host.setMinimumHeight(0)
        self.title.setText(t("title"))
        self.count.setText("")
        self.grid.addWidget(QLabel(t(key), objectName="hint", wordWrap=True), 0, 0, 1, COLUMNS)
        if appear:
            self.appear()

    def show_champion(self, gen: int, name: str, skins: list) -> None:
        if gen < self.generation:
            return
        self.generation = gen
        self.last = (name, skins)
        self._hint_key = None
        self._render()
        self.appear()

    def _render(self) -> None:
        if not self.last:
            return
        name, skins = self.last
        self._clear()
        self.scroll.verticalScrollBar().setValue(0)
        owned = [s for s in skins if s["owned"]]
        self.title.setText(name)
        self.count.setText(t("count", owned=len(owned), total=len(skins)))
        visible = sorted(skins, key=lambda s: not s["owned"]) if self.show_all.isChecked() else owned
        if not visible:
            self.grid_host.setMinimumHeight(0)
            self.grid.addWidget(QLabel(t("no_skins"), objectName="hint",
                                       wordWrap=True), 0, 0, 1, COLUMNS)
            return
        for i, s in enumerate(visible):
            tile = Tile(s)
            tile.hovered.connect(self._tile_hovered)
            tile.unhovered.connect(self._tile_left)
            self.grid.addWidget(tile, i // COLUMNS, i % COLUMNS)
            tile.play_reveal(min(i, 16) * 35)
        rows = (len(visible) + COLUMNS - 1) // COLUMNS
        self.grid_host.setMinimumHeight(8 + rows * (TILE + CELL_TEXT) + (rows - 1) * GAP)

    def _toggle_all(self, checked: bool) -> None:
        self.cfg["show_unowned"] = checked
        save_config(self.cfg)
        self._render()

    # --- hover → preview
    def _check_cursor(self) -> None:
        if self.isVisible() and self.frameGeometry().contains(QCursor.pos()):
            return
        self._mouse_out()

    def _mouse_out(self) -> None:
        self._cursor_timer.stop()
        self._enter_timer.stop()
        self._leave_timer.stop()
        self._pending_skin = None
        self.preview.hide_soft()
        for i in range(self.grid.count()):
            t = self.grid.itemAt(i).widget()
            if isinstance(t, Tile) and (t.glow > 0 or t.zoom > 1):
                animate(t, b"zoom", 1.0, 320)
                animate(t, b"glow", 0.0, 260)

    def leaveEvent(self, e):
        self._mouse_out()

    def _tile_hovered(self, tile: Tile) -> None:
        self._cursor_timer.start()
        self._leave_timer.stop()
        self._pending_skin = tile.skin
        if self.preview.isVisible() and not self.preview._hiding:
            self._open_preview()
        else:
            self._enter_timer.start()

    def _tile_left(self, tile: Tile) -> None:
        self._enter_timer.stop()
        self._leave_timer.start()

    def _open_preview(self) -> None:
        if self._pending_skin is not None:
            self.preview.show_skin(self._pending_skin, self.frameGeometry())

    # --- arrastrar la ventana
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        if self._drag is not None:
            self._drag = None
            self._home = self.pos()
            self.cfg["pos"] = [self.x(), self.y()]
            save_config(self.cfg)


class AboutWindow(QWidget):
    """Acerca de + aviso legal de Riot + privacidad. Se muestra en el primer arranque."""

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet(STYLE + """
            #aboutTitle { font-size: 24px; font-weight: 700; color: #c8aa6e; }
            #aboutSub { font-size: 13px; font-weight: 600; color: #cdbe91; }
            #aboutText { font-size: 12.5px; color: #f0e6d2; }
            #aboutSmall { font-size: 12px; color: #a09b8c; }
            QPushButton#ok { background: #1e2328; color: #cdbe91; border: 1px solid #785a28;
                             border-radius: 6px; padding: 7px 22px; font-size: 13px; font-weight: 700; }
            QPushButton#ok:hover { background: #2a3038; color: #f0e6d2; border-color: #c8aa6e; }
        """)
        self._drag: QPoint | None = None
        panel = QFrame(objectName="panel")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(panel)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(10)

        head = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(draw_app_icon(56))
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(QLabel(APP_NAME, objectName="aboutTitle"))
        self.sub = QLabel(objectName="aboutSub")
        names.addWidget(self.sub)
        head.addWidget(logo)
        head.addSpacing(8)
        head.addLayout(names)
        head.addStretch()
        lay.addLayout(head)

        self.desc = QLabel(objectName="aboutText", wordWrap=True)
        self.privacy = QLabel(objectName="aboutSmall", wordWrap=True)
        legal = QLabel(LEGAL_EN, objectName="aboutText", wordWrap=True)  # texto oficial: no se traduce
        for lbl in (self.desc, self.privacy, legal):
            lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lay.addWidget(lbl)

        self.autostart = QCheckBox(cursor=Qt.PointingHandCursor)
        self.autostart.setChecked(autostart_enabled())
        self.ok = QPushButton(objectName="ok", cursor=Qt.PointingHandCursor)
        self.ok.clicked.connect(self.close)
        lay.addSpacing(2)
        lay.addWidget(self.autostart)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(self.ok)
        lay.addLayout(row)
        self.setFixedWidth(520)
        self.retranslate()

    def retranslate(self) -> None:
        self.sub.setText(f"{t('version')} {APP_VERSION}  ·  Created by {AUTHOR}  ·  {t('free')}")
        self.desc.setText(t("about_desc"))
        self.privacy.setText(t("privacy"))
        self.autostart.setText(t("about_autostart"))
        self.ok.setText(t("ok"))
        if self.isVisible():
            self.adjustSize()

    def open(self) -> None:
        self.adjustSize()
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.center() - self.rect().center())
        self.show()
        self.raise_()
        self.activateWindow()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        self._drag = None


class UpdateWindow(QWidget):
    """Pregunta si actualizar, descarga con progreso y lanza el instalador."""
    skipped = Signal(str)

    def __init__(self, checker: UpdateChecker):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.checker = checker
        self.info: dict | None = None
        self._drag: QPoint | None = None
        self.setStyleSheet(STYLE + """
            #aboutTitle { font-size: 20px; font-weight: 700; color: #c8aa6e; }
            #aboutText { font-size: 13px; color: #f0e6d2; }
            #aboutSmall { font-size: 12px; color: #a09b8c; }
            QPushButton { background: #1e2328; color: #cdbe91; border: 1px solid #785a28;
                          border-radius: 6px; padding: 7px 16px; font-size: 13px; font-weight: 700; }
            QPushButton:hover { background: #2a3038; color: #f0e6d2; border-color: #c8aa6e; }
            QPushButton#primary { background: #c8aa6e; color: #0a0e14; border-color: #c8aa6e; }
            QPushButton#primary:hover { background: #e0c48a; }
            QPushButton:disabled { color: #5b5a56; border-color: #3c3c41; background: #15191e; }
            QPushButton#link { background: transparent; border: none; color: #0ac8b9;
                               padding: 0; font-weight: 600; text-align: left; }
            QProgressBar { background: #1e2328; border: 1px solid #463714; border-radius: 4px;
                           height: 8px; }
            QProgressBar::chunk { background: #c8aa6e; border-radius: 3px; }
        """)
        panel = QFrame(objectName="panel")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(panel)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(10)

        head = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(draw_app_icon(48))
        self.title = QLabel(objectName="aboutTitle")
        head.addWidget(logo)
        head.addSpacing(8)
        head.addWidget(self.title)
        head.addStretch()
        lay.addLayout(head)

        self.text = QLabel(objectName="aboutText", wordWrap=True)
        lay.addWidget(self.text)
        self.notes = QPushButton(objectName="link", cursor=Qt.PointingHandCursor)
        self.notes.clicked.connect(self._open_page)
        lay.addWidget(self.notes, 0, Qt.AlignLeft)
        self.bar = QProgressBar(textVisible=False, maximum=100)
        self.bar.hide()
        lay.addWidget(self.bar)
        self.status = QLabel(objectName="aboutSmall", wordWrap=True)
        self.status.hide()
        lay.addWidget(self.status)

        row = QHBoxLayout()
        self.skip = QPushButton(cursor=Qt.PointingHandCursor)
        self.later = QPushButton(cursor=Qt.PointingHandCursor)
        self.now = QPushButton(objectName="primary", cursor=Qt.PointingHandCursor)
        row.addWidget(self.skip)
        row.addStretch()
        row.addWidget(self.later)
        row.addWidget(self.now)
        lay.addLayout(row)
        self.setFixedWidth(480)

        self.skip.clicked.connect(self._skip)
        self.later.clicked.connect(self.close)
        self.now.clicked.connect(self._update_now)
        checker.progress.connect(self.bar.setValue)
        checker.downloaded.connect(self._install)
        checker.download_failed.connect(self._failed)

    def retranslate(self) -> None:
        self.title.setText(t("upd_title"))
        if self.info:
            self.text.setText(t("upd_text", new=self.info["version"], cur=current_version()))
        self.notes.setText(t("upd_notes") + "  ↗")
        self.skip.setText(t("upd_skip"))
        self.later.setText(t("upd_later"))
        self.now.setText(t("upd_now"))

    def offer(self, info: dict) -> None:
        self.info = info
        self.bar.hide()
        self.status.hide()
        for b in (self.skip, self.later, self.now):
            b.setEnabled(True)
            b.show()
        self.retranslate()
        self.adjustSize()
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.center() - self.rect().center())
        self.show()
        self.raise_()
        self.activateWindow()

    def _open_page(self) -> None:
        if self.info:
            QDesktopServices.openUrl(QUrl(self.info["page"]))

    def _skip(self) -> None:
        if self.info:
            self.skipped.emit(self.info["version"])
        self.close()

    def _update_now(self) -> None:
        if not self.info:
            return
        if not getattr(sys, "frozen", False):       # ejecutándolo desde el código: solo enlace
            self._open_page()
            self.close()
            return
        for b in (self.skip, self.later, self.now):
            b.setEnabled(False)
        self.bar.setValue(0)
        self.bar.show()
        self.status.setText(t("upd_downloading"))
        self.status.show()
        self.adjustSize()
        self.checker.download(self.info)

    def _install(self, new_dir: str) -> None:
        self.bar.setValue(100)
        self.status.setText(t("upd_installing"))
        if launch_installer(new_dir):
            QTimer.singleShot(700, QApplication.instance().quit)
        else:
            self._failed()

    def _failed(self) -> None:
        self.bar.hide()
        self.status.setText(t("upd_failed"))
        self.status.show()
        self.skip.hide()
        self.now.hide()
        self.later.setEnabled(True)
        self.later.setText(t("ok"))
        self.notes.setText(t("upd_manual") + "  ↗")
        self.adjustSize()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        self._drag = None


def draw_app_icon(size: int) -> QPixmap:
    """Hexágono hextech con dos cartas de skin apiladas y una gema."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    p.scale(size / 64, size / 64)
    small = size <= 24

    import math
    hexa = QPainterPath()
    for k in range(6):
        a = math.radians(60 * k - 90)
        pt = QPointF(32 + 30.5 * math.cos(a), 32 + 30.5 * math.sin(a))
        hexa.moveTo(pt) if k == 0 else hexa.lineTo(pt)
    hexa.closeSubpath()
    bg = QLinearGradient(0, 0, 0, 64)
    bg.setColorAt(0, QColor("#1f3347"))
    bg.setColorAt(1, QColor("#070b10"))
    p.setPen(QPen(GOLD, 4.5 if small else 3.5))
    p.setBrush(bg)
    p.drawPath(hexa)

    def card(cx, cy, angle, fill, edge):
        p.save()
        p.translate(cx, cy)
        p.rotate(angle)
        p.setPen(QPen(edge, 2))
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(-10, -14, 20, 28), 3, 3)
        p.restore()

    card(25, 33, -16, QColor("#2b5a6e"), QColor("#0ac8b9"))       # carta de detrás
    front = QLinearGradient(30, 18, 44, 48)
    front.setColorAt(0, QColor("#f7e3a1"))
    front.setColorAt(1, QColor("#b8893c"))
    card(37, 32, 9, front, QColor("#463714"))                     # carta delantera

    p.save()                                                      # retrato del campeón
    p.translate(37, 32)
    p.rotate(9)
    card_clip = QPainterPath()
    card_clip.addRoundedRect(QRectF(-9, -13, 18, 26), 2.5, 2.5)
    p.setClipPath(card_clip)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#13283a"))
    p.drawEllipse(QPointF(0, -3.5), 5, 5.5)                       # cabeza
    p.drawEllipse(QRectF(-10, 4, 20, 18))                         # hombros
    p.restore()
    if not small:                                                 # destello
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#ffffff"))
        star = QPainterPath()
        cx, cy, r = 48, 17, 5
        star.moveTo(cx, cy - r)
        star.quadTo(cx, cy, cx + r, cy)
        star.quadTo(cx, cy, cx, cy + r)
        star.quadTo(cx, cy, cx - r, cy)
        star.quadTo(cx, cy, cx, cy - r)
        p.drawPath(star)
    p.end()
    return pm


def app_icon() -> QIcon:
    icon = QIcon()
    for s in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        icon.addPixmap(draw_app_icon(s))
    return icon


def demo_skins() -> list:
    names = ["Arcana", "Elderwood", "K/DA", "Spirit Blossom", "Star Guardian", "Coven",
             "Academy", "Popstar", "Dynasty", "Midnight"]
    colors = ["#7b3fbf", "#2e7d32", "#c2185b", "#f48fb1", "#1976d2", "#4a148c",
              "#8d6e63", "#ff7043", "#ffb300", "#283593"]
    out = []
    for i, (n, c) in enumerate(zip(names, colors)):
        img = QImage(TILE, TILE, QImage.Format_RGB32)
        img.fill(QColor(c))
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "PNG")
        out.append({"name": f"{n} Ahri", "owned": i % 3 != 2, "chromas_owned": 0,
                    "chromas_total": 0, "image": bytes(ba), "splash": None, "model": None,
                    "chromas": []})
    return out


def main() -> None:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)

    # Una sola copia: si ya hay una abierta, se le avisa y esta se cierra.
    instance_name = f"{APP_NAME}-{os.environ.get('USERNAME', 'user')}"
    probe = QLocalSocket()
    probe.connectToServer(instance_name)
    if probe.waitForConnected(300):
        probe.write(b"show")
        probe.waitForBytesWritten(300)
        probe.disconnectFromServer()
        return
    QLocalServer.removeServer(instance_name)
    instance_server = QLocalServer()
    instance_server.listen(instance_name)

    icon = app_icon()
    app.setWindowIcon(icon)
    cfg = load_config()
    # Idioma inicial: --lang xx_XX > último idioma visto en el cliente > idioma de Windows.
    # En cuanto conecta con el cliente se usa el idioma que tenga puesto el jugador.
    forced = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--lang=")), None)
    i18n.set_locale(forced or cfg.get("locale") or QLocale.system().name())
    loader = ImageLoader()
    overlay = Overlay(cfg, loader)
    about = AboutWindow()
    overlay.legal_link.linkActivated.connect(lambda _: about.open())

    tray = QSystemTrayIcon(icon)
    tray.setToolTip(f"{APP_NAME} — Created by {AUTHOR}")
    menu = QMenu()
    act_show = QAction()
    act_show.triggered.connect(overlay.appear)
    act_about = QAction()
    act_about.triggered.connect(about.open)
    act_quit = QAction()
    act_quit.triggered.connect(app.quit)
    checker = UpdateChecker()
    updater = UpdateWindow(checker)
    act_check = QAction()
    act_check.triggered.connect(lambda: checker.check(manual=True))
    act_autostart = QAction()
    act_autostart.setCheckable(True)
    last_status = ["st_waiting"]

    def apply_autostart(on: bool) -> None:
        set_autostart(on)
        for w, setter in ((act_autostart, act_autostart.setChecked),
                          (about.autostart, about.autostart.setChecked)):
            w.blockSignals(True)
            setter(on)
            w.blockSignals(False)

    act_autostart.toggled.connect(apply_autostart)
    about.autostart.toggled.connect(apply_autostart)
    if autostart_enabled():
        apply_autostart(True)       # reescribe la ruta por si se ha movido la carpeta

    def retranslate_all() -> None:
        act_autostart.setText(t("tray_autostart"))
        act_show.setText(t("tray_show"))
        act_about.setText(t("tray_about"))
        act_quit.setText(t("tray_quit"))
        tray.setToolTip(f"{APP_NAME}\n{t(last_status[0])}")
        overlay.retranslate()
        about.retranslate()
        act_check.setText(t("tray_check"))
        updater.retranslate()

    def on_status(key: str) -> None:
        last_status[0] = key
        tray.setToolTip(f"{APP_NAME}\n{t(key)}")

    def on_locale(locale: str) -> None:
        if forced or not locale:
            return
        if cfg.get("locale") != locale:
            cfg["locale"] = locale
            save_config(cfg)
        if i18n.set_locale(locale):
            retranslate_all()

    retranslate_all()
    menu.addAction(act_show)
    menu.addAction(act_about)
    menu.addAction(act_autostart)
    menu.addAction(act_check)
    menu.addSeparator()
    menu.addAction(act_quit)
    tray.setContextMenu(menu)
    tray.show()

    def on_second_instance() -> None:
        conn = instance_server.nextPendingConnection()
        if conn:
            conn.disconnected.connect(conn.deleteLater)
        tray.showMessage(APP_NAME, t("already_running"), icon, 4000)

    instance_server.newConnection.connect(on_second_instance)

    # Aviso al abrirlo a mano: si no estás en selección de campeón, no se ve nada más.
    # (No al iniciarse con Windows, para no sacar una notificación en cada arranque.)
    if "--updated" in sys.argv:
        QTimer.singleShot(600, lambda: tray.showMessage(
            APP_NAME, t("updated", ver=APP_VERSION), icon, 6000))
    elif "--update-failed" in sys.argv:
        QTimer.singleShot(600, lambda: tray.showMessage(
            APP_NAME, t("upd_failed"), QSystemTrayIcon.Warning, 8000))
    elif "--autostart" not in sys.argv:
        QTimer.singleShot(600, lambda: tray.showMessage(APP_NAME, t("started"), icon, 6000))

    # --- actualizaciones: al arrancar pregunta con una ventana; luego cada 6 h solo avisa
    pending_update: list[dict] = []
    startup_check = [True]

    def on_update_found(info: dict) -> None:
        manual = info.get("manual")
        if not manual and cfg.get("skip_version") == info["version"]:
            return
        if updater.isVisible():
            return
        pending_update[:] = [info]
        if manual or startup_check[0]:
            updater.offer(info)
        else:   # comprobación periódica: solo notificación (puede estar jugando)
            tray.showMessage(APP_NAME, t("upd_text", new=info["version"], cur=current_version()),
                             icon, 8000)
        startup_check[0] = False

    def on_skip(version: str) -> None:
        cfg["skip_version"] = version
        save_config(cfg)

    def periodic_check() -> None:
        startup_check[0] = False
        checker.check()

    checker.found.connect(on_update_found)
    checker.up_to_date.connect(lambda v: tray.showMessage(APP_NAME, t("upd_latest", ver=v), icon, 5000))
    checker.check_failed.connect(lambda: tray.showMessage(
        APP_NAME, t("upd_check_failed"), QSystemTrayIcon.Warning, 5000))
    updater.skipped.connect(on_skip)
    tray.messageClicked.connect(lambda: pending_update and updater.offer(pending_update[0]))
    if "--demo" not in sys.argv:
        QTimer.singleShot(8000, checker.check)
        update_timer = QTimer(app, interval=6 * 3600 * 1000)
        update_timer.timeout.connect(periodic_check)
        update_timer.start()

    if not cfg.get("legal_seen"):          # primer arranque: aviso legal, privacidad y autoinicio
        cfg["legal_seen"] = True
        save_config(cfg)
        # Se propone marcado; se aplica al pulsar el botón (el jugador lo ve antes de aceptar).
        about.autostart.blockSignals(True)
        about.autostart.setChecked(True)
        about.autostart.blockSignals(False)
        about.ok.clicked.connect(lambda: apply_autostart(about.autostart.isChecked()))
        about.open()

    if "--demo" in sys.argv:
        overlay.show_champion(0, "Ahri (demo)", demo_skins())
    else:
        bridge = Bridge()
        bridge.status.connect(on_status)
        bridge.locale.connect(on_locale)
        bridge.waiting.connect(lambda: overlay.show_hint("hint"))
        bridge.champion.connect(overlay.show_champion)
        bridge.hidden.connect(overlay.disappear)
        LcuWorker(bridge, loader).start()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
