"""
player_data_builder.py
----------------------
Construye el dataset que consume el reproductor visual (player.html) a partir de:
  1) el .musicxml que ya genera homr, y
  2) el output_coordinates.json que exporta music_xml_generator.export_measure_coordinates
     (el bounding box de la BARRA que cierra cada compás).

No usa dependencias externas (solo la stdlib), así que corre igual dentro de la app
Android empaquetada con buildozer.

Reutiliza la lógica de tiempo/ligaduras que depuramos para el reproductor:
  - timing híbrido (cursor compartido vs. por-voz) inmune a backups insuficientes,
  - fusión global de ligaduras del mismo tono (incluso cruzando la barra de compás),
  - longitud de compás fija por compás.

La ÚNICA parte que depende del formato exacto de homr es la conversión de coordenadas,
que está aislada en `_barline_bbox_from_coords` y `build_measure_rects`. Si un ejemplo
real de output_coordinates.json muestra otro formato, se ajusta solo ahí.
"""

import json
import os
import sys
import xml.etree.ElementTree as ET


# ======================================================================
# PARTE 1 — Lógica musical (idéntica a la que validamos en el reproductor)
# ======================================================================

def _parse_note(element):
    pitch = element.find("pitch")
    rest = element.find("rest")
    if pitch is None and rest is None:
        return None

    is_chord = element.find("chord") is not None
    dur_tag = element.find("duration")
    note_dur = int(dur_tag.text) if dur_tag is not None else 0
    voice = element.findtext("voice", "1")

    slur_starts, slur_stops = [], []
    notations = element.find("notations")
    if notations is not None:
        for tag in ("slur", "tied"):
            for item in notations.findall(tag):
                num = item.get("number", "1")
                if item.get("type") == "start":
                    slur_starts.append((tag, num))
                elif item.get("type") == "stop":
                    slur_stops.append((tag, num))

    pitch_str = "rest"
    if pitch is not None:
        step = pitch.find("step").text if pitch.find("step") is not None else "C"
        alter = pitch.find("alter").text if pitch.find("alter") is not None else None
        octave = pitch.find("octave").text if pitch.find("octave") is not None else "4"
        pitch_str = step
        if alter == "1":
            pitch_str += "#"
        elif alter == "-1":
            pitch_str += "b"
        pitch_str += octave

    return {
        "pitch": pitch_str,
        "dur_div": note_dur,
        "is_chord": is_chord,
        "voice": voice,
        "slur_starts": slur_starts,
        "slur_stops": slur_stops,
    }


def _measure_start_times(note_elems):
    """Timing híbrido. Devuelve (starts_div, measure_len_div)."""
    # Cursor compartido (con backup/forward)
    shared_starts = []
    pos = 0
    prev = 0
    for kind, payload in note_elems:
        if kind == "backup":
            pos -= payload
        elif kind == "forward":
            pos += payload
        else:
            n = payload
            if n["is_chord"]:
                shared_starts.append(prev)
            else:
                shared_starts.append(pos)
                prev = pos
                pos += n["dur_div"]

    # Cursor por voz
    voice_starts = []
    vc, vprev = {}, {}
    for kind, payload in note_elems:
        if kind in ("backup", "forward"):
            continue
        n = payload
        v = n["voice"]
        if n["is_chord"]:
            voice_starts.append(vprev.get(v, 0))
        else:
            st = vc.get(v, 0)
            voice_starts.append(st)
            vprev[v] = st
            vc[v] = st + n["dur_div"]

    measure_len = max(vc.values()) if vc else 0
    notes_only = [p for k, p in note_elems if k == "note"]
    shared_end = max((s + n["dur_div"] for s, n in zip(shared_starts, notes_only)),
                     default=0)

    if measure_len > 0 and shared_end <= measure_len + 1e-9:
        return shared_starts, measure_len
    return voice_starts, measure_len


