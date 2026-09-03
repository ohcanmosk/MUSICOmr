import math
import os
from datetime import datetime

import cv2
import numpy as np

from homr import constants
from homr.debug import Debug
from homr.image_utils import crop_image_and_return_new_top
from homr.model import MultiStaff, Staff
from homr.simple_logging import eprint
from homr.staff_dewarping import StaffDewarping, dewarp_staff_image
from homr.staff_parsing_tromr import parse_staff_tromr
from homr.staff_regions import StaffRegions
from homr.transformer.configs import Config, default_config
from homr.transformer.vocabulary import EncodedSymbol, remove_duplicated_symbols
from homr.type_definitions import NDArray

from globals import APP_STORAGE, appdata


def _diag_log(msg: str) -> None:
    """
    Mismo archivo/formato que MUSICOmr._diag_log (main.py) y homr.main._diag_log:
    un rastro en disco, escrito y flusheado en el momento. Se necesita ademas
    de eprint() porque eprint solo escribe a stderr, que en Android no queda
    accesible en el zip de diagnostico -- sin esto no hay forma de saber, a
    partir de un export real, si el reintento con segunda mejor opcion
    realmente se disparo o que resultado dio.
    """
    try:
        path = os.path.join(APP_STORAGE, "diagnostics_debug.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now().isoformat()} {msg}\n")
            f.flush()
            os.fsync(f.fileno())
    except Exception:  # noqa: S110 - el log de diagnostico nunca debe romper un escaneo
        pass


def _have_all_the_same_number_of_staffs(staffs: list[MultiStaff]) -> bool:
    for staff in staffs:
        if len(staff.staffs) != len(staffs[0].staffs):
            return False
    return True


def _is_close_to_image_top_or_bottom(staff: MultiStaff, image: NDArray) -> bool:
    tolerance = 50.0
    closest_distance_to_top_or_bottom: list[float] = [
        min(s.min_x, image.shape[0] - s.max_x) for s in staff.staffs
    ]
    return min(closest_distance_to_top_or_bottom) < tolerance


def _ensure_same_number_of_staffs(staffs: list[MultiStaff], image: NDArray) -> list[MultiStaff]:
    if _have_all_the_same_number_of_staffs(staffs):
        return staffs
    if len(staffs) > 2:
        if _is_close_to_image_top_or_bottom(
            staffs[0], image
        ) and _have_all_the_same_number_of_staffs(staffs[1:]):
            eprint("Removing first system from all voices, as it has a different number of staffs")
            return staffs[1:]
        if _is_close_to_image_top_or_bottom(
            staffs[-1], image
        ) and _have_all_the_same_number_of_staffs(staffs[:-1]):
            eprint("Removing last system from all voices, as it has a different number of staffs")
            return staffs[:-1]
    result: list[MultiStaff] = []
    for staff in staffs:
        result.extend(staff.break_apart())
    return sorted(result, key=lambda s: s.staffs[0].min_y)


def _get_number_of_voices(staffs: list[MultiStaff]) -> int:
    return len(staffs[0].staffs)


tr_omr_max_height = default_config.max_height
tr_omr_max_width = default_config.max_width


def get_tr_omr_canvas_size(
    image_shape: tuple[int, ...], margin_top: int = 0, margin_bottom: int = 0
) -> NDArray:
    tr_omr_max_height_with_margin = tr_omr_max_height - margin_top - margin_bottom
    tr_omr_ratio = float(tr_omr_max_height_with_margin) / tr_omr_max_width
    height, width = image_shape[:2]

    # Calculate the new size such that it fits exactly into the
    # tr_omr_max_height and tr_omr_max_width
    # while maintaining the aspect ratio of height and width.

    if height / width > tr_omr_ratio:
        # The height is the limiting factor.
        new_shape = [
            int(width / height * tr_omr_max_height_with_margin),
            tr_omr_max_height_with_margin,
        ]
    else:
        # The width is the limiting factor.
        new_shape = [tr_omr_max_width, int(height / width * tr_omr_max_width)]
    return np.array(new_shape)


