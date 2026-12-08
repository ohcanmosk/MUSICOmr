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
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter


# ======================================================================
# PARTE 1 — Lógica musical (idéntica a la que validamos en el reproductor)
# ======================================================================

def _staff_group(voice):
    """
    Convencion estandar de MusicXML para piano: las voces 1-4 son del pentagrama
    superior y las 5-8 del inferior.

    Importa porque homr parte una misma linea musical en varias voces (usa el
    numero de voz como indice de grupo de duraciones). Si tratamos cada voz por
    separado, un silencio que quedo en la voz 2 no retrasa a las notas de la voz 1
    del MISMO pentagrama, y las manos terminan sonando encimadas. Agrupando por
    pentagrama, la linea se reconstruye completa.
    """
    try:
        v = int(voice)
    except Exception:
        return "1"
    return str((v - 1) // 4 + 1)


# Duracion de cada figura, en negras
_TYPE_QUARTERS = {
    "breve": 8.0, "whole": 4.0, "half": 2.0, "quarter": 1.0, "eighth": 0.5,
    "16th": 0.25, "32nd": 0.125, "64th": 0.0625, "128th": 0.03125,
}


def _duration_from_type(element, divisions):
    """Duracion que le corresponde a la figura dibujada (type + puntillos)."""
    q = _TYPE_QUARTERS.get(element.findtext("type"), 0.0)
    if not q:
        return None
    dots = len(element.findall("dot"))
    factor = 1.0
    add = 0.5
    for _ in range(dots):
        factor += add
        add /= 2.0
    return q * factor * divisions


def _parse_note(element, divisions=1):
    pitch = element.find("pitch")
    rest = element.find("rest")
    if pitch is None and rest is None:
        return None

    is_chord = element.find("chord") is not None
    grace_tag = element.find("grace")
    is_grace = grace_tag is not None
    # slash="yes" = acciaccatura (adorno tachado). homr hoy no la distingue, pero
    # si el XML viene de otro lado (o homr lo agrega) ya queda contemplado.
    grace_slash = is_grace and grace_tag.get("slash") == "yes"
    dur_tag = element.find("duration")
    note_dur = int(dur_tag.text) if dur_tag is not None else 0
    voice = element.findtext("voice", "1")
    # <time-modification> = homr leyo un tresillo. A veces se equivoca: marca notas
    # sueltas como tresillo y quedan durando 2/3 de lo que deberian (suenan
    # aceleradas). Guardamos la duracion que corresponde a la figura para poder
    # revisarlo despues a nivel de compas.
    has_timemod = element.find("time-modification") is not None
    type_dur = _duration_from_type(element, divisions)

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
        "type_dur": type_dur,
        "has_timemod": has_timemod,
        "is_chord": is_chord,
        "is_grace": is_grace,
        "grace_slash": grace_slash,
        "dots": len(element.findall("dot")),
        "voice": voice,
        "slur_starts": slur_starts,
        "slur_stops": slur_stops,
    }


def _measure_start_times(note_elems, expected_len_div=None):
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
        v = _staff_group(n["voice"])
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
    voice_end = max((s + n["dur_div"] for s, n in zip(voice_starts, notes_only)),
                    default=0)

    # Si conocemos la duracion que DEBE tener el compas (por la indicacion de
    # compas: 3/8 -> 1.5 negras), elegimos la interpretacion que mejor se ajusta.
    # Es mucho mas confiable que el criterio anterior ("la que no se pase"), que
    # con partituras de varias voces podia comprimir o estirar el compas y hacer
    # que las notas sonaran apuradas.
    if expected_len_div:
        if abs(shared_end - expected_len_div) <= abs(voice_end - expected_len_div):
            return shared_starts, expected_len_div
        return voice_starts, expected_len_div

    if measure_len > 0 and shared_end <= measure_len + 1e-9:
        return shared_starts, measure_len
    return voice_starts, measure_len


