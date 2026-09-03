"""
measure_geometry.py
-------------------
Exporta la geometria de los compases (rectangulos) para el reproductor visual,
usando la deteccion de barras de compas que YA hace homr.

POR QUE ASI:
  El generador de MusicXML trabaja con los tokens que devuelve el transformer
  (TrOMR): objetos con un atributo .rhythm ("barline", "note...", "clef...") y
  SIN informacion de posicion. La geometria se pierde antes, cuando homr recorta
  cada pentagrama y se lo pasa al transformer. Por eso intentar exportar
  coordenadas desde music_xml_generator nunca funciona: ahi ya no existen.

  Las coordenadas SI existen en homr/main.py -> detect_staffs_in_image():
    - bar_line_boxes = detect_bar_lines(...)   (RotatedBoundingBox, coords reales)
    - multi_staffs                              (sistemas, con min_x/max_x/min_y/max_y)
  Este modulo se engancha ahi.

DETALLE CRITICO DE COORDENADAS:
  homr hace autocrop() + resize_image() sobre la imagen de entrada, y ademas la
  segmentacion devuelve otro tamanio. Las coordenadas detectadas viven en el
  espacio de `predictions.original`, NO en el de la imagen que subio el usuario.
  Por eso este modulo guarda TAMBIEN esa imagen: asi los rectangulos calzan 1:1.
"""

import json
import os


def _system_info(multi_staff):
    """
    Caja del sistema, el rango vertical de cada pentagrama y los objetos Staff.

    Se guardan los Staff porque tienen get_at(x): devuelve las 5 lineas del
    pentagrama EN ESA x. Los extremos globales min_y/max_y no sirven para validar
    una barra: si el pentagrama esta inclinado o combado, ese rango es mas alto que
    el pentagrama real en cualquier x concreta, y las barras verdaderas fallan el
    control de cobertura.
    """
    staffs, objs = [], []
    for st in multi_staff.staffs:
        try:
            staffs.append((float(st.min_y), float(st.max_y),
                           float(st.min_x), float(st.max_x)))
            objs.append(st)
        except Exception:
            continue
    if not staffs:
        return None
    return {
        "min_x": min(s[2] for s in staffs),
        "max_x": max(s[3] for s in staffs),
        "min_y": min(s[0] for s in staffs),
        "max_y": max(s[1] for s in staffs),
        # staffs y staff_objs quedan en el MISMO orden (de arriba hacia abajo)
        "staffs": [r for r, _ in sorted(zip([(s[0], s[1]) for s in staffs], range(len(objs))))],
        "staff_objs": [objs[i] for _, i in sorted(zip([(s[0], s[1]) for s in staffs], range(len(objs))))],
    }


def _spans_at(objs, x, fallback):
    """
    Extension vertical de CADA pentagrama en la x dada.

    Devuelve una entrada por pentagrama real: si un Staff trae 10 lineas (sistema
    de piano completo en un solo objeto), se parte en sus dos pentagramas.
    """
    spans = []
    for obj in objs or []:
        try:
            point = obj.get_at(x)
            if point is not None:
                grupos = _line_groups(point.y)
                if grupos:
                    spans.extend(grupos)
                    continue
        except Exception:
            pass
        try:
            spans.append((float(obj.min_y), float(obj.max_y)))
        except Exception:
            pass
    if not spans:
        spans = list(fallback)
    return sorted(spans)


