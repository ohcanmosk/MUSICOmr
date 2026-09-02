"""
play_score.py
-------------
Punto de entrada que usa el botón "Reproducir" de la lista.

Dado el .musicxml de un tema (y, si existen, su imagen y su output_coordinates.json),
arma una carpeta lista para el WebView y la abre.

Convención de nombres (ver el parche de main.py): junto a
    XML_PATH/<nombre>.musicxml
se guardan, cuando están disponibles:
    XML_PATH/<nombre>.png              (imagen de la partitura)
    XML_PATH/<nombre>.coords.json      (output_coordinates.json de homr)
"""

import os
import json
import shutil

from player_data_builder import build_player_data
from webview_player import open_player

# Carpeta donde vive player.html (junto a estos .py). Ajustar si se separan.
PLAYER_ASSETS_DIR = os.path.dirname(os.path.abspath(__file__))


def _image_size(image_path):
    """Devuelve (w, h) de la imagen sin depender de PIL (lee cabecera PNG)."""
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


def prepare_and_play(musicxml_path, work_dir, image_path=None, coordinates_path=None):
    """
    Arma work_dir con player.html + player_data.js + imagen y abre el reproductor.
    Devuelve work_dir.
    """
    os.makedirs(work_dir, exist_ok=True)

    # 1) copiar el player.html
    src_html = os.path.join(PLAYER_ASSETS_DIR, "player.html")
    shutil.copyfile(src_html, os.path.join(work_dir, "player.html"))

    # 2) imagen (opcional)
    image_name = None
    vw = vh = None
    if image_path and os.path.exists(image_path):
        image_name = "score.png"
        shutil.copyfile(image_path, os.path.join(work_dir, image_name))
        vw, vh = _image_size(image_path)

    # 3) construir la data y escribirla como player_data.js (inyección, sin fetch)
    data = build_player_data(
        musicxml_path=musicxml_path,
        coordinates_path=coordinates_path,
        image_path=image_name,
        viewport_width=vw,
        viewport_height=vh,
    )
    with open(os.path.join(work_dir, "player_data.js"), "w", encoding="utf-8") as f:
        f.write("window.SCORE_DATA = ")
        json.dump(data, f, ensure_ascii=False)
        f.write(";")

    # 4) abrir el WebView
    open_player(work_dir)
    return work_dir