def _comprimir_voces_desbordadas(note_elems, expected_len_div):
    """
    Si UNA voz sola dura mas que el compas, comprime sus notas para que entren.

    Pasa cuando homr lee mal la figura de un grupo rapido: por ejemplo 9 notas
    en un 3/8 que en la partitura son tresillos de semicorchea (o fusas) y homr
    las transcribe como semicorcheas comunes. El compas queda con 27/18 de
    contenido y las notas que sobran caen DESPUES de la barra: el reproductor
    las corta o las encima con el compas siguiente ("suenan menos notas de las
    que se ven"). Caso real: Para Elisa, M80-M83.

    Se mira cada numero de voz POR SEPARADO a proposito: una voz bien escrita
    nunca puede durar mas que el compas, asi que el desborde es un error seguro.
    En cambio, sumar las voces de un mismo pentagrama daria falsos desbordes
    con dos voces reales simultaneas.

    Solo se corrige si la voz desbordada es la unica de su pentagrama (si hay
    otras, no se sabe como se reparten el tiempo) y si el desborde es razonable
    (hasta 3 veces el compas; mas que eso es otro tipo de error). Modifica
    dur_div en el lugar. Devuelve True si comprimio algo.
    """
    if not expected_len_div:
        return False
    totales = {}
    voces_por_pentagrama = {}
    for kind, n in note_elems:
        if kind != "note":
            continue
        voces_por_pentagrama.setdefault(_staff_group(n["voice"]), set()).add(n["voice"])
        if not n["is_chord"]:
            totales[n["voice"]] = totales.get(n["voice"], 0) + n["dur_div"]

    comprimio = False
    for voz, total in totales.items():
        if not (expected_len_div * 1.05 < total <= expected_len_div * 3):
            continue
        if len(voces_por_pentagrama[_staff_group(voz)]) != 1:
            continue
        factor = expected_len_div / total
        for kind, n in note_elems:
            if kind == "note" and n["voice"] == voz:
                n["dur_div"] = n["dur_div"] * factor
        comprimio = True
    return comprimio


def _build_note_elems(measure, divisions):
    """Aplana un <measure> en la secuencia (kind, payload) que espera
    _measure_start_times: ("backup"|"forward", duracion) o ("note", nota_parseada).
    Compartido entre extract_logical_measures y _infer_time_signature_corrections
    para que ambos vean exactamente la misma partitura."""
    note_elems = []
    for element in measure:
        if element.tag == "backup":
            note_elems.append(("backup", int(element.find("duration").text)))
        elif element.tag == "forward":
            note_elems.append(("forward", int(element.find("duration").text)))
        elif element.tag == "note":
            parsed = _parse_note(element, divisions)
            if parsed is not None:
                note_elems.append(("note", parsed))
    return note_elems


def _infer_time_signature_corrections(root):
    """
    Detecta indicaciones de compás que homr transcribió mal -- por ejemplo,
    leer "10/8" donde la partitura dice "12/8" -- y devuelve cuántas negras
    debería durar cada compás en su lugar.

    homr lee la indicación de compás UNA sola vez (o una vez por cambio de
    compás real); si se equivoca en ese símbolo, el error contamina la
    reconciliación de TODOS los compases de esa región (selección entre
    cursor compartido/por voz, corrección de tresillos mal detectados: ver
    _measure_start_times y el bloque "Tresillos mal detectados" más abajo),
    aunque el resto de cada compás se haya transcrito bien.

    La music_xml_generator.py ya expone el mismo "expected_len_div" para
    resolver esa selección; acá lo tratamos como una HIPÓTESIS, no un hecho:
    medimos cuánto dura cada compás de forma natural -- sin asumir ninguna
    indicación de compás, dejando que el cursor por voz complete lo que el
    compás realmente contiene (_measure_start_times con expected_len_div=None)
    -- y comparamos el valor más frecuente contra lo que declara el XML. La
    mayoría de los compases de una partitura están completos (sin silencios
    finales largos), así que si la indicación de compás fuera correcta, la
    duración natural DEBERÍA coincidir con ella en la mayoría de los compases.
    Si en cambio la mayoría coincide con OTRO valor, la indicación de compás
    está mal leída.

    Es deliberadamente conservador (exige una mayoría aplastante y pocos
    compases a favor del valor declarado) para no "corregir" una indicación
    de compás que sí es correcta solo porque la pieza tiene mucho silencio o
    muchas ligaduras que acortan legítimamente varios compases.

    Devuelve {region_idx: negras_por_compás_corregidas}, con una entrada SOLO
    para las regiones (tramos entre una indicación de compás y la siguiente)
    donde conviene corregir. Las regiones ausentes usan la indicación del XML
    tal cual. No modifica el XML: la corrección es solo para el cálculo
    interno de duración/tresillos de extract_logical_measures.
    """
    current_divisions = 4
    region_idx = -1
    region_declared: dict[int, float] = {}
    region_natural: dict[int, list] = {}

    for part in root.findall(".//part"):
        for measure in part.findall("measure"):
            div_tag = measure.find(".//divisions")
            if div_tag is not None:
                current_divisions = int(div_tag.text)
            time_tag = measure.find(".//time")
            if time_tag is not None:
                try:
                    beats = int(time_tag.findtext("beats"))
                    beat_type = int(time_tag.findtext("beat-type"))
                    region_idx += 1
                    region_declared[region_idx] = beats * (4.0 / beat_type)
                except Exception:
                    pass

            if region_idx < 0 or not measure.findall("note") or current_divisions <= 0:
                continue

            note_elems = _build_note_elems(measure, current_divisions)
            if not note_elems:
                continue
            _, natural_div = _measure_start_times(note_elems, expected_len_div=None)
            natural_q = round(natural_div / current_divisions, 3)
            region_natural.setdefault(region_idx, []).append(natural_q)

    corrections: dict[int, float] = {}
    for r_idx, lengths in region_natural.items():
        declared = region_declared.get(r_idx)
        if declared is None or len(lengths) < 4:
            continue  # muy pocos compases para confiar en una moda
        declared = round(declared, 3)
        counts = Counter(lengths)
        winner_q, winner_n = counts.most_common(1)[0]
        declared_n = counts.get(declared, 0)
        dominant = winner_n >= max(3, len(lengths) * 0.6)
        declared_is_minority = declared_n <= len(lengths) * 0.15
        if winner_q != declared and dominant and declared_is_minority:
            corrections[r_idx] = winner_q
    return corrections