def extract_logical_measures(musicxml_path):
    """Devuelve la lista de compases lógicos (notas + tiempos + duración de compás)."""
    tree = ET.parse(musicxml_path)
    root = tree.getroot()
    current_divisions = 4

    flat_notes = []
    measure_meta = []
    abs_offset = 0.0

    for part in root.findall(".//part"):
        for measure in part.findall("measure"):
            m_number = measure.get("number")
            div_tag = measure.find(".//divisions")
            if div_tag is not None:
                current_divisions = int(div_tag.text)

            note_elems = []
            for element in measure:
                if element.tag == "backup":
                    note_elems.append(("backup", int(element.find("duration").text)))
                elif element.tag == "forward":
                    note_elems.append(("forward", int(element.find("duration").text)))
                elif element.tag == "note":
                    parsed = _parse_note(element)
                    if parsed is not None:
                        note_elems.append(("note", parsed))

            starts_div, measure_len_div = _measure_start_times(note_elems)
            measure_len_q = measure_len_div / current_divisions
            notes_only = [p for k, p in note_elems if k == "note"]

            note_indices = []
            for start_div, n in zip(starts_div, notes_only):
                rel_start_q = start_div / current_divisions
                dur_q = n["dur_div"] / current_divisions
                note_indices.append(len(flat_notes))
                flat_notes.append({
                    "pitch": n["pitch"],
                    "rel_start_q": rel_start_q,
                    "abs_start_q": abs_offset + rel_start_q,
                    "dur_q": dur_q,
                    "voice": n["voice"],
                    "slur_starts": n["slur_starts"],
                    "slur_stops": n["slur_stops"],
                    "removed": False,
                })

            measure_meta.append({
                "number": m_number,
                "len_q": measure_len_q,
                "note_indices": note_indices,
            })
            abs_offset += measure_len_q

    # Fusión global de ligaduras del mismo tono (cruza barras)
    open_starts = {}
    for i, n in enumerate(flat_notes):
        if n["pitch"] == "rest":
            continue
        target = i
        for (tag, num) in n["slur_stops"]:
            key = (n["voice"], tag, num)
            if key in open_starts:
                j = open_starts.pop(key)
                base = flat_notes[j]
                if base["pitch"] == n["pitch"]:
                    new_abs_end = n["abs_start_q"] + n["dur_q"]
                    base["dur_q"] = new_abs_end - base["abs_start_q"]
                    n["removed"] = True
                    target = j
        for (tag, num) in n["slur_starts"]:
            open_starts[(n["voice"], tag, num)] = target

    logical_measures = []
    for meta in measure_meta:
        notes_detail = []
        for gi in meta["note_indices"]:
            n = flat_notes[gi]
            if n["removed"]:
                continue
            notes_detail.append({
                "pitch": n["pitch"],
                "time_quarters": n["rel_start_q"],
                "dur_quarters": n["dur_q"],
                "tie_stop": False,
            })
        preview = [x["pitch"] for x in notes_detail if x["pitch"] != "rest"]
        logical_measures.append({
            "measure_number": meta["number"],
            "measure_duration_quarters": meta["len_q"],
            "notes_preview": preview[:5],
            "notes_detail": notes_detail,
        })
    return logical_measures


# ======================================================================
# PARTE 2 — Coordenadas (la parte que depende del formato de homr)
# ======================================================================

def _as_list(v):
    """Normaliza x/y que pueden venir como escalar, lista o lista de listas."""
    if v is None:
        return []
    if isinstance(v, (int, float)):
        return [float(v)]
    if isinstance(v, (list, tuple)):
        out = []
        for e in v:
            if isinstance(e, (list, tuple)):
                out.extend(float(x) for x in e)
            else:
                out.append(float(e))
        return out
    return []


def _barline_bbox_from_coords(entry):
    """
    Convierte una entrada de output_coordinates.json (el bbox de la BARRA de compás
    que exporta homr) en un rectángulo axis-aligned {x, y, width, height}.

    homr expone en su RotatedBoundingBox los atributos x, y, size. Según la versión,
    x/y pueden ser las coordenadas de las esquinas del polígono (rotado) o el centro,
    y size el (ancho, alto). Este parser es defensivo: si x/y traen varios puntos,
    usa el min/max; si son escalares, los combina con size asumiendo centro.

    -> AJUSTAR AQUÍ si un output_coordinates.json real muestra otro formato.
    """
    xs = _as_list(entry.get("x"))
    ys = _as_list(entry.get("y"))
    size = entry.get("size")
    size_list = _as_list(size)

    if len(xs) >= 2 and len(ys) >= 2:
        # Polígono: tomamos la caja que lo contiene.
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        return {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0}

    # Escalar + size: asumimos (cx, cy) centro y size=(w, h).
    cx = xs[0] if xs else 0.0
    cy = ys[0] if ys else 0.0
    w = size_list[0] if len(size_list) >= 1 else 4.0
    h = size_list[1] if len(size_list) >= 2 else (size_list[0] if size_list else 40.0)
    return {"x": cx - w / 2.0, "y": cy - h / 2.0, "width": w, "height": h}


