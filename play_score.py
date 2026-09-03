"""
play_score.py
-------------
Punto de entrada del boton "Reproducir" de la lista.

Arma una carpeta con el reproductor y la abre.

Ubicacion de las paginas (ver main.py):
    <PLAYER_ASSETS>/<nombre del xml>/p1.png
    <PLAYER_ASSETS>/<nombre del xml>/p1.coords.json
    <PLAYER_ASSETS>/<nombre del xml>/p2.png    ... etc.

Van en una carpeta APARTE de XML_PATH a proposito: la pantalla Home lista el
contenido de XML_PATH, asi que cualquier archivo auxiliar guardado ahi aparecia
como si fuera un documento separado ("paraelisa.p1", "paraelisa.p2", ...).
"""

import os
import re
import json
import shutil

from player_data_builder import build_player_data
from player_template import PLAYER_HTML
from webview_player import open_player


def _image_size(image_path):
    """Devuelve (w, h) de un PNG sin depender de PIL (lee la cabecera)."""
    try:
        with open(image_path, "rb") as f:
            head = f.read(26)
        if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
            import struct
            w, h = struct.unpack(">II", head[16:24])
            return int(w), int(h)
    except Exception:
        pass
    return None, None


def find_pages(musicxml_path, assets_dir=None):
    """
    Busca las paginas asociadas a un .musicxml.
    Devuelve [(png_path, coords_path_or_None), ...] ordenado por numero de pagina.

    Ubicacion principal:  <assets_dir>/<nombre del xml>/pN.png (+ pN.coords.json)
    Se mantiene compatibilidad con los formatos anteriores, que guardaban los
    archivos junto al .musicxml (<base>.pN.png o <base>.png).
    """
    base = os.path.splitext(musicxml_path)[0]
    stem = os.path.basename(base)

    # 1) Carpeta dedicada (formato actual)
    if assets_dir:
        folder = os.path.join(assets_dir, stem)
        if os.path.isdir(folder):
            found = {}
            for name in os.listdir(folder):
                m = re.match(r"p(\d+)\.png$", name)
                if m:
                    n = int(m.group(1))
                    png = os.path.join(folder, name)
                    coords = os.path.join(folder, "p{}.coords.json".format(n))
                    found[n] = (png, coords if os.path.exists(coords) else None)
            if found:
                return [found[k] for k in sorted(found)]

    # 2) Junto al xml, con sufijo .pN (formato anterior)
    folder = os.path.dirname(musicxml_path) or "."
    found = {}
    try:
        for name in os.listdir(folder):
            m = re.match(re.escape(stem) + r"\.p(\d+)\.png$", name)
            if m:
                n = int(m.group(1))
                png = os.path.join(folder, name)
                coords = os.path.join(folder, "{}.p{}.coords.json".format(stem, n))
                found[n] = (png, coords if os.path.exists(coords) else None)
    except Exception:
        pass
    if found:
        return [found[k] for k in sorted(found)]

    # 3) Una sola pagina sin sufijo (formato mas viejo)
    png = base + ".png"
    coords = base + ".coords.json"
    if os.path.exists(png):
        return [(png, coords if os.path.exists(coords) else None)]
    return []


def prepare_and_play(musicxml_path, work_dir, assets_dir=None, pages=None,
                     on_error=None, method="homr"):
    """
    Arma work_dir con player.html + player_data.js + imagenes y abre el reproductor.
    `pages`: lista [(png_path, coords_path|None), ...]. Si es None se autodetecta.
    `on_error(msg)` se invoca si el reproductor falla al abrirse (los errores del
    hilo UI de Android no se pueden atrapar con un try/except normal).
    """
    os.makedirs(work_dir, exist_ok=True)

    if pages is None:
        pages = find_pages(musicxml_path, assets_dir)

    # Fallback automatico: si homr no dejo NINGUNA coordenada (partitura vieja,
    # o la exportacion de geometria fallo), se recalcula con el detector clasico
    # de OpenCV en vez de abrir el reproductor sin compases marcados. Antes esto
    # dependia de que el usuario apretara a mano un segundo boton; ese boton se
    # saco de la interfaz porque ambos metodos dan el mismo resultado cuando la
    # geometria existe, pero el detector alternativo se conserva justamente para
    # este caso.
    if method == "homr" and pages and not any(coords for _png, coords in pages):
        method = "cv"

    # Metodo alternativo: recalcular las coordenadas desde la imagen con OpenCV
    # (detector clasico), en vez de usar las que dejo homr al transcribir.
    if method == "cv":
        # El import va SEPARADO para poder distinguir "falta la libreria/el modulo"
        # de "el detector corrio pero no encontro nada". Antes, si el import fallaba,
        # se caia al detector de homr sin avisar y parecia que el boton no hacia nada.
        import traceback
        try:
            from measure_extractor_cv import extract_measures_cv
        except Exception:
            if on_error:
                on_error("El detector alternativo no esta disponible "
                         "(falta measure_extractor.py, cv2 o numpy en la app).\n"
                         + traceback.format_exc())
            extract_measures_cv = None

        if extract_measures_cv is not None:
            nuevas = []
            algun_ok = False
            errores = []
            for png, _ in pages:
                if png and os.path.exists(png):
                    cv_json = os.path.splitext(png)[0] + ".cv.json"
                    try:
                        n = extract_measures_cv(png, cv_json)
                    except Exception:
                        n = 0
                        errores.append(traceback.format_exc())
                    if n > 0:
                        nuevas.append((png, cv_json))
                        algun_ok = True
                    else:
                        nuevas.append((png, None))
                else:
                    nuevas.append((png, None))
            pages = nuevas
            if not algun_ok and on_error:
                msg = "El detector alternativo no encontro compases en la imagen."
                if errores:
                    msg += "\n" + errores[0]
                on_error(msg)

    # 1) player.html desde el template incrustado (buildozer no empaqueta .html)
    with open(os.path.join(work_dir, "player.html"), "w", encoding="utf-8") as f:
        f.write(PLAYER_HTML)

    # 2) copiar las imagenes de cada pagina y armar la info por pagina
    page_info = []
    for i, (png_path, coords_path) in enumerate(pages, start=1):
        image_name = None
        vw = vh = None
        if png_path and os.path.exists(png_path):
            image_name = "score_p{}.png".format(i)
            try:
                shutil.copyfile(png_path, os.path.join(work_dir, image_name))
                vw, vh = _image_size(png_path)
            except Exception:
                image_name = None
        page_info.append({
            "image_name": image_name,
            "coords_path": coords_path,
            "viewport_width": vw,
            "viewport_height": vh,
        })

    # 3) construir la data e inyectarla como player_data.js (sin fetch)
    data = build_player_data(musicxml_path, page_info)
    with open(os.path.join(work_dir, "player_data.js"), "w", encoding="utf-8") as f:
        f.write("window.SCORE_DATA = ")
        json.dump(data, f, ensure_ascii=False)
        f.write(";")

    # 4) limpiar imagenes viejas de reproducciones anteriores
    try:
        keep = {"player.html", "player_data.js"} | {
            p["image_name"] for p in page_info if p["image_name"]
        }
        for name in os.listdir(work_dir):
            if name.startswith("score_p") and name not in keep:
                os.remove(os.path.join(work_dir, name))
    except Exception:
        pass

    # 5) abrir el WebView
    open_player(work_dir, on_error=on_error)
    return work_dir