def center_image_on_canvas(
    image: NDArray, canvas_size: NDArray, margin_top: int = 0, margin_bottom: int = 0
) -> NDArray:
    is_grayscale = image.ndim == 2 or (image.ndim == 3 and image.shape[2] == 1)

    resized = cv2.resize(image, canvas_size)  # type: ignore

    if is_grayscale:
        new_image = np.full(
            (tr_omr_max_height, tr_omr_max_width),
            255,
            dtype=np.uint8,
        )
    else:
        new_image = np.full(
            (tr_omr_max_height, tr_omr_max_width, 3),
            255,
            dtype=np.uint8,
        )

    x_offset = 0
    tr_omr_max_height_with_margin = tr_omr_max_height - margin_top - margin_bottom
    y_offset = (tr_omr_max_height_with_margin - resized.shape[0]) // 2 + margin_top

    new_image[
        y_offset : y_offset + resized.shape[0],
        x_offset : x_offset + resized.shape[1],
    ] = resized

    return new_image


def add_image_into_tr_omr_canvas(image: NDArray) -> NDArray:
    new_shape = get_tr_omr_canvas_size(image.shape)
    new_image = center_image_on_canvas(image, new_shape)
    return new_image


def remove_black_contours_at_edges_of_image(gray: NDArray, unit_size: float) -> NDArray:
    _, thresh = cv2.threshold(gray, 97, 255, cv2.THRESH_BINARY)
    thresh = 255 - thresh
    contours, _hierarchy = cv2.findContours(thresh, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    threshold = constants.black_spot_removal_threshold(unit_size)
    for cnt in contours:
        x, y, w, h = cv2.boundingRect(cnt)
        if w < threshold or h < threshold:
            continue
        is_at_edge_of_image = x == 0 or y == 0 or x + w == gray.shape[1] or y + h == gray.shape[0]
        if not is_at_edge_of_image:
            continue
        average_gray_intensity = 127
        is_mostly_dark = np.mean(thresh[y : y + h, x : x + w]) < average_gray_intensity  # type: ignore
        if is_mostly_dark:
            continue
        gray[y : y + h, x : x + w] = 255
    return gray


def _calculate_region(staff: Staff, regions: StaffRegions) -> NDArray:
    x_min = staff.min_x - 2 * staff.average_unit_size
    x_max = staff.max_x + 2 * staff.average_unit_size
    y_min = max(
        staff.min_y - 4 * staff.average_unit_size,
        regions.get_start_of_closest_staff_above(staff.min_y),
    )
    y_max = min(
        staff.max_y + 4 * staff.average_unit_size,
        regions.get_start_of_closest_staff_below(staff.max_y),
    )
    return np.array([int(x_min), int(y_min), int(x_max), int(y_max)])


def prepare_staff_image(
    debug: Debug,
    index: int,
    staff: Staff,
    staff_image: NDArray,
    regions: StaffRegions,
    *,
    margin_top: int = 0,
    margin_bottom: int = 0,
) -> tuple[NDArray, Staff]:
    region = _calculate_region(staff, regions)
    image_dimensions = get_tr_omr_canvas_size(
        (int(region[3] - region[1]), int(region[2] - region[0])),
        margin_top=margin_top,
        margin_bottom=margin_bottom,
    )
    scaling_factor = image_dimensions[1] / (region[3] - region[1])
    staff_image = cv2.resize(
        staff_image,
        (int(staff_image.shape[1] * scaling_factor), int(staff_image.shape[0] * scaling_factor)),
    )
    region = np.round(region * scaling_factor)
    eprint("Dewarping staff", index)
    region_step1 = np.array(region) + np.array([-10, -50, 10, 50])
    staff_image, top_left = crop_image_and_return_new_top(staff_image, *region_step1)
    region_step2 = np.array(region) - np.array([*top_left, *top_left])
    top_left = top_left / scaling_factor
    staff = _dewarp_staff(staff, None, top_left, scaling_factor)
    dewarp = dewarp_staff_image(staff_image, staff, index, debug)
    staff_image = dewarp.dewarp(staff_image)
    staff_image, top_left = crop_image_and_return_new_top(staff_image, *region_step2)
    scaling_factor = 1

    eprint("Dewarping staff", index, "done")

    staff_image = remove_black_contours_at_edges_of_image(staff_image, staff.average_unit_size)
    staff_image = center_image_on_canvas(
        staff_image, image_dimensions, margin_top=margin_top, margin_bottom=margin_bottom
    )
    debug.write_image_with_fixed_suffix(f"_staff-{index}_input.jpg", staff_image)
    if debug.debug:
        transformed_staff = _dewarp_staff(staff, dewarp, top_left, scaling_factor)
        transformed_staff_image = staff_image.copy()
        for symbol in transformed_staff.symbols:
            center = symbol.center
            cv2.circle(transformed_staff_image, (int(center[0]), int(center[1])), 5, (0, 0, 255))
            cv2.putText(
                transformed_staff_image,
                type(symbol).__name__,
                (int(center[0]), int(center[1])),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.3,
                (0, 0, 255),
                1,
            )
        debug.write_image_with_fixed_suffix(
            f"_staff-{index}_debug_annotated.jpg", transformed_staff_image
        )
    return staff_image, staff


def _dewarp_staff(
    staff: Staff, dewarp: StaffDewarping | None, region: NDArray, scaling: float
) -> Staff:
    """
    Applies the same transformation on the staff coordinates as we did on the image.
    """

    def transform_coordinates(point: tuple[float, float]) -> tuple[float, float]:
        x, y = point
        x -= region[0]
        y -= region[1]
        if dewarp is not None:
            x, y = dewarp.dewarp_point((x, y))
        x = x * scaling
        y = y * scaling
        return x, y

    return staff.transform_coordinates(transform_coordinates)


# --- Chequeo de consistencia + reintento del transformer ---
#
# El transformer no decodifica compas por compas: parse_staffs() le da UNA imagen
# por PENTAGRAMA (linea completa, con todos sus compases) y decodifica esa imagen
# de punta a punta con un decoder GREEDY (ver decoder_inference.py: "Greedy
# decoding: pick the highest logit directly", sin beam search). Cada token
# predicho se realimenta como entrada del paso siguiente, asi que si en algun
# punto se equivoca, ese error queda "adentro" del contexto para el resto de esa
# MISMA imagen (exposure bias): dos compases visualmente identicos pueden salir
# con una transcripcion ritmica totalmente distinta simplemente porque viven en
# pentagramas (imagenes) distintos, y uno arrastro un desvio temprano y el otro no.
#
# No podemos "corregir" el token que eligio mal sin re-entrenar el modelo, pero SI
# tenemos, gratis, una segunda fuente independiente: la segmentacion clasica ya
# detecto las cabezas de nota de este pentagrama ANTES de que el transformer
# corriera (staff.get_notes()). Si la cantidad de notas que devolvio el
# transformer se aleja demasiado de esa cuenta, es una senal barata de que la
# decodificacion se desvio. Como el decoder es determinista (greedy, sin
# aleatoriedad), reintentar con la MISMA imagen da exactamente el mismo
# resultado; en cambio center_image_on_canvas/get_tr_omr_canvas_size ya
# soportaban un margen vertical (definido pero sin usar hasta ahora) que cambia
# la escala y alineacion de pixeles con la que se recorta y centra el
# pentagrama, sin recortar contenido real. Eso le da al decoder una entrada
# distinta y, con ella, otra oportunidad de no repetir el mismo desvio.
_SUSPICIOUS_MISMATCH_MIN_ABS = 3
_SUSPICIOUS_MISMATCH_RATIO = 0.35

# Cuantos pasos "dudosos" se prueban con la segunda mejor opcion antes de
# rendirse (ver _retry_with_second_best). Cada intento es una decodificacion
# completa del pentagrama, asi que el limite es por costo: en un celular cada
# pasada cuesta segundos.
_SECOND_BEST_MAX_ATTEMPTS = 3


def _decoded_note_count(symbols: list[EncodedSymbol]) -> int:
    """
    Cuenta cabezas de nota, para comparar contra staff.get_notes().

    OJO con "chord": NO es una cabeza de nota, es un MARCADOR que dice que el
    simbolo SIGUIENTE se apila sobre el anterior (ver vocabulary._group_into_chords:
    el token "chord" solo prende is_in_chord y es el simbolo que viene despues el
    que se agrega al acorde). Contarlo ademas del note_* que le sigue contaba dos
    veces cada nota de acorde e inflaba el total ~48% en musica de piano, con lo
    cual _is_suspicious_mismatch daba positivo en CASI TODOS los pentagramas y
    disparaba reintentos carisimos donde no habia ningun problema.
    """
    return sum(1 for s in symbols if s.rhythm.startswith("note_"))


def _barline_count(symbols: list[EncodedSymbol]) -> int:
    """
    Cuenta los tokens que cierran un compas, con el MISMO criterio que usa
    music_xml_generator.build_measures ("barline" in rhythm) para decidir
    cuando arranca un compas nuevo.

    Es la guarda de seguridad del reintento: la numeracion de compases del XML
    final es SECUENCIAL y global (measure_number += 1 en cada barline, ver
    music_xml_generator.py). Si el reintento decodifica una cantidad distinta
    de barras de compas para este pentagrama, no solo puede quedar sin
    arreglar el compas sospechoso: corre la numeracion de TODOS los compases
    que vienen despues en la partitura, y con eso rompe el emparejado
    compas-imagen de sistemas enteros que ni siquiera tenian el problema
    original. Por eso el reintento solo se acepta si preserva esta cuenta.
    """
    return sum(1 for s in symbols if "barline" in s.rhythm)


def _is_suspicious_mismatch(detected_noteheads: int, decoded_notes: int) -> bool:
    if detected_noteheads == 0:
        return False
    diff = abs(detected_noteheads - decoded_notes)
    if diff <= _SUSPICIOUS_MISMATCH_MIN_ABS:
        return False
    return diff / detected_noteheads > _SUSPICIOUS_MISMATCH_RATIO


def _retry_with_second_best(
    index: int,
    staff_image: NDArray,
    transformed_staff: Staff,
    config: Config,
    *,
    margins: list[float],
    result: list[EncodedSymbol],
    detected_noteheads: int,
    expected_barlines: int | None,
) -> list[EncodedSymbol] | None:
    """
    Reintenta la decodificacion forzando la SEGUNDA mejor opcion en el paso
    donde el modelo estuvo menos seguro.

    Por que sirve: el decoder es greedy y realimenta cada token que predice, asi
    que un solo paso en falso queda dentro del contexto y arruina todo lo que
    sigue en esa imagen (exposure bias). Como no hay ninguna aleatoriedad,
    reintentar tal cual da EXACTAMENTE el mismo resultado; hay que empujarlo a
    otra rama a proposito. `margins` dice donde dudo mas, que es el lugar mas
    barato para intentarlo.

    Se prueban los pasos mas dudosos de a uno y se acepta el primero que mejore.
    Devuelve None si ninguno mejoro.
    """
    if not margins:
        return None

    # Pasos ordenados de menos a mas confianza, sin contar los del final
    # (un desvio ahi ya casi no arrastra nada).
    candidatos = sorted(range(len(margins)), key=lambda i: margins[i])
    candidatos = [c for c in candidatos if c < len(margins) - 1][:_SECOND_BEST_MAX_ATTEMPTS]

    _diag_log(
        f"RETRY Staff {index}: dudoso (notas transformer={_decoded_note_count(result)} "
        f"vs segmentacion={detected_noteheads}, barras 1er intento={_barline_count(result)}, "
        f"esperadas={expected_barlines}). Pasos a probar: {candidatos}"
    )

    for paso in candidatos:
        alternativa, _margins, _ok = parse_staff_tromr(
            staff_image=staff_image,
            staff=transformed_staff,
            config=config,
            second_best_at=paso,
        )
        alt_notes = _decoded_note_count(alternativa)
        alt_barlines = _barline_count(alternativa)

        mejor_en_notas = abs(alt_notes - detected_noteheads) < abs(
            _decoded_note_count(result) - detected_noteheads
        )
        if expected_barlines is not None:
            # Si sabemos cuantos compases tiene REALMENTE este pentagrama (los
            # conto la deteccion visual sobre la imagen, que es independiente
            # del transformer), esa es la mejor evidencia disponible: se acepta
            # la alternativa que acierte esa cuenta.
            if alt_barlines == expected_barlines and _barline_count(result) != expected_barlines:
                msg = (
                    f"Staff {index}: el reintento (segunda opcion en el paso {paso}) "
                    f"acerto la cantidad de compases esperada ({expected_barlines}); se usa."
                )
                eprint(msg)
                _diag_log(f"RETRY {msg}")
                return alternativa
            if alt_barlines != expected_barlines:
                _diag_log(
                    f"RETRY Staff {index}: paso {paso} dio {alt_barlines} barras "
                    f"(esperadas {expected_barlines}); descartado."
                )
                continue
        elif _barline_count(alternativa) != _barline_count(result):
            # Sin referencia geometrica no se arriesga a cambiar la cantidad de
            # compases: correria la numeracion de toda la partitura.
            _diag_log(
                f"RETRY Staff {index}: paso {paso} cambio la cantidad de barras "
                f"({_barline_count(result)} -> {alt_barlines}) sin referencia geometrica; "
                "descartado."
            )
            continue

        if mejor_en_notas:
            msg = (
                f"Staff {index}: el reintento (segunda opcion en el paso {paso}) mejoro la "
                f"cuenta de notas ({_decoded_note_count(result)} -> {alt_notes}, objetivo "
                f"{detected_noteheads}); se usa."
            )
            eprint(msg)
            _diag_log(f"RETRY {msg}")
            return alternativa

    _diag_log(
        f"RETRY Staff {index}: se agotaron los {len(candidatos)} intentos sin encontrar una "
        "alternativa que acierte la cantidad de compases esperada; se conserva el resultado "
        "original."
    )
    return None


def parse_staff_image(
    debug: Debug,
    index: int,
    staff: Staff,
    image: NDArray,
    regions: StaffRegions,
    *,
    config: Config,
    expected_barlines: int | None = None,
) -> list[EncodedSymbol]:
    staff_image, transformed_staff = prepare_staff_image(
        debug, index, staff, image, regions=regions
    )
    eprint("Running TrOmr inference on staff image", index)
    result, margins, supports_second_best = parse_staff_tromr(
        staff_image=staff_image, staff=transformed_staff, config=config
    )

    detected_noteheads = len(staff.get_notes())
    decoded_notes = _decoded_note_count(result)
    # Dos senales independientes de que la decodificacion se desvio:
    #  - la cuenta de notas no se parece a la que vio la segmentacion, y
    #  - la cuenta de COMPASES no coincide con la que midio la geometria sobre
    #    la imagen. Esta segunda es la que importa para el emparejado
    #    compas-imagen del reproductor, y sin ella un pentagrama con la cantidad
    #    de notas correcta pero una barra de menos nunca se reintentaba.
    barlines_mismatch = (
        expected_barlines is not None and _barline_count(result) != expected_barlines
    )
    if _is_suspicious_mismatch(detected_noteheads, decoded_notes) or barlines_mismatch:
        eprint(
            f"Staff {index}: sospechoso -- el transformer devolvio {decoded_notes} notas "
            f"pero la segmentacion detecto {detected_noteheads} cabezas de nota. "
            "Reintentando con un recorte perturbado."
        )
        _diag_log(
            f"RETRY Staff {index}: sospechoso (notas transformer={decoded_notes} vs "
            f"segmentacion={detected_noteheads}; barras={_barline_count(result)} vs "
            f"esperadas={expected_barlines}). supports_second_best={supports_second_best}"
        )
        # Primero, si el modelo expone logits, se intenta la via directa:
        # empujar la decodificacion a otra rama en el punto mas dudoso.
        if supports_second_best:
            alternativa = _retry_with_second_best(
                index,
                staff_image,
                transformed_staff,
                config,
                margins=margins,
                result=result,
                detected_noteheads=detected_noteheads,
                expected_barlines=expected_barlines,
            )
            if alternativa is not None:
                return alternativa

        retry_margin = max(4, tr_omr_max_height // 16)
        retry_image, retry_staff = prepare_staff_image(
            debug, index, staff, image, regions=regions, margin_top=retry_margin
        )
        retry_result, _retry_margins, _ = parse_staff_tromr(
            staff_image=retry_image, staff=retry_staff, config=config
        )
        retry_decoded = _decoded_note_count(retry_result)
        # Criterio de aceptacion de la cantidad de compases:
        #
        # Por defecto se exige que el reintento NO cambie la cantidad de barras
        # respecto del primer intento (ver _barline_count: cambiarla corre la
        # numeracion de toda la partitura). Pero si la deteccion visual ya nos
        # dijo cuantos compases tiene REALMENTE este pentagrama, esa es mejor
        # evidencia que "que coincida con el primer intento": el primer intento
        # puede ser justamente el que esta mal.
        if expected_barlines is not None:
            same_measure_count = _barline_count(retry_result) == expected_barlines
        else:
            same_measure_count = _barline_count(retry_result) == _barline_count(result)
        improved = abs(retry_decoded - detected_noteheads) < abs(decoded_notes - detected_noteheads)
        if same_measure_count and improved:
            msg = (
                f"Staff {index}: el reintento mejoro la cuenta de notas "
                f"({decoded_notes} -> {retry_decoded}, objetivo {detected_noteheads}) sin "
                "cambiar la cantidad de compases; se usa el resultado del reintento."
            )
            eprint(msg)
            _diag_log(f"RETRY-IMG {msg}")
            staff_image, transformed_staff, result = retry_image, retry_staff, retry_result
        elif not same_measure_count:
            msg = (
                f"Staff {index}: el reintento decodifico una cantidad distinta de compases "
                f"({_barline_count(result)} -> {_barline_count(retry_result)} barras); se "
                "descarta para no correr la numeracion del resto de la partitura, aunque la "
                f"cuenta de notas hubiera mejorado ({decoded_notes} -> {retry_decoded})."
            )
            eprint(msg)
            _diag_log(f"RETRY-IMG {msg}")
        else:
            msg = (
                f"Staff {index}: el reintento no mejoro (sigue en {retry_decoded} contra "
                f"objetivo {detected_noteheads}); se conserva el resultado original."
            )
            eprint(msg)
            _diag_log(f"RETRY-IMG {msg}")

    if debug.debug:
        result_image = staff_image.copy()
        for i, symbol in enumerate(result):
            center = symbol.coordinates
            if center is None or symbol.rhythm.startswith("chord"):
                continue
            if math.isnan(center[0]) or math.isnan(center[1]):
                continue
            center_int = (int(center[0]), int(center[1]))
            cv2.circle(result_image, center_int, 5, color=(0, 0, 255), thickness=2)
            cv2.putText(
                result_image,
                str(i) + ": " + symbol.rhythm,
                (center_int[0], center_int[1] - 10),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.3,
                (0, 0, 255),
                1,
            )

        debug.write_image_with_fixed_suffix(f"_staff-{index}_output.jpg", result_image)
    return result


def parse_staffs(
    debug: Debug,
    staffs: list[MultiStaff],
    image: NDArray,
    config: Config,
    selected_staff: int = -1,
    barlines_per_system: list[int] | None = None,
) -> list[list[EncodedSymbol]]:
    """
    Dewarps each staff and then runs it through an algorithm which extracts
    the rhythm and pitch information.

    `barlines_per_system[k]` es cuantos compases detecto sobre la IMAGEN el
    analisis geometrico para el sistema k (ver measure_geometry.py). Es una
    segunda opinion independiente del transformer, y se usa para decidir si un
    reintento vale la pena: sin ella solo se puede exigir "que el reintento
    coincida con el primer intento", que no sirve cuando el que esta mal es
    justamente el primer intento.
    """
    staffs = _ensure_same_number_of_staffs(staffs, image)
    # For simplicity we call every staff in a multi staff a voice,
    # even if it's part of a grand staff.
    number_of_voices = _get_number_of_voices(staffs)
    i = 0
    voices = []
    regions = StaffRegions(staffs)
    for voice in range(number_of_voices):
        staffs_for_voice = [staff.staffs[voice] for staff in staffs]
        result_for_voice = []
        progress_increment = 100 / (len(staffs_for_voice) * number_of_voices)
        for staff_index, staff in enumerate(staffs_for_voice):
            if selected_staff >= 0 and staff_index != selected_staff:
                eprint("Ignoring staff due to selected_staff argument", i)
                i += 1
                continue
            # Un compas por barra: en un sistema de N compases hay N barras
            # contando la de cierre, que es justo lo que cuenta _barline_count.
            expected_barlines = None
            if barlines_per_system and staff_index < len(barlines_per_system):
                expected_barlines = barlines_per_system[staff_index]

            result_staff = parse_staff_image(
                debug, i, staff, image, regions, config=config,
                expected_barlines=expected_barlines,
            )
            appdata.homr_progress += progress_increment
            if len(result_staff) == 0:
                eprint("Skipping empty staff", i)
                i += 1
                continue
            result_staff.append(EncodedSymbol("newline"))
            result_for_voice.extend(result_staff)
            i += 1

        voices.append(remove_duplicated_symbols(result_for_voice))
    return voices
