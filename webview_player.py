"""
webview_player.py
-----------------
Abre el reproductor (player.html) dentro de la app, en un WebView de Android.

DECISIONES DE DISENO (y por que):

1) Se carga con file:// y NO con http://127.0.0.1.
   Desde Android 9 (API 28) el trafico en claro esta prohibido por defecto, y eso
   incluye localhost: un WebView apuntando a http://127.0.0.1 falla con
   ERR_CLEARTEXT_NOT_PERMITTED. Permitirlo exige tocar el AndroidManifest
   (usesCleartextTraffic o network_security_config), que buildozer no expone bien.
   file:// no esta sujeto a esa politica.
   Para que la pagina file:// pueda cargar player_data.js y score.png se habilitan
   setAllowFileAccess / setAllowFileAccessFromFileURLs / setAllowUniversalAccess...

2) NO se usan clases proxy de Java (PythonJavaClass) ni se asignan campos publicos
   de Java (como LayoutParams.gravity). Son los puntos donde jnius falla mas seguido,
   y al fallar dentro del hilo UI de Android la excepcion se pierde: la app no hace
   NADA y no muestra ningun error (ese fue el sintoma original).

3) Cierre sin proxies: el boton "Cerrar" del HTML pone document.title = "__CLOSE__".
   Desde Python se lee periodicamente webview.getTitle() (en el hilo UI) y, cuando
   aparece esa marca, se saca el WebView de la pantalla.

4) Todo lo que corre en el hilo UI va en try/except: el traceback se guarda en
   <html_dir>/player_error.log y se reporta con el callback on_error.
"""

import os
import sys
import traceback

from kivy.utils import platform
from kivy.clock import Clock

CLOSE_MARK = "__CLOSE__"

_state = {
    "view": None,
    "poll_ev": None,
    "dir": None,
}


# ----------------------------------------------------------------------
# API publica
# ----------------------------------------------------------------------
def open_player(html_dir, on_error=None):
    """Abre el reproductor. `on_error(msg)` se llama en el hilo de Kivy si algo falla."""
    html_dir = os.path.abspath(html_dir)
    html_path = os.path.join(html_dir, "player.html")
    _state["dir"] = html_dir

    if not os.path.exists(html_path):
        _report(on_error, "No existe el archivo: " + html_path, html_dir)
        return

    if platform == "android":
        _open_android("file://" + html_path, html_dir, on_error)
    else:
        import webbrowser
        webbrowser.open("file://" + html_path)


def _report(on_error, msg, html_dir=None):
    """Guarda el error en un log y lo reporta en el hilo de Kivy."""
    if html_dir:
        try:
            with open(os.path.join(html_dir, "player_error.log"), "w", encoding="utf-8") as f:
                f.write(msg)
        except Exception:
            pass
    print("[player] ERROR:", msg, file=sys.stderr)
    if on_error:
        Clock.schedule_once(lambda dt: on_error(msg), 0)