def _marcas_de_barras(measure):
    """
    Repeticiones y casillas de un compas, separadas por lado:
    izquierda = {"repeat_start", "ending_start": [nros]};
    derecha = {"repeat_end": veces, "ending_stop"}.
    """
    izq, der = {}, {}
    for b in measure.findall("barline"):
        lado = der if b.get("location", "right") == "right" else izq
        r = b.find("repeat")
        if r is not None:
            if r.get("direction") == "forward":
                izq["repeat_start"] = True
            else:
                try:
                    lado_veces = int(r.get("times", "2"))
                except ValueError:
                    lado_veces = 2
                der["repeat_end"] = max(2, lado_veces)
        e = b.find("ending")
        if e is not None:
            tipo = e.get("type")
            if tipo == "start":
                nros = [int(x) for x in re.findall(r"\d+", e.get("number", "1"))] or [1]
                izq["ending_start"] = nros
            elif tipo in ("stop", "discontinue"):
                der["ending_stop"] = True
    return izq, der


def _asignar_casillas(measure_meta):
    """Cada compas dentro de una casilla 1a/2a recibe sus numeros ("ending")."""
    actual = None
    for meta in measure_meta:
        marcas = meta.get("marcas", {})
        if "ending_start" in marcas:
            actual = marcas["ending_start"]
        if actual:
            meta["marcas"]["ending"] = actual
        if marcas.get("ending_stop"):
            actual = None