def _line_groups(ys):
    """
    Parte una lista de lineas en grupos de 5: un pentagrama cada uno.

    Un Staff de homr puede contener 10 lineas (o mas): StaffPoint acepta multiplos
    de 5 y Staff.merge() une pentagramas. O sea que UN objeto Staff puede ser el
    sistema de piano COMPLETO, con sus dos pentagramas adentro. Sin separarlos,
    "el alto del pentagrama" pasa a ser el sistema entero y una barra que cubre un
    pentagrama parece cubrir solo un tercio.
    """
    ys = sorted(float(v) for v in ys)
    return [(ys[i * 5], ys[i * 5 + 4]) for i in range(len(ys) // 5)]


def _average_unit(multi_staffs):
    """
    Espacio entre lineas del pentagrama.

    NO se usa staff.average_unit_size directamente: cuando el Staff tiene 10 lineas
    ese promedio incluye el hueco entre los dos pentagramas y queda inflado ~40%.
    Se mide dentro de cada grupo de 5 lineas.
    """
    units = []
    for ms in multi_staffs:
        for st in ms.staffs:
            medido = False
            try:
                grid = getattr(st, "grid", None)
                if grid:
                    p = grid[len(grid) // 2]
                    ys = sorted(float(v) for v in p.y)
                    for i in range(len(ys) // 5):
                        grupo = ys[i * 5:(i + 1) * 5]
                        difs = [b - a for a, b in zip(grupo, grupo[1:])]
                        if difs:
                            units.append(sum(difs) / len(difs))
                            medido = True
            except Exception:
                pass
            if not medido:
                try:
                    units.append(float(st.average_unit_size))
                except Exception:
                    pass
    if not units:
        return 10.0
    units.sort()
    return units[len(units) // 2]


def _merge_double_bars(xs, unit):
    """
    Une lineas que son la MISMA barra: las de repeticion (||: :||) y las dobles de
    fin de seccion son dos trazos separados por uno o dos espacios de pentagrama.

    El umbral es GEOMETRICO y absoluto (se mide en espacios de pentagrama), NO
    relativo al ancho de los compases. El ancho de un compas no dice nada sobre si
    hay una barra: usarlo como criterio hacia que compases angostos legitimos se
    fusionaran con el vecino.
    """
    if len(xs) < 2:
        return list(xs)
    thr = unit * 2.0          # dos espacios de pentagrama
    out = []
    for v in sorted(xs):
        if out and (v - out[-1]) < thr:
            out[-1] = (out[-1] + v) / 2.0
        else:
            out.append(v)
    return out


_FUENTE = set()   # de donde salieron las barras: "homr" y/o "geometrica"

# Traza de diagnostico: por cada columna candidata evaluada, que evidencia
# tenia (tramos, cobertura por pentagrama, huecos). Se vuelca al .coords.json
# para poder explicar una barra fantasma mirando el JSON, en vez de deducirla.
_TRAZAS = []


def _binarizar(image):
    """
    Binariza la imagen UNA sola vez: devuelve una matriz donde !=0 es tinta.

    Se usa para verificar las barras contra la imagen REAL en vez de deducirlas
    de las cajas que devuelve la segmentacion. Esas cajas salen de la capa de
    "plicas y silencios" de homr, donde una plica y una barra son practicamente
    iguales; la unica forma de distinguirlas sin ambiguedad es mirar la tinta.
    """
    try:
        import cv2
    except Exception:
        return None
    if image is None:
        return None
    try:
        gris = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
        _, binaria = cv2.threshold(gris, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        return binaria
    except Exception:
        return None


def _cobertura_vertical(ink, x, y0, y1, unit):
    """
    Fraccion de las filas del rango [y0,y1] que tienen tinta en la columna x.

    Se mira una ventana angosta (+-0.15 espacios) porque una barra puede estar
    minimamente inclinada o el trazo correrse algun pixel.
    """
    if ink is None:
        return 0.0
    alto_img, ancho_img = ink.shape[:2]
    y0 = max(0, int(round(y0)))
    y1 = min(alto_img, int(round(y1)))
    if y1 <= y0:
        return 0.0
    medio = max(1, int(round(unit * 0.15)))
    xa = max(0, int(round(x)) - medio)
    xb = min(ancho_img, int(round(x)) + medio + 1)
    if xb <= xa:
        return 0.0
    banda = ink[y0:y1, xa:xb]
    if banda.size == 0:
        return 0.0
    return float((banda.sum(axis=1) > 0).mean())


def _es_barra_de_compas(ink, x, spans, unit):
    """
    Aplica las reglas que definen una barra de compas:

      1. Una barra va de la linea INFERIOR del ultimo pentagrama hasta la
         linea SUPERIOR del primero.
      2. Las lineas adicionales (ledger lines) de las notas que quedan por
         encima o por debajo NO cuentan para esa altura: `spans` sale de la
         grilla de los pentagramas (grupos de 5 lineas), no de las notas.
      3. Con 2 o mas pentagramas, la barra SIEMPRE cruza el hueco blanco que
         hay entre ellos. Ese hueco es lo que la distingue de cualquier otra
         cosa: es la unica zona donde no hay ni lineas de pentagrama ni
         cabezas de nota, y una plica NUNCA lo cruza.
      4. Que haya plicas alineadas en la misma x no alcanza para declarar una
         barra: por eso NO se mira "cuanto del pentagrama esta cubierto" (una
         plica cubre su pentagrama entero sin ser una barra), sino el hueco.
      5. Lo que no cruza el hueco (2+ pentagramas), o no cubre las 5 lineas
         (un solo pentagrama), se excluye. No se admiten barras fantasma.

    Se mide sobre la TINTA de la imagen, no sobre las cajas de la segmentacion.
    """
    if ink is None or not spans:
        return False

    # --- Un solo pentagrama: tiene que cubrir sus 5 lineas de punta a punta ---
    if len(spans) == 1:
        y0, y1 = spans[0]
        return _cobertura_vertical(ink, x, y0, y1, unit) >= 0.9

    # --- Dos o mas pentagramas ---
    # Regla 1 + regla 3 juntas: la barra es UN trazo continuo desde la linea
    # SUPERIOR del primer pentagrama hasta la INFERIOR del ultimo, y de paso
    # cruza el/los hueco(s) blanco(s).
    #
    # Exigir el recorrido COMPLETO (y no solo el hueco) es lo que descarta las
    # plicas de barra cruzada: en piano, la plica de una nota del pentagrama de
    # abajo puede subir hasta una barra de corcheas del de arriba y SI cruza el
    # hueco -- caso real confirmado en paraelisa1 p2 -- pero arranca en la
    # cabeza de la nota, no en la linea inferior del pentagrama, asi que no
    # cubre el recorrido entero. Por eso "cruza el hueco" es condicion
    # necesaria pero no suficiente (regla 4).
    if _cobertura_vertical(ink, x, spans[0][0], spans[-1][1], unit) < 0.9:
        return False

    # Y cada hueco por separado, para que ese 10% de tolerancia del recorrido
    # completo no pueda concentrarse justo dentro de un hueco (regla 3).
    for anterior, siguiente in zip(spans, spans[1:]):
        hueco_top, hueco_bot = anterior[1], siguiente[0]
        if hueco_bot <= hueco_top:
            continue
        if _cobertura_vertical(ink, x, hueco_top, hueco_bot, unit) < 0.9:
            return False
    return True


def _columnas_candidatas(bb, bar_line_boxes, unit):
    """
    Agrupa las cajas de la segmentacion en COLUMNAS (una x por trazo vertical).

    Sirven solo como lista de posiciones DONDE MIRAR: la decision de si hay o
    no una barra la toma _es_barra_de_compas() mirando la tinta. Aca se
    descartan nada mas las cajas que por forma no pueden ser una barra
    (demasiado anchas, o mas anchas que altas).
    """
    tol_x = unit * 3.0
    finos = []
    for bl in bar_line_boxes:
        try:
            cx, cy = float(bl.center[0]), float(bl.center[1])
            bw, bh = float(bl.size[0]), float(bl.size[1])
        except Exception:
            continue
        if not (bb["min_x"] - tol_x <= cx <= bb["max_x"] + tol_x):
            continue
        top, bottom = cy - bh / 2.0, cy + bh / 2.0
        if bottom < bb["min_y"] or top > bb["max_y"]:
            continue
        if bw > unit * 0.7:           # una barra es un trazo finisimo
            continue
        if bw > 0 and bh < bw * 1.2:  # mas ancho que alto: no es un trazo vertical
            continue
        finos.append(cx)

    finos.sort()
    columnas = []
    for cx in finos:
        if columnas and (cx - columnas[-1][-1]) <= unit * 2.0:
            columnas[-1].append(cx)
        else:
            columnas.append([cx])
    return [sum(c) / len(c) for c in columnas]


def _bar_x_positions(bb, bar_line_boxes, unit, ink):
    """
    Devuelve las x de las barras de compas REALES de un sistema.

    El criterio esta en _es_barra_de_compas() (reglas 1 a 5). Aca solo se
    recorren las columnas candidatas y se valida cada una contra la imagen.

    Ya NO existen los caminos alternativos que habia antes (aceptar la lista de
    barras que homr adjunta a cada pentagrama, aceptar una columna por cubrir
    UN pentagrama, o el ultimo recurso de aceptar "por forma"): todos podian
    declarar una barra sin que cruzara el hueco, que es exactamente de donde
    salian las barras fantasma. Es preferible detectar una barra de menos que
    inventar una que no existe.
    """
    spans_ref = bb["staffs"]
    objs = bb.get("staff_objs") or []

    barras = []
    for cx in _columnas_candidatas(bb, bar_line_boxes, unit):
        spans = _spans_at(objs, cx, spans_ref)
        ok = _es_barra_de_compas(ink, cx, spans, unit)
        _TRAZAS.append({
            "x": round(cx, 1),
            "spans": [(round(a, 1), round(b, 1)) for a, b in spans],
            "aceptada": ok,
            "huecos": [
                {
                    "rango": (round(a[1], 1), round(b[0], 1)),
                    "cobertura": round(_cobertura_vertical(ink, cx, a[1], b[0], unit), 3),
                }
                for a, b in zip(spans, spans[1:]) if b[0] > a[1]
            ],
        })
        if ok:
            barras.append(cx)

    if barras:
        _FUENTE.add("tinta-hueco" if len(spans_ref) > 1 else "tinta-pentagrama")
    else:
        _FUENTE.add("sin-barras")
    return barras


def _recover_missing_bars(edges, left, bb, bar_line_boxes, unit, ink):
    """
    Si un compas quedo mucho mas ancho que sus vecinos, es probable que ahi haya
    una barra real que la segmentacion no llego a marcar como candidata. Se
    vuelve a buscar EN LA IMAGEN dentro de ese hueco puntual, columna por
    columna, con el MISMO criterio de _es_barra_de_compas (cruzar el hueco entre
    pentagramas): no se relaja nada, porque una barra fantasma es peor que un
    compas de mas.
    """
    if len(edges) < 2 or ink is None:
        return edges

    xs = [left] + list(edges)
    anchos = [xs[i + 1] - xs[i] for i in range(len(xs) - 1)]
    objs = bb.get("staff_objs") or []
    spans_ref = bb["staffs"]

    out = list(edges)
    for i in range(len(xs) - 1):
        a, b = xs[i], xs[i + 1]
        otros = anchos[:i] + anchos[i + 1:]
        if not otros:
            continue
        otros_ord = sorted(otros)
        ref = otros_ord[len(otros_ord) // 2]
        if ref <= 0 or (b - a) <= 1.6 * ref:
            continue
        # Barrer el tramo central del hueco: cerca de los bordes esta la
        # plica/acorde del compas vecino, no la barra que falta.
        lo = int(a + (b - a) * 0.2)
        hi = int(b - (b - a) * 0.2)
        mejor, mejor_dist = None, None
        centro = (a + b) / 2.0
        for x in range(lo, hi + 1):
            spans = _spans_at(objs, x, spans_ref)
            if _es_barra_de_compas(ink, x, spans, unit):
                d = abs(x - centro)
                if mejor is None or d < mejor_dist:
                    mejor, mejor_dist = x, d
        if mejor is not None:
            out.append(float(mejor))
            _FUENTE.add("recuperada")

    return sorted(set(out))


def _merge_ranges(ranges):
    """Une rangos verticales que se solapan (pentagramas duplicados)."""
    if not ranges:
        return []
    ranges = sorted(ranges)
    out = [list(ranges[0])]
    for y0, y1 in ranges[1:]:
        if y0 <= out[-1][1]:
            out[-1][1] = max(out[-1][1], y1)
        else:
            out.append([y0, y1])
    return [tuple(r) for r in out]


def _merge_same_row_systems(systems):
    """
    Une los sistemas que en realidad son el MISMO renglon de la partitura.

    homr entrega una lista de MultiStaff y aca cada uno se toma como un sistema,
    generando sus compases de su min_x a su max_x. Pero cuando la deteccion de
    pentagramas fragmenta un renglon (o el agrupamiento por llaves lo separa), una
    misma linea visual llega partida en DOS MultiStaff: uno cubre la mitad
    izquierda y otro la derecha.

    El efecto es un borde de compas justo en el medio de un compas real, SIN que
    haya ninguna barra dibujada ahi: es la frontera entre los dos trozos. Ese era
    el compas que aparecia partido en dos y no se podia explicar mirando la imagen.

    Si dos sistemas se solapan verticalmente, son el mismo renglon: se fusionan.
    """
    if len(systems) < 2:
        return systems

    fusionados = []
    for bb in systems:
        unido = False
        for prev in fusionados:
            alto_min = min(prev["max_y"] - prev["min_y"], bb["max_y"] - bb["min_y"])
            solape = min(prev["max_y"], bb["max_y"]) - max(prev["min_y"], bb["min_y"])
            if alto_min > 0 and solape > alto_min * 0.5:
                prev["min_x"] = min(prev["min_x"], bb["min_x"])
                prev["max_x"] = max(prev["max_x"], bb["max_x"])
                prev["min_y"] = min(prev["min_y"], bb["min_y"])
                prev["max_y"] = max(prev["max_y"], bb["max_y"])
                prev["staffs"] = _merge_ranges(prev["staffs"] + bb["staffs"])
                prev["staff_objs"] = prev.get("staff_objs", []) + bb.get("staff_objs", [])
                unido = True
                break
        if not unido:
            fusionados.append(dict(bb))

    fusionados.sort(key=lambda b: b["min_y"])
    return fusionados


def build_measures_from_detection(multi_staffs, bar_line_boxes, image_shape, image=None):
    """
    Arma los rectangulos de compas a partir de los sistemas y las barras detectadas.
    Devuelve (lista_de_compases, ancho, alto).

    `image` es la imagen EN EL MISMO espacio de coordenadas que la deteccion:
    hace falta para validar cada barra contra la tinta real (ver
    _es_barra_de_compas). Sin ella no se puede aplicar la regla del hueco y no
    se declara ninguna barra, porque el resto de las senales (alto, grosor,
    cobertura del pentagrama) no distinguen una barra de una plica.
    """
    _FUENTE.clear()
    _TRAZAS.clear()
    height, width = int(image_shape[0]), int(image_shape[1])
    unit = _average_unit(multi_staffs)
    ink = _binarizar(image)

    systems = []
    for ms in multi_staffs:
        bb = _system_info(ms)
        if bb:
            systems.append(bb)
    systems.sort(key=lambda b: b["min_y"])
    systems = _merge_same_row_systems(systems)

    measures = []
    index = 0

    for sys_no, bb in enumerate(systems):
        # Las barras se validan contra la TINTA de la imagen: con 2+ pentagramas
        # tienen que cruzar el hueco blanco entre ellos; con uno solo, cubrir sus
        # 5 lineas. Nada depende del ancho del compas.
        xs = _bar_x_positions(bb, bar_line_boxes, unit, ink)
        xs = _merge_double_bars(xs, unit)

        left = bb["min_x"]

        # Unica exclusion, y es GEOMETRICA: la linea vertical que cierra el borde
        # izquierdo del pentagrama esta pegada al inicio del sistema y no separa
        # dos compases. Se descarta por su POSICION (a menos de un espacio del
        # borde), no por el ancho que dejaria.
        borde = unit * 1.0
        edges = [x for x in xs if x > left + borde]

        # El final del sistema cierra el ultimo compas. Si la ultima barra ya esta
        # practicamente en el borde derecho, no se agrega otro corte.
        if not edges or (bb["max_x"] - edges[-1]) > borde:
            edges = edges + [bb["max_x"]]

        edges = _recover_missing_bars(edges, left, bb, bar_line_boxes, unit, ink)

        cur = left
        for right in edges:
            index += 1
            measures.append({
                "index": index,
                "system": sys_no,
                "x": round(cur, 2),
                "y": round(bb["min_y"], 2),
                "width": round(right - cur, 2),
                "height": round(bb["max_y"] - bb["min_y"], 2),
            })
            cur = right

    return measures, width, height


def count_measures_per_system(image, multi_staffs, bar_line_boxes):
    """
    Cuantos compases tiene cada sistema segun la IMAGEN, en orden de lectura.

    Es la misma deteccion que alimenta al reproductor, pero devuelta como una
    lista simple para que el transformer la pueda usar como segunda opinion
    (ver staff_parsing.parse_staffs): si el transformer decodifica una cantidad
    de compases distinta a esta, algo se desvio.
    """
    try:
        measures, _w, _h = build_measures_from_detection(
            multi_staffs, bar_line_boxes, image.shape, image
        )
    except Exception:
        return []

    por_sistema = {}
    for m in measures:
        por_sistema[m["system"]] = por_sistema.get(m["system"], 0) + 1
    return [por_sistema[k] for k in sorted(por_sistema)]


def export_measure_geometry(image, multi_staffs, bar_line_boxes,
                            image_out_path, json_out_path):
    """
    Guarda:
      - image_out_path: la imagen EN EL MISMO espacio de coordenadas que la deteccion
      - json_out_path : los rectangulos de cada compas
    Devuelve la cantidad de compases exportados (0 si no se pudo).
    """
    try:
        import cv2
    except Exception:
        cv2 = None

    try:
        measures, width, height = build_measures_from_detection(
            multi_staffs, bar_line_boxes, image.shape, image
        )
    except Exception:
        return 0

    if cv2 is not None:
        try:
            os.makedirs(os.path.dirname(image_out_path) or ".", exist_ok=True)
            cv2.imwrite(image_out_path, image)
        except Exception:
            pass

    data = {
        "format": "measures_v1",
        "version": "geom-v17",
        "fuente": "+".join(sorted(_FUENTE)) or "ninguna",     # marca de version, para saber que codigo lo genero
        "image_width": width,
        "image_height": height,
        "measures": measures,
        # Evidencia cruda de cada columna candidata (ver _TRAZAS): permite
        # explicar una barra fantasma desde el JSON en vez de deducirla.
        "trazas": list(_TRAZAS),
    }
    try:
        with open(json_out_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception:
        return 0

    return len(measures)