# ----------------------------------------------------------------------
# Android
# ----------------------------------------------------------------------
def _open_android(url, html_dir, on_error=None):
    try:
        from jnius import autoclass
        from android.runnable import run_on_ui_thread  # type: ignore
    except Exception:
        _report(on_error, "No se pudo importar jnius/android:\n"
                + traceback.format_exc(), html_dir)
        return

    try:
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        activity = PythonActivity.mActivity
        WebView = autoclass("android.webkit.WebView")
        WebViewClient = autoclass("android.webkit.WebViewClient")
        ViewGroupLayoutParams = autoclass("android.view.ViewGroup$LayoutParams")
        ActivityInfo = autoclass("android.content.pm.ActivityInfo")
    except Exception:
        _report(on_error, "No se pudieron cargar las clases de Android:\n"
                + traceback.format_exc(), html_dir)
        return

    @run_on_ui_thread
    def _create(*a):
        # Si esto revienta en el hilo UI y no lo atrapamos, no se ve absolutamente
        # nada (ni error ni pantalla). De ahi el try/except.
        try:
            # Si ya habia un WebView abierto (p.ej. doble tap en "Reproducir" antes
            # de que el primero terminara de cargar) sacarlo ANTES de crear el
            # nuevo. Si no, el viejo queda huerfano: agregado a la pantalla pero
            # sin referencia en _state (se pisa mas abajo), asi que "Cerrar" -- que
            # solo actua sobre _state["view"] -- ya no lo puede alcanzar y el
            # usuario queda con un WebView atascado que solo se saca reiniciando
            # la app. Este era el sintoma reportado.
            _remove_view()

            # FULL_SENSOR y no SENSOR: SENSOR deja las cuatro posiciones salvo
            # el vertical invertido en la mayoria de los equipos. Con FULL_SENSOR
            # la partitura tambien se puede leer con el telefono boca abajo.
            try:
                activity.setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_FULL_SENSOR)
            except Exception:
                pass

            webview = WebView(activity)

            # 1. Limpiar caché existente (disco y RAM)
            webview.clearCache(True)
            
            settings = webview.getSettings()
            
            # 2. Forzar modo LOAD_NO_CACHE (el valor constante en Java es 2)
            settings.setCacheMode(2)
            
            settings.setJavaScriptEnabled(True)
            settings.setDomStorageEnabled(True)
            # Necesario para que la pagina file:// cargue player_data.js y score.png
            settings.setAllowFileAccess(True)
            try:
                settings.setAllowFileAccessFromFileURLs(True)
                settings.setAllowUniversalAccessFromFileURLs(True)
            except Exception:
                pass  # deprecados/ausentes en algunas versiones: no es fatal
            settings.setMediaPlaybackRequiresUserGesture(False)
            webview.setWebViewClient(WebViewClient())

            params = ViewGroupLayoutParams(
                ViewGroupLayoutParams.MATCH_PARENT,
                ViewGroupLayoutParams.MATCH_PARENT,
            )
            activity.addContentView(webview, params)
            webview.loadUrl(url)
            _state["view"] = webview
        except Exception:
            _report(on_error, "Fallo la creacion del WebView:\n"
                    + traceback.format_exc(), html_dir)

    _create()

    # Poll del titulo para detectar el pedido de cierre desde el HTML
    if _state["poll_ev"] is None:
        _state["poll_ev"] = Clock.schedule_interval(_poll_title, 0.4)


def _poll_title(dt):
    """Lee el titulo del WebView (en el hilo UI) buscando la marca de cierre."""
    view = _state.get("view")
    if view is None:
        return
    try:
        from android.runnable import run_on_ui_thread  # type: ignore
    except Exception:
        return

    @run_on_ui_thread
    def _check(*a):
        try:
            v = _state.get("view")
            if v is None:
                return
            title = v.getTitle()
            if title and CLOSE_MARK in title:
                _remove_view()
        except Exception:
            pass

    _check()


def _remove_view():
    """Saca el WebView de la pantalla (debe llamarse ya en el hilo UI)."""
    try:
        from jnius import cast
        view = _state.get("view")
        if view is not None:
            parent = view.getParent()
            if parent is not None:
                vg = cast("android.view.ViewGroup", parent)
                vg.removeView(view)
        _state["view"] = None
    except Exception:
        print("[player] error cerrando:", traceback.format_exc(), file=sys.stderr)

    # Al cerrar se devuelve el control al manifiesto (UNSPECIFIED) en vez de
    # forzar portrait: ahora el resto de la app tambien rota libremente, con
    # android.manifest.orientation = fullSensor en buildozer.spec.
    try:
        from jnius import autoclass
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        ActivityInfo = autoclass("android.content.pm.ActivityInfo")
        PythonActivity.mActivity.setRequestedOrientation(
            ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        )
    except Exception:
        pass


def close_player():
    """Cierre programatico (desde Python)."""
    if platform != "android":
        return
    try:
        from android.runnable import run_on_ui_thread  # type: ignore
    except Exception:
        return

    @run_on_ui_thread
    def _close(*a):
        _remove_view()

    _close()


def is_player_open() -> bool:
    """
    True si hay un WebView del reproductor abierto ahora mismo.

    Pensado para el boton de retroceso de Android: el reproductor se agrega
    como un overlay ENCIMA de toda la UI de Kivy (activity.addContentView), no
    como una Screen mas, asi que el manejo normal de "volver a la pantalla
    anterior" no lo toca -- y si el mecanismo de cierre desde el HTML
    (document.title + poll) llega a fallar, el usuario no tiene ninguna otra
    forma de salir sin cerrar la app entera. Este chequeo es lo que permite
    ofrecer ese atajo de emergencia.
    """
    return _state.get("view") is not None