def extract_logical_measures(musicxml_path):
    """Devuelve la lista de compases lógicos (notas + tiempos + duración de compás)."""
    tree = ET.parse(musicxml_path)
    root = tree.getroot()
    current_divisions = 4

    # Corrige indicaciones de compas mal leidas por homr (ver docstring de
    # _infer_time_signature_corrections), ANTES de procesar los compases de verdad.
    time_sig_corrections = _infer_time_signature_corrections(root)

    flat_notes = []
    measure_meta = []
    abs_offset = 0.0
    beats = None
    beat_type = None
    system_idx = 0
    region_idx = -1
    izq_pendiente = {}   # marcas izquierdas de un compas vacio salteado -> al siguiente

    for part in root.findall(".//part"):
        for measure in part.findall("measure"):
            # <print new-system="yes"> marca el comienzo de un renglon. Nos permite
            # emparejar los compases del XML con los de la imagen SISTEMA POR
            # SISTEMA, en vez de una sola fila global donde un error de mas o de
            # menos corre todo lo que viene despues.
            pr = measure.find("print")
            if pr is not None and pr.get("new-system") == "yes":
                system_idx += 1
            # Compases ARTIFICIALES: homr crea compases que solo contienen un
            # <barline> (la marca de fin de casilla de 1a/2a vez o una repeticion),
            # sin ninguna nota. No existen en la partitura: suenan como un silencio
            # fantasma y, como el compas N del XML se empareja con el compas N de la
            # imagen, corren TODO lo que viene despues un lugar.
            izq, der = _marcas_de_barras(measure)
            if not measure.findall("note"):
                # Sus marcas no se pierden (XML de versiones viejas, que dejaban la
                # casilla o la repeticion en un compas vacio aparte): las de la
                # derecha van al compas anterior y las de la izquierda al siguiente.
                if der and measure_meta:
                    measure_meta[-1].setdefault("marcas", {}).update(der)
                izq_pendiente.update(izq)
                continue
            if izq_pendiente:
                izq = {**izq_pendiente, **izq}
                izq_pendiente = {}

            m_number = measure.get("number")
            div_tag = measure.find(".//divisions")
            if div_tag is not None:
                current_divisions = int(div_tag.text)

            # Indicacion de compas (se arrastra hasta que cambie). region_idx debe
            # incrementarse en la MISMA condicion que en
            # _infer_time_signature_corrections para que las regiones coincidan.
            time_tag = measure.find(".//time")
            if time_tag is not None:
                try:
                    beats = int(time_tag.findtext("beats"))
                    beat_type = int(time_tag.findtext("beat-type"))
                    region_idx += 1
                except Exception:
                    pass
            expected_len_div = None
            if beats and beat_type:
                # duracion del compas en divisiones: 3/8 -> 3 * (4/8) negras
                expected_len_div = beats * (4.0 / beat_type) * current_divisions
            corrected_q = time_sig_corrections.get(region_idx)
            if corrected_q is not None:
                expected_len_div = corrected_q * current_divisions

            note_elems = _build_note_elems(measure, current_divisions)

            # --- Tresillos mal detectados ---
            # Si al reemplazar la duracion de las notas marcadas como tresillo por
            # la que corresponde a su figura, el compas cierra MEJOR con la
            # indicacion de compas, es que el tresillo era falso. Solo se corrige
            # cuando mejora: si el tresillo es real, no se toca nada.
            if expected_len_div and any(
                p.get("has_timemod") and p.get("type_dur")
                for k, p in note_elems if k == "note"
            ):
                def _voice_totals(usar_figura):
                    vc = {}
                    for k, n in note_elems:
                        if k != "note" or n["is_chord"]:
                            continue
                        d = n["dur_div"]
                        if usar_figura and n.get("has_timemod") and n.get("type_dur"):
                            d = n["type_dur"]
                        g = _staff_group(n["voice"])
                        vc[g] = vc.get(g, 0) + d
                    return vc

                def _score(usar_figura):
                    """Cuantas voces cierran EXACTO el compas, y que tan cerca queda."""
                    vc = _voice_totals(usar_figura)
                    if not vc:
                        return (0, 0.0)
                    exactas = sum(
                        1 for tot in vc.values()
                        if abs(tot - expected_len_div) < 0.01
                    )
                    cercania = -min(abs(tot - expected_len_div) for tot in vc.values())
                    return (exactas, cercania)

                # Se corrige solo si tratar los tresillos como figuras normales hace
                # que MAS voces cierren exacto (o queden mas cerca). Si el tresillo
                # es real, esta comparacion lo deja intacto.
                if _score(True) > _score(False):
                    for k, n in note_elems:
                        if k == "note" and n.get("has_timemod") and n.get("type_dur"):
                            n["dur_div"] = n["type_dur"]

            # --- Voces que no entran en el compas --- (ver _comprimir_voces_desbordadas)
            # Si se comprimio una voz, los <backup> del XML ya no cuadran con las
            # nuevas duraciones: el cursor compartido quedaria desfasado, asi que
            # se usa el cursor por voz (que no depende de los backups).
            if _comprimir_voces_desbordadas(note_elems, expected_len_div):
                note_elems = [e for e in note_elems if e[0] == "note"]

            starts_div, measure_len_div = _measure_start_times(note_elems, expected_len_div)

            # --- Compas de anacrusa ---
            # El primer compas suele ser incompleto (anacrusa). Forzarlo a la
            # duracion completa le agrega un silencio al final y retrasa TODA la
            # obra; por eso, si el contenido es mas corto, se respeta su largo real.
            notes_only_tmp = [p for k, p in note_elems if k == "note"]
            content_end = max(
                (st + n["dur_div"] for st, n in zip(starts_div, notes_only_tmp)),
                default=0,
            )
            if (
                len(measure_meta) == 0
                and expected_len_div
                and 0 < content_end < expected_len_div * 0.95
            ):
                measure_len_div = content_end
            measure_len_q = measure_len_div / current_divisions
            notes_only = [p for k, p in note_elems if k == "note"]

            # Notas de adorno (<grace/>): no tienen <duration>, asi que el compas
            # cierra sin ellas (duracion 0, mismo instante que la nota principal).
            # Aca NO se les inventa tiempo: solo se vincula cada grupo de adornos
            # con su nota principal (la siguiente nota real de la misma voz, mas
            # los acordes que la acompanan) y se anota la figura dibujada. Cuanto
            # suenan y de donde sale ese tiempo lo decide el reproductor (segun la
            # configuracion "Adornos" que puede cambiar el usuario).
            grace_info = [None] * len(notes_only)
            group_id = 0
            gi = 0
            while gi < len(notes_only):
                if not notes_only[gi].get("is_grace"):
                    gi += 1
                    continue
                gj = gi
                steps = []  # paso de cada adorno del grupo (los acordes comparten paso)
                while gj < len(notes_only) and notes_only[gj].get("is_grace"):
                    if notes_only[gj]["is_chord"] and steps:
                        steps.append(steps[-1])
                    else:
                        steps.append(steps[-1] + 1 if steps else 0)
                    gj += 1
                n_steps = steps[-1] + 1
                group_id += 1
                for off, st in enumerate(steps):
                    g = notes_only[gi + off]
                    grace_info[gi + off] = {
                        "grace_group": group_id,
                        "grace_pos": n_steps - st,       # 1 = el mas cercano a la principal
                        "grace_count": n_steps,
                        "grace_type_q": (g.get("type_dur") or 0) / current_divisions,
                        "grace_slash": bool(g.get("grace_slash")),
                    }
                voice = notes_only[gi]["voice"]
                for k in range(gj, len(notes_only)):
                    nk = notes_only[k]
                    if nk.get("is_grace") or nk["is_chord"] or nk["voice"] != voice:
                        continue
                    if nk["pitch"] != "rest":
                        grace_info[k] = {"principal_of": group_id, "principal_dots": nk["dots"]}
                        m = k + 1
                        while (m < len(notes_only) and notes_only[m]["is_chord"]
                               and not notes_only[m].get("is_grace")):
                            grace_info[m] = {"principal_of": group_id,
                                             "principal_dots": nk["dots"]}
                            m += 1
                    break
                gi = gj

            note_indices = []
            for idx_n, (start_div, n) in enumerate(zip(starts_div, notes_only)):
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
                    "grace_info": grace_info[idx_n],
                    "removed": False,
                })

            measure_meta.append({
                "number": m_number,
                "system": system_idx,
                "len_q": measure_len_q,
                "note_indices": note_indices,
                "marcas": {**izq, **der},
            })
            abs_offset += measure_len_q

    _asignar_casillas(measure_meta)

    # Fusión global de ligaduras del mismo tono (cruza barras)
    open_starts = {}
    for i, n in enumerate(flat_notes):
        if n["pitch"] == "rest":
            continue
        target = i
        for (tag, num) in n["slur_stops"]:
            key = (_staff_group(n["voice"]), tag, num)
            if key in open_starts:
                j = open_starts.pop(key)
                base = flat_notes[j]
                # Una ligadura de PROLONGACION une notas del mismo tono y CONTIGUAS:
                # la segunda empieza exactamente donde termina la primera. Un <slur>
                # de fraseo, en cambio, puede abarcar VARIAS notas y casualmente
                # empezar y terminar en el mismo tono; si lo fusionaramos, la primera
                # nota se estiraria sobre todo el tramo y el compas suena apurado o
                # directamente mudo. Por eso exigimos tambien contiguidad temporal.
                same_pitch = base["pitch"] == n["pitch"]
                contiguous = abs(
                    (base["abs_start_q"] + base["dur_q"]) - n["abs_start_q"]
                ) < 1e-6
                if same_pitch and contiguous:
                    new_abs_end = n["abs_start_q"] + n["dur_q"]
                    base["dur_q"] = new_abs_end - base["abs_start_q"]
                    n["removed"] = True
                    target = j
        for (tag, num) in n["slur_starts"]:
            open_starts[(_staff_group(n["voice"]), tag, num)] = target

    logical_measures = []
    for meta in measure_meta:
        notes_detail = []
        for gi in meta["note_indices"]:
            n = flat_notes[gi]
            if n["removed"]:
                continue
            detail = {
                "pitch": n["pitch"],
                "time_quarters": n["rel_start_q"],
                "dur_quarters": n["dur_q"],
                "tie_stop": False,
                # Pentagrama ("1" = superior): el reproductor lo usa para el 8va,
                # que se aplica solo al pentagrama de arriba.
                "staff": _staff_group(n["voice"]),
            }
            if n.get("grace_info"):
                detail.update(n["grace_info"])
            notes_detail.append(detail)
        preview = [x["pitch"] for x in notes_detail if x["pitch"] != "rest"]
        lm = {
            "measure_number": meta["number"],
            "system": meta.get("system", 0),
            "measure_duration_quarters": meta["len_q"],
            "notes_preview": preview[:5],
            "notes_detail": notes_detail,
        }
        # Repeticiones (las usa el reproductor para el orden de "Hasta el final")
        marcas = meta.get("marcas", {})
        for clave in ("repeat_start", "repeat_end", "ending", "ending_stop"):
            if marcas.get(clave):
                lm[clave] = marcas[clave]
        logical_measures.append(lm)
    return logical_measures


