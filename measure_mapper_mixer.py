import json
import xml.etree.ElementTree as ET
import argparse
import sys
import os


def _parse_note(element, current_divisions):
    """Extrae de un <note> los datos que nos interesan (o None si no es sonable)."""
    pitch = element.find("pitch")
    rest = element.find("rest")
    if pitch is None and rest is None:
        return None

    is_chord = element.find("chord") is not None
    dur_tag = element.find("duration")
    note_dur = int(dur_tag.text) if dur_tag is not None else 0
    voice = element.findtext("voice", "1")

    # Ligaduras: registramos aperturas/cierres por (tipo, número).
    # <tied> = ligadura de prolongación real. <slur> = fraseo; por decisión del
    # proyecto, cuando une dos notas del MISMO tono lo tratamos como prolongación
    # (una sola nota larga), que es como suena cuando el OMR confunde tied con slur.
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
        if alter == "1": pitch_str += "#"
        elif alter == "-1": pitch_str += "b"
        pitch_str += octave

    return {
        "pitch": pitch_str,
        "dur_div": note_dur,          # duración en divisiones
        "is_chord": is_chord,
        "voice": voice,
        "slur_starts": slur_starts,
        "slur_stops": slur_stops,
    }


def _measure_start_times(note_elems, current_divisions):
    """
    Calcula el tiempo de inicio (en divisiones) de cada nota del compás con un
    enfoque HÍBRIDO:

    - Cursor COMPARTIDO movido por <backup>/<forward> (lo que pide el estándar
      MusicXML). Funciona cuando el OMR pone los backups completos (p.ej. compás 4).
    - Cursor POR VOZ independiente (acumula duración dentro de cada voz). Es inmune
      a backups insuficientes, que es lo que homr produce en los compases de
      acompañamiento (5, 9, ...), donde el cursor compartido se corre y las notas
      caen fuera del compás.

    Se calcula la longitud "real" del compás como el máximo total por voz, y se
    elige el cursor compartido salvo que se pase de esa longitud, en cuyo caso se
    usa el por-voz. Así cada compás usa la interpretación que cierra bien.

    Devuelve (starts_div, measure_len_div): lista de inicios y longitud del compás.
    """
    # --- Cursor compartido (con backup/forward) ---
    shared_starts = []
    pos = 0
    prev = 0
    for kind, payload in note_elems:
        if kind == "backup":
            pos -= payload
        elif kind == "forward":
            pos += payload
        else:  # nota
            n = payload
            if n["is_chord"]:
                shared_starts.append(prev)
            else:
                shared_starts.append(pos)
                prev = pos
                pos += n["dur_div"]

    # --- Cursor por voz ---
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

    # Longitud real del compás = la voz más "llena"
    measure_len = max(vc.values()) if vc else 0

    # Fin del contenido según el cursor compartido
    notes_only = [p for k, p in note_elems if k == "note"]
    shared_end = max((s + n["dur_div"] for s, n in zip(shared_starts, notes_only)),
                     default=0)

    if measure_len > 0 and shared_end <= measure_len + 1e-9:
        return shared_starts, measure_len
    return voice_starts, measure_len


