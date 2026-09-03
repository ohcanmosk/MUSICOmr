"""
measure_extractor_cv.py
-----------------------
Puente entre el detector de compases clasico (measure_extractor.RobustMeasureExtractor,
basado en OpenCV) y el formato que consume el reproductor (measures_v1).

Es el metodo "viejo" que ya estaba confirmado que andaba bien. Se ofrece como
ALTERNATIVA al detector que usa la geometria interna de homr (measure_geometry.py),
accesible desde el segundo boton (doble corchea) de cada partitura.

RobustMeasureExtractor trabaja SOLO sobre la imagen, con vision por computadora:
  - detecta las lineas de pentagrama (con varias binarizaciones y Hough de respaldo),
  - agrupa los pentagramas en sistemas (con deteccion de llave/brace),
  - detecta las barras como columnas verticales que cruzan el sistema, y sobre todo
    el HUECO ENTRE los dos pentagramas: ese es el rasgo que distingue una barra real
    de una plica o un acorde (que llenan un pentagrama pero no cruzan el hueco).

Aca solo se traduce su salida al formato measures_v1.
"""

import json
import os


def extract_measures_cv(image_path, json_out_path):
    """
    Corre el detector clasico sobre la imagen y escribe el JSON espacial en formato
    measures_v1. Devuelve la cantidad de compases (0 si no se pudo).
    """
    if not os.path.exists(image_path):
        return 0
    try:
        from measure_extractor import RobustMeasureExtractor
    except Exception:
        return 0

    try:
        extractor = RobustMeasureExtractor()
        result = extractor.process_document(image_path)
    except Exception:
        return 0

    pages = result.get("pages", [])
    if not pages:
        return 0

    page = pages[0]
    width = page.get("viewport_width")
    height = page.get("viewport_height")

    measures = []
    for m in page.get("measures", []):
        box = m["bounding_box"]
        measures.append({
            "index": m["measure_index"],
            "system": m.get("system_index", 1) - 1,   # measures_v1 numera desde 0
            "x": float(box["x"]),
            "y": float(box["y"]),
            "width": float(box["width"]),
            "height": float(box["height"]),
        })

    data = {
        "format": "measures_v1",
        "version": "cv-extractor-v3",
        "fuente": "opencv",
        "image_width": width,
        "image_height": height,
        "measures": measures,
    }
    try:
        with open(json_out_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception:
        return 0
    return len(measures)