# ======================================================================
# PARTE 2 — Coordenadas (la parte que depende del formato de homr)
# ======================================================================

def _barline_bbox_from_coords(entry):
    """
    Convierte una entrada de output_coordinates.json (el bbox de la BARRA de compás
    que exporta homr) en un rectángulo axis-aligned {x, y, width, height}.

    Formato real de homr (RotatedBoundingBox), tal como lo exporta el
    export_measure_coordinates corregido:
        {
          "center": [cx, cy],
          "size":   [w, h],
          "angle":  grados,
          "corners": {"top_left":[x,y], "top_right":[...], "bottom_left":[...], "bottom_right":[...]}
        }

    Estrategia: si están las 4 esquinas, tomamos su caja contenedora (robusto a
    rotación). Si no, reconstruimos desde center + size. Se mantiene compatibilidad
    con el formato viejo (x/y/size) por si quedara algún JSON anterior.
    """
    # 1) Preferimos las esquinas (definen la caja sin ambigüedad)
    corners = entry.get("corners")
    if isinstance(corners, dict):
        pts = [corners.get(k) for k in ("top_left", "top_right", "bottom_left", "bottom_right")]
        pts = [p for p in pts if isinstance(p, (list, tuple)) and len(p) >= 2]
        if len(pts) >= 2:
            xs = [float(p[0]) for p in pts]
            ys = [float(p[1]) for p in pts]
            return {"x": min(xs), "y": min(ys),
                    "width": max(xs) - min(xs), "height": max(ys) - min(ys)}

    # 2) center + size
    center = entry.get("center")
    size = entry.get("size")
    if isinstance(center, (list, tuple)) and isinstance(size, (list, tuple)) \
            and len(center) >= 2 and len(size) >= 2:
        cx, cy = float(center[0]), float(center[1])
        w, h = abs(float(size[0])), abs(float(size[1]))
        return {"x": cx - w / 2.0, "y": cy - h / 2.0, "width": w, "height": h}

    # 3) compatibilidad con formato viejo (x/y escalares + size)
    def _num(v, default=0.0):
        try:
            return float(v)
        except Exception:
            return default
    if isinstance(size, (list, tuple)) and len(size) >= 2:
        cx, cy = _num(entry.get("x")), _num(entry.get("y"))
        w, h = abs(_num(size[0], 4.0)), abs(_num(size[1], 40.0))
        return {"x": cx - w / 2.0, "y": cy - h / 2.0, "width": w, "height": h}

    # 4) sin datos utilizables
    return {"x": 0.0, "y": 0.0, "width": 0.0, "height": 0.0}


_LAST_COORDS_VERSION = ["sin-version"]


def load_measure_rects(coords_path):
    """
    Lee un archivo de coordenadas y devuelve (rects, image_w, image_h) donde
    rects = {indice_local: {x, y, width, height}}.

    Soporta dos formatos:
      - "measures_v1": rectangulos de compas ya calculados por homr
        (measure_geometry.export_measure_geometry). Es el formato actual.
      - formato viejo: un dict {numero_de_compas: bbox_de_la_BARRA}, del que hay
        que reconstruir los rectangulos entre barras.
    """
    with open(coords_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    # Formato actual: rectangulos listos
    if isinstance(data, dict) and data.get("format") == "measures_v1":
        _LAST_COORDS_VERSION[0] = "{} ({})".format(
            data.get("version", "sin-version"), data.get("fuente", "?"))
        rects = {}
        for m in data.get("measures", []):
            rects[int(m["index"])] = {
                "x": float(m["x"]), "y": float(m["y"]),
                "width": float(m["width"]), "height": float(m["height"]),
                "system": int(m.get("system", 0)),
            }
        return rects, data.get("image_width"), data.get("image_height")

    # Formato viejo: bboxes de barras -> reconstruir rectangulos
    return build_measure_rects(data), None, None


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

    # Ancho típico entre barras consecutivas del MISMO renglón (para estimar el
    # borde izquierdo del primer compás de cada sistema).
    gaps = []
    for i in range(1, len(barlines)):
        prev = barlines[i - 1][1]
        cur = barlines[i][1]
        same_row = abs((cur["y"] + cur["height"] / 2) - (prev["y"] + prev["height"] / 2)) <= cur["height"] * 0.6
        gap = (cur["x"] + cur["width"]) - (prev["x"] + prev["width"])
        if same_row and gap > 0:
            gaps.append(gap)
    typical_gap = (sorted(gaps)[len(gaps) // 2] if gaps else 160.0)  # mediana

    rects = {}
    prev_right = None
    prev_y_center = None
    for (num, bl) in barlines:
        right = bl["x"] + bl["width"]
        y = bl["y"]
        h = bl["height"]
        y_center = y + h / 2.0

        # ¿Cambió de sistema/renglón? (salto vertical grande respecto a la barra previa)
        new_system = prev_y_center is None or abs(y_center - prev_y_center) > h * 0.6

        if new_system or prev_right is None or prev_right > right:
            # Primer compás del sistema: no hay barra izquierda. Estimamos el borde
            # izquierdo restando el ancho típico de compás (deja lugar a la clave).
            left = bl["x"] - typical_gap
        else:
            left = prev_right

        rects[num] = {
            "x": float(left),
            "y": float(y),
            "width": float(max(1.0, right - left)),
            "height": float(h),
        }
        prev_right = right
        prev_y_center = y_center
    return rects


# ======================================================================
# PARTE 3 - Ensamblado del dataset del reproductor (MULTIPAGINA)
# ======================================================================
#
# Modelo de datos que consume player.html:
#
#   {
#     "document": "...",
#     "measures": [ {"measure_index": 1, "logical_data": {...}}, ... ],   # TODOS
#     "pages": [
#        {"page_number": 1, "image": "score_p1.png",
#         "viewport_width": W, "viewport_height": H,
#         "boxes": [ {"measure_index": 1, "bounding_box": {...}}, ... ]}
#     ]
#   }
#
# Las notas viven UNA sola vez en "measures" (evita duplicar JSON pesado) y cada
# pagina solo aporta la posicion de los compases que caen en ella.
#
# Numeracion: el .musicxml final (mergeado) numera los compases de corrido, pero
# el .coords.json de cada pagina empieza en 1. Por eso se acumula un offset por
# pagina segun cuantos compases aporto la anterior.


def _flatten_rects(page_rects):
    """
    Aplana los rectangulos de todas las paginas en orden de lectura.

    NO se ajusta ni se fusiona nada aca. Antes habia dos reglas que "corregian" la
    cantidad de compases mirando el ANCHO (absorber el mas angosto hasta que la
    cuenta coincidiera con el MusicXML, y unir el primer tramo de cada sistema).
    El ancho de un compas no dice nada sobre si hay una barra: esas reglas fusionaban
    compases legitimos y, peor, hacian que un compas duplicado en un lado y dos
    compases fusionados en otro se compensaran, dando un total correcto que ocultaba
    los dos errores. La deteccion tiene que ser correcta por si misma.
    """
    flat = []
    for pi, rects in enumerate(page_rects):
        for _, r in rects:
            flat.append([pi, dict(r)])
    return flat


def build_player_data(musicxml_path, pages=None):
    """
    musicxml_path: el .musicxml (puede ser el mergeado de varias paginas)
    pages: lista de dicts, en orden de pagina:
        {"image_name": "score_p1.png" | None,
         "coords_path": "/ruta/....coords.json" | None,
         "viewport_width": int | None,
         "viewport_height": int | None}
    """
    logical = extract_logical_measures(musicxml_path)

    measures = [
        {"measure_index": i + 1, "logical_data": lm}
        for i, lm in enumerate(logical)
    ]

    # 1) cargar los rectangulos de cada pagina
    page_rects = []
    page_meta = []
    for pnum, page in enumerate(pages or [], start=1):
        coords_path = page.get("coords_path")
        rects = {}
        vw = page.get("viewport_width")
        vh = page.get("viewport_height")
        if coords_path and os.path.exists(coords_path):
            try:
                rects, cw, ch = load_measure_rects(coords_path)
                if cw and ch:
                    vw, vh = cw, ch
            except Exception:
                rects = {}
        ordered = [(k, rects[k]) for k in sorted(rects)]
        page_rects.append(ordered)
        page_meta.append({
            "page_number": pnum,
            "image": page.get("image_name"),
            "viewport_width": vw,
            "viewport_height": vh,
        })

    # 2) Emparejar los compases de la IMAGEN con los del MUSICXML.
    #
    # Son dos detectores independientes: el visual (barras detectadas sobre la
    # imagen) y el transformer (que emite un token "barline" por compas). Pueden
    # discrepar. Si se emparejan en una sola fila global, un compas de mas o de
    # menos en un renglon CORRE todos los siguientes y la partitura entera queda
    # desfasada respecto de lo que suena.
    #
    # El MusicXML marca donde arranca cada renglon con <print new-system="yes">, y
    # la geometria sabe a que sistema pertenece cada rectangulo. Emparejando
    # SISTEMA POR SISTEMA, un error queda contenido en su propio renglon y no
    # arrastra al resto.
    flat = _flatten_rects(page_rects)

    # sistemas visuales, en orden de lectura (el indice de sistema se reinicia en
    # cada pagina, asi que se arma una numeracion global)
    vis_systems = []
    ultimo = None
    for pi, r in flat:
        clave = (pi, r.get("system", 0))
        if clave != ultimo:
            vis_systems.append([])
            ultimo = clave
        vis_systems[-1].append((pi, r))

    # sistemas del MusicXML
    xml_systems = {}
    for m in measures:
        xml_systems.setdefault(m["logical_data"].get("system", 0), []).append(m["measure_index"])
    xml_systems = [xml_systems[k] for k in sorted(xml_systems)]

    boxes_by_page = {}
    huerfanos = 0
    if len(vis_systems) == len(xml_systems) and vis_systems:
        # Caso bueno: misma cantidad de renglones -> se empareja dentro de cada uno
        for vis, idxs in zip(vis_systems, xml_systems):
            for i, (pi, r) in enumerate(vis):
                # Si el renglon tiene MAS rectangulos que compases en el XML, los
                # sobrantes se enganchan al ULTIMO compas del renglon en vez de
                # descartarse.
                #
                # Antes esto era un zip(vis, idxs), que corta al mas corto y tiraba
                # los rectangulos sobrantes EN SILENCIO: quedaban dibujados sobre la
                # partitura pero sin caja asociada, o sea muertos -- no se podian
                # tocar ni se pintaban al reproducir (el "compas huerfano"). Encima
                # el contador "imagen" del diagnostico se calcula DESPUES de esta
                # poda, asi que informaba 105 cuando la deteccion visual habia
                # encontrado 106, y las dos cifras no se podian conciliar mirando
                # el JSON.
                #
                # Pasa cuando el transformer (TrOMR) fusiona dos compases que la
                # deteccion visual sí separa: caso real en paraelisa1, renglon
                # M48..M53, donde la imagen ve 7 compases y el MusicXML trae 6.
                if i < len(idxs):
                    midx = idxs[i]
                else:
                    if not idxs:
                        continue
                    midx = idxs[-1]
                    huerfanos += 1
                boxes_by_page.setdefault(pi, []).append({
                    "measure_index": midx,
                    "bounding_box": r,
                })
        modo = "por-sistema"
    else:
        # No coincide la cantidad de renglones: se cae al emparejado secuencial
        for gi, (pi, r) in enumerate(flat, start=1):
            if gi > len(measures):
                break
            boxes_by_page.setdefault(pi, []).append({
                "measure_index": gi,
                "bounding_box": r,
            })
        modo = "secuencial"

    out_pages = []
    for pi, meta in enumerate(page_meta):
        out_pages.append({
            "page_number": meta["page_number"],
            "image": meta["image"],
            "viewport_width": meta["viewport_width"],
            "viewport_height": meta["viewport_height"],
            "boxes": boxes_by_page.get(pi, []),
        })

    detectados = sum(len(p["boxes"]) for p in out_pages)
    return {
        "document": os.path.basename(musicxml_path),
        "measures": measures,
        "pages": out_pages,
        # Diagnostico visible en el reproductor: permite ver de un vistazo si la
        # deteccion visual y el MusicXML coinciden, y que version de la geometria
        # genero las coordenadas.
        "diag": {
            "detectados": detectados,
            "en_xml": len(measures),
            "geom": _LAST_COORDS_VERSION[0],
            "sistemas": "{}/{}".format(len(vis_systems), len(xml_systems)),
            "modo": modo,
            # Rectangulos de la imagen que no tienen un compas propio en el
            # MusicXML (el transformer fusiono dos compases que la deteccion
            # visual sí separa). Se enganchan al ultimo compas del renglon; se
            # informa aca para que la diferencia quede a la vista en vez de
            # aparecer como un compas que no responde al toque.
            "huerfanos": huerfanos,
        },
    }


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--musicxml", required=True)
    p.add_argument("--coordinates", default=None)
    p.add_argument("--image", default=None)
    p.add_argument("--output", default="unified_player_data.json")
    args = p.parse_args()
    pages = [{"image_name": args.image, "coords_path": args.coordinates,
              "viewport_width": None, "viewport_height": None}]
    data = build_player_data(args.musicxml, pages)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    print("Escrito:", args.output)