def merge_musicxml_with_spatial_data(musicxml_path: str, spatial_json_path: str) -> dict:
    if not os.path.exists(spatial_json_path) or not os.path.exists(musicxml_path):
        print("Error: No se encontraron los archivos necesarios.")
        sys.exit(1)

    with open(spatial_json_path, "r", encoding="utf-8") as f:
        spatial_data = json.load(f)

    tree = ET.parse(musicxml_path)
    root = tree.getroot()

    current_divisions = 4  # por defecto (una negra)

    # ------------------------------------------------------------------ #
    # PASO 1: aplanar todas las notas de la obra con tiempo ABSOLUTO en negras,
    # para poder fusionar ligaduras aunque crucen la barra de compás.
    # ------------------------------------------------------------------ #
    flat_notes = []       # cada nota con su tiempo absoluto y su compás
    measure_meta = []     # por compás: (number, offset_abs_quarters, len_quarters)
    abs_offset = 0.0      # inicio absoluto del compás actual, en negras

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
                    parsed = _parse_note(element, current_divisions)
                    if parsed is not None:
                        note_elems.append(("note", parsed))

            starts_div, measure_len_div = _measure_start_times(note_elems, current_divisions)
            measure_len_q = measure_len_div / current_divisions

            notes_only = [p for k, p in note_elems if k == "note"]
            measure_note_indices = []
            for start_div, n in zip(starts_div, notes_only):
                rel_start_q = start_div / current_divisions
                dur_q = n["dur_div"] / current_divisions
                measure_note_indices.append(len(flat_notes))
                flat_notes.append({
                    "pitch": n["pitch"],
                    "rel_start_q": rel_start_q,          # inicio relativo dentro del compás
                    "abs_start_q": abs_offset + rel_start_q,
                    "dur_q": dur_q,
                    "voice": n["voice"],
                    "slur_starts": n["slur_starts"],
                    "slur_stops": n["slur_stops"],
                    "measure_pos": len(measure_meta),    # índice del compás en measure_meta
                    "removed": False,
                })

            measure_meta.append({
                "number": m_number,
                "offset_q": abs_offset,
                "len_q": measure_len_q,
                "note_indices": measure_note_indices,
            })
            abs_offset += measure_len_q

    # ------------------------------------------------------------------ #
    # PASO 2: fusión GLOBAL de ligaduras del mismo tono (cruza barras de compás).
    # Se empareja cada cierre con su apertura por (voz, tipo, número). Si son del
    # mismo tono, la nota de apertura se extiende hasta el final de la de cierre
    # (en tiempo absoluto) y la de cierre se elimina. La duración resultante puede
    # superar la longitud del compás: en la reproducción la nota simplemente suena
    # sostenida hacia el compás siguiente, que es justo lo que se busca.
    # ------------------------------------------------------------------ #
    open_starts = {}   # (voice, tag, num) -> índice en flat_notes de la nota base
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
                    target = j   # cadena de ligaduras: sigue colgando de la nota base
        for (tag, num) in n["slur_starts"]:
            open_starts[(n["voice"], tag, num)] = target

    # ------------------------------------------------------------------ #
    # PASO 3: reconstruir la info lógica por compás.
    # ------------------------------------------------------------------ #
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
                "tie_stop": False,  # ya resuelto por fusión; se mantiene por compatibilidad
            })
        preview = [x["pitch"] for x in notes_detail if x["pitch"] != "rest"]
        logical_measures.append({
            "measure_number": meta["number"],
            "measure_duration_quarters": meta["len_q"],  # longitud fija del compás
            "notes_preview": preview[:5],
            "notes_detail": notes_detail,
        })

    # ------------------------------------------------------------------ #
    # PASO 4: unir con los datos espaciales.
    # ------------------------------------------------------------------ #
    unified_score = {
        "document": spatial_data.get("document", "unknown"),
        "pages": []
    }

    for page in spatial_data.get("pages", []):
        page_measures = []
        for spatial_measure in page.get("measures", []):
            idx = spatial_measure["measure_index"] - 1
            logical_info = logical_measures[idx] if idx < len(logical_measures) else {
                "notes_preview": [], "notes_detail": [], "measure_duration_quarters": 0}

            unified_measure = {
                "measure_index": spatial_measure["measure_index"],
                "system_index": spatial_measure["system_index"],
                "logical_data": logical_info,
                "bounding_box": spatial_measure["bounding_box"]
            }
            page_measures.append(unified_measure)

        unified_score["pages"].append({
            "page_number": page["page_number"],
            "viewport_width": page.get("viewport_width"),
            "viewport_height": page.get("viewport_height"),
            "measures": page_measures
        })

    return unified_score


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--spatial", required=True)
    parser.add_argument("--musicxml", required=True)
    parser.add_argument("--output", default="unified_player_data.json")
    args = parser.parse_args()

    try:
        result = merge_musicxml_with_spatial_data(args.musicxml, args.spatial)
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=4, ensure_ascii=False)
        print(f"¡Éxito! Dataset unificado con rítmica absoluta exportado a: {args.output}")
    except Exception as e:
        print(f"Error fatal: {e}")
        raise