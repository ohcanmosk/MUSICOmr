"""
webview_player.py
-----------------
Abre el reproductor (player.html) dentro de la app.

- En Android: crea un android.webkit.WebView nativo vía jnius y lo superpone a
  pantalla completa sobre la Activity de Kivy, con un botón "Cerrar". Habilita
  JavaScript, DOM storage, acceso a file://, y reproducción de audio sin gesto.
- En escritorio: abre player.html en el navegador por defecto (para probar).

Uso:
    from webview_player import open_player
    open_player(html_dir)   # carpeta que contiene player.html + player_data.js + imagen

El caller debe haber escrito antes en `html_dir`:
    - player.html
    - player_data.js         (window.SCORE_DATA = {...};)
    - <imagen>.png           (si hay modo con imagen)
"""

import os
from kivy.utils import platform
from kivy.clock import Clock

_webview_ref = {"view": None, "close_btn": None}


def _run_on_ui_thread(fn):
    """Ejecuta fn en el hilo UI de Android."""
    from jnius import autoclass
    PythonActivity = autoclass("org.kivy.android.PythonActivity")
    activity = PythonActivity.mActivity
    from android.runnable import run_on_ui_thread  # type: ignore
    run_on_ui_thread(fn)()


def open_player(html_dir):
    html_path = os.path.join(html_dir, "player.html")
    if platform == "android":
        _open_android(html_path)
    else:
        import webbrowser
        webbrowser.open("file://" + os.path.abspath(html_path))


def close_player():
    if platform != "android":
        return
    from jnius import autoclass
    PythonActivity = autoclass("org.kivy.android.PythonActivity")
    activity = PythonActivity.mActivity
    from android.runnable import run_on_ui_thread  # type: ignore

    @run_on_ui_thread
    def _close(*a):
        view = _webview_ref.get("view")
        btn = _webview_ref.get("close_btn")
        parent = activity.getWindow().getDecorView()
        if view is not None:
            try:
                view.getParent() and view.getParent().removeView(view)
            except Exception:
                pass
        if btn is not None:
            try:
                btn.getParent() and btn.getParent().removeView(btn)
            except Exception:
                pass
        _webview_ref["view"] = None
        _webview_ref["close_btn"] = None

    _close()


def _open_android(html_path):
    from jnius import autoclass, PythonJavaClass, java_method
    from android.runnable import run_on_ui_thread  # type: ignore

    PythonActivity = autoclass("org.kivy.android.PythonActivity")
    activity = PythonActivity.mActivity
    WebView = autoclass("android.webkit.WebView")
    WebViewClient = autoclass("android.webkit.WebViewClient")
    Button = autoclass("android.widget.Button")
    FrameLayout = autoclass("android.widget.FrameLayout")
    LayoutParams = autoclass("android.widget.FrameLayout$LayoutParams")
    Gravity = autoclass("android.view.Gravity")
    Color = autoclass("android.graphics.Color")
    ViewGroup = autoclass("android.view.ViewGroup")

    # Listener del botón cerrar (se define como clase Java-proxy)
    class _OnClick(PythonJavaClass):
        __javainterfaces__ = ["android/view/View$OnClickListener"]

        @java_method("(Landroid/view/View;)V")
        def onClick(self, v):
            close_player()

    click_listener = _OnClick()

    @run_on_ui_thread
    def _create(*a):
        webview = WebView(activity)
        settings = webview.getSettings()
        settings.setJavaScriptEnabled(True)
        settings.setDomStorageEnabled(True)
        settings.setAllowFileAccess(True)
        settings.setAllowFileAccessFromFileURLs(True)
        settings.setAllowUniversalAccessFromFileURLs(True)
        settings.setMediaPlaybackRequiresUserGesture(False)
        webview.setWebViewClient(WebViewClient())

        # Contenedor a pantalla completa
        frame = FrameLayout(activity)
        full = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT)
        frame.addView(webview, full)

        # Botón cerrar (arriba a la derecha)
        btn = Button(activity)
        btn.setText("Cerrar")
        btn.setOnClickListener(click_listener)
        btn_params = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)
        btn_params.gravity = Gravity.TOP | Gravity.RIGHT
        btn_params.topMargin = 24
        btn_params.rightMargin = 24
        frame.addView(btn, btn_params)

        activity.addContentView(frame, full)
        webview.loadUrl("file://" + html_path)

        _webview_ref["view"] = frame
        _webview_ref["close_btn"] = btn
        # guardamos el listener para que no lo recolecte el GC
        _webview_ref["_listener"] = click_listener

    _create()