def build_measure_rects(coords_by_measure):
    """
    A partir de los bboxes de las BARRAS (una por compás, la que lo cierra),
    reconstruye el rectángulo de cada compás:
      - borde derecho  = x de la barra que cierra ESTE compás,
      - borde izquierdo = x de la barra que cierra el compás ANTERIOR
                          (o un margen a la izquierda si es el primero del sistema),
      - alto           = extensión vertical de la barra (cubre el sistema entero).

    Agrupa por "sistema" mirando saltos grandes de y entre barras consecutivas.
    Devuelve {measure_number(int): {x, y, width, height}}.
    """
    # Orden por número de compás
    items = sorted(((int(k), v) for k, v in coords_by_measure.items()), key=lambda t: t[0])
    barlines = [(num, _barline_bbox_from_coords(v)) for num, v in items]

    rects = {}
    prev_right = None
    prev_y_center = None
    for idx, (num, bl) in enumerate(barlines):
        right = bl["x"] + bl["width"]
        y = bl["y"]
        h = bl["height"]
        y_center = y + h / 2.0

        # ¿Cambió de sistema/renglón? (salto vertical grande respecto a la barra previa)
        new_system = (
            prev_y_center is None
            or abs(y_center - prev_y_center) > h * 0.6
        )

        if new_system or prev_right is None or prev_right > right:
            # Primer compás del sistema: no hay barra izquierda fiable.
            # Usamos un ancho por defecto hacia la izquierda basado en la altura.
            left = bl["x"] - max(h * 1.2, 60)
        else:
            left = prev_right

        rects[num] = {
            "x": float(left),
            "y": float(y),
            "width": float(right - left),
            "height": float(h),
        }
        prev_right = right
        prev_y_center = y_center
    return rects


# ======================================================================
# PARTE 3 — Ensamblado del unified_player_data.json
# ======================================================================

def build_player_data(musicxml_path, coordinates_path, image_path,
                      viewport_width=None, viewport_height=None):
    """
    Une la info lógica (del MusicXML) con la espacial (coordenadas de homr).
    image_path es la ruta/nombre del PNG de la partitura que mostrará el reproductor.
    viewport_width/height: tamaño de la imagen sobre la que se calcularon las coords
    (si es None, el reproductor usa el tamaño natural de la imagen).
    """
    logical = extract_logical_measures(musicxml_path)

    rects = {}
    if coordinates_path and os.path.exists(coordinates_path):
        with open(coordinates_path, "r", encoding="utf-8") as f:
            coords_by_measure = json.load(f)
        rects = build_measure_rects(coords_by_measure)

    measures = []
    for i, lm in enumerate(logical):
        measure_index = i + 1
        bbox = rects.get(measure_index)
        measures.append({
            "measure_index": measure_index,
            "system_index": 1,
            "logical_data": lm,
            "bounding_box": bbox,  # puede ser None si aún no hay coordenadas fiables
        })

    return {
        "document": os.path.basename(musicxml_path),
        "image": os.path.basename(image_path) if image_path else None,
        "pages": [{
            "page_number": 1,
            "viewport_width": viewport_width,
            "viewport_height": viewport_height,
            "measures": measures,
        }],
    }


def write_player_data(musicxml_path, coordinates_path, image_path, output_path,
                      viewport_width=None, viewport_height=None):
    data = build_player_data(musicxml_path, coordinates_path, image_path,
                             viewport_width, viewport_height)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    return output_path


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--musicxml", required=True)
    p.add_argument("--coordinates", default=None)
    p.add_argument("--image", default=None)
    p.add_argument("--output", default="unified_player_data.json")
    p.add_argument("--vw", type=int, default=None)
    p.add_argument("--vh", type=int, default=None)
    args = p.parse_args()
    out = write_player_data(args.musicxml, args.coordinates, args.image,
                            args.output, args.vw, args.vh)
    print("Escrito:", out)
