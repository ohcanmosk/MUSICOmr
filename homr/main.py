import os
from concurrent.futures import Future
from dataclasses import dataclass
from enum import Enum
from time import perf_counter

import cv2
import numpy as np

from homr import color_adjust, download_utils
from homr.autocrop import autocrop
from homr.bar_line_detection import (
    detect_bar_lines,
    prepare_bar_line_image,
)
from homr.bounding_boxes import (
    BoundingEllipse,
    RotatedBoundingBox,
    create_bounding_ellipses,
    create_rotated_bounding_boxes,
)
from homr.brace_dot_detection import (
    find_braces_brackets_and_grand_staff_lines,
    prepare_brace_dot_image,
)
from homr.debug import Debug
from homr.model import InputPredictions, MultiStaff
from homr.music_xml_generator import XmlGeneratorArguments, generate_xml
from homr.noise_filtering import filter_predictions
from homr.note_detection import add_notes_to_staffs, combine_noteheads_with_stems
from homr.resize import resize_image
from homr.segmentation.inference_segnet import extract
from homr.simple_logging import eprint
from homr.staff_detection import break_wide_fragments, detect_staff, make_lines_stronger
from homr.staff_parsing import parse_staffs
from homr.staff_position_save_load import load_staff_positions, save_staff_positions
from homr.transformer.configs import Config, default_config
from homr.segmentation.config import segnet_path_tflite
from homr.type_definitions import NDArray

from measure_geometry import count_measures_per_system, export_measure_geometry

from globals import appdata, MODEL_STORAGE, APP_STORAGE
from kivy.utils import platform


def _diag_log(msg: str) -> None:
    """
    Mismo archivo/formato que MUSICOmr._diag_log en main.py (raiz del repo):
    un rastro en disco, escrito y flusheado en el momento, para poder ver que
    paso durante un escaneo aunque la UI nunca se entere (el error de
    exportar la geometria de compases se traga en un except mas abajo y no
    llega ni a un toast ni a un dialogo).
    """
    try:
        from datetime import datetime
        path = os.path.join(APP_STORAGE, "diagnostics_debug.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now().isoformat()} {msg}\n")
            f.flush()
            os.fsync(f.fileno())
    except Exception:
        pass


class PredictedSymbols:
    def __init__(
        self,
        noteheads: list[BoundingEllipse],
        staff_fragments: list[RotatedBoundingBox],
        clefs_keys: list[RotatedBoundingBox],
        stems_rest: list[RotatedBoundingBox],
        bar_lines: list[RotatedBoundingBox],
    ) -> None:
        self.noteheads = noteheads
        self.staff_fragments = staff_fragments
        self.clefs_keys = clefs_keys
        self.stems_rest = stems_rest
        self.bar_lines = bar_lines


class InvalidProgramArgumentException(Exception):
    """Raise this exception for issues which the user can address."""


class GpuSupport(Enum):
    No = "no"
    AUTO = "auto"
    FORCE = "force"


def get_predictions(
    original: NDArray,
    preprocessed: NDArray,
    img_path: str,
    enable_cache: bool,
    use_gpu_inference: bool,
) -> InputPredictions:
    result = extract(
        preprocessed,
        img_path,
        step_size=320,
        use_cache=enable_cache,
        use_gpu_inference=use_gpu_inference,
    )
    original_image = cv2.resize(original, (result.staff.shape[1], result.staff.shape[0]))
    preprocessed_image = cv2.resize(preprocessed, (result.staff.shape[1], result.staff.shape[0]))
    return InputPredictions(
        original=original_image,
        preprocessed=preprocessed_image,
        notehead=result.notehead.astype(np.uint8),
        symbols=result.symbols.astype(np.uint8),
        staff=result.staff.astype(np.uint8),
        clefs_keys=result.clefs_keys.astype(np.uint8),
        stems_rest=result.stems_rests.astype(np.uint8),
    )


def replace_extension(path: str, new_extension: str) -> str:
    return os.path.splitext(path)[0] + new_extension


def load_and_preprocess_predictions(
    image_path: str, enable_debug: bool, enable_cache: bool, use_gpu_inference: bool
) -> tuple[InputPredictions, Debug]:
    image = cv2.imread(image_path)
    if image is None:
        raise InvalidProgramArgumentException(
            "The file format is not supported, please provide a JPG or PNG image file:" + image_path
        )
    image = autocrop(image)
    image = resize_image(image)
    preprocessed = color_adjust.apply_clahe(image)
    predictions = get_predictions(image, preprocessed, image_path, enable_cache, use_gpu_inference)
    debug = Debug(predictions.original, image_path, enable_debug)
    debug.write_image("color_adjust", preprocessed)

    predictions = filter_predictions(predictions, debug)

    predictions.staff = make_lines_stronger(predictions.staff, (1, 2))
    debug.write_threshold_image("staff", predictions.staff)
    debug.write_threshold_image("symbols", predictions.symbols)
    debug.write_threshold_image("stems_rest", predictions.stems_rest)
    debug.write_threshold_image("notehead", predictions.notehead)
    debug.write_threshold_image("clefs_keys", predictions.clefs_keys)
    return predictions, debug


def predict_symbols(debug: Debug, predictions: InputPredictions) -> PredictedSymbols:
    eprint("Creating bounds for noteheads")
    noteheads = create_bounding_ellipses(predictions.notehead, min_size=(4, 4))
    eprint("Creating bounds for staff_fragments")
    staff_fragments = create_rotated_bounding_boxes(
        predictions.staff, skip_merging=True, min_size=(5, 1), max_size=(10000, 100)
    )

    eprint("Creating bounds for clefs_keys")
    clefs_keys = create_rotated_bounding_boxes(
        predictions.clefs_keys, min_size=(20, 40), max_size=(1000, 1000)
    )
    eprint("Creating bounds for stems_rest")
    stems_rest = create_rotated_bounding_boxes(predictions.stems_rest)
    eprint("Creating bounds for bar_lines")
    bar_line_img = prepare_bar_line_image(predictions.stems_rest)
    debug.write_threshold_image("bar_line_img", bar_line_img)
    bar_lines = create_rotated_bounding_boxes(bar_line_img, skip_merging=True, min_size=(1, 5))

    return PredictedSymbols(noteheads, staff_fragments, clefs_keys, stems_rest, bar_lines)


@dataclass
class ProcessingConfig:
    enable_debug: bool
    enable_cache: bool
    write_staff_positions: bool
    read_staff_positions: bool
    selected_staff: int
    use_gpu_inference: bool


def process_image(
    image_path: str,
    config: ProcessingConfig,
    xml_generator_args: XmlGeneratorArguments,
    output_path: str = None,
) -> None:
    appdata.homr_state = "Segmenting"
    appdata.homr_progress = 1
    eprint("Processing " + image_path)
    xml_file = output_path
    debug_cleanup: Debug | None = None
    try:
        if config.read_staff_positions:
            image = cv2.imread(image_path)
            if image is None:
                raise ValueError("Failed to read " + image_path)
            image = resize_image(image)
            debug = Debug(image, image_path, config.enable_debug)
            staff_position_files = replace_extension(image_path, ".txt")
            multi_staffs = load_staff_positions(
                debug, image, staff_position_files, config.selected_staff
            )
            # parse_staffs() expects a grayscale image (cv2.findContours requires it),
            # matching what the normal detect_staffs_in_image() path hands it
            # (predictions.preprocessed). Apply the same CLAHE preprocessing here so the
            # two code paths feed the symbol-recognition encoder consistent input.
            image = color_adjust.apply_clahe(image)
            bar_line_boxes = []
            original_image = None
        else:
            (
                multi_staffs,
                image,
                debug,
                bar_line_boxes,
                original_image,
            ) = detect_staffs_in_image(image_path, config)
        debug_cleanup = debug

        # --- Geometria de compases para el reproductor visual ---
        # Se exporta ACA porque es el unico punto donde conviven la imagen, los
        # sistemas y las barras de compas con coordenadas reales. Mas adelante
        # (generate_xml) los simbolos son tokens del transformer, sin posicion.
        #
        # Se deja rastro en diagnostics_debug.log (mismo archivo que usa el
        # boton de diagnostico en main.py): un fallo aca queda SILENCIADO por
        # el except de mas abajo (eprint no llega a la UI ni al usuario), asi
        # que sin este log no habia forma de distinguir "el coords.json es
        # viejo porque no se borro" de "se intento generar uno nuevo y fallo".
        if original_image is not None and bar_line_boxes:
            try:
                base_no_ext = os.path.splitext(xml_file)[0]
                n_measures = export_measure_geometry(
                    original_image,
                    multi_staffs,
                    bar_line_boxes,
                    base_no_ext + ".page.png",
                    base_no_ext + ".coords.json",
                )
                eprint(f"Geometria de compases exportada: {n_measures} compases")
                _diag_log(f"GEOM: exportada OK, {n_measures} compases -> {base_no_ext}.coords.json")
            except Exception as e:
                import traceback
                eprint(f"No se pudo exportar la geometria de compases: {e}")
                _diag_log(f"GEOM: EXCEPTION al exportar: {traceback.format_exc()}")
        elif original_image is None:
            _diag_log("GEOM: no se exporto -- original_image es None")
        else:
            _diag_log("GEOM: no se exporto -- bar_line_boxes vacio")

        transformer_config = Config()
        transformer_config.use_gpu_inference = config.use_gpu_inference

        appdata.homr_state = "Transforming"
        appdata.homr_progress = 1

        # Segunda opinion para el transformer: cuantos compases ve la deteccion
        # geometrica en cada sistema. Si el transformer decodifica otra
        # cantidad, parse_staffs puede usar esto para decidir que reintento
        # aceptar (ver staff_parsing.parse_staffs).
        barlines_per_system = None
        if original_image is not None and bar_line_boxes:
            try:
                barlines_per_system = count_measures_per_system(
                    original_image, multi_staffs, bar_line_boxes
                )
                _diag_log(f"GEOM: compases por sistema = {barlines_per_system}")
            except Exception as e:
                eprint(f"No se pudo contar compases por sistema: {e}")

        result_staffs = parse_staffs(
            debug,
            multi_staffs,
            image,
            selected_staff=config.selected_staff,
            config=transformer_config,
            barlines_per_system=barlines_per_system,
        )

        eprint("Writing XML", result_staffs)
        xml = generate_xml(xml_generator_args, result_staffs, "")
        xml.write(xml_file)

        eprint("Finished parsing " + str(len(result_staffs)) + " staves")
        eprint("Result was written to", xml_file)
    except:
        if os.path.exists(xml_file):
            os.remove(xml_file)
        raise
    finally:
        if debug_cleanup is not None:
            debug_cleanup.clean_debug_files_from_previous_runs()

    return xml_file


def detect_staffs_in_image(
    image_path: str, config: ProcessingConfig
) -> tuple[list[MultiStaff], NDArray, Debug, Future[str]]:
    predictions, debug = load_and_preprocess_predictions(
        image_path, config.enable_debug, config.enable_cache, config.use_gpu_inference
    )
    appdata.homr_state = "Segmenting"
    appdata.homr_progress = 1

    symbols = predict_symbols(debug, predictions)

    appdata.homr_state = "Extracting"
    appdata.homr_progress = 1

    symbols.staff_fragments = break_wide_fragments(symbols.staff_fragments)
    debug.write_bounding_boxes("staff_fragments", symbols.staff_fragments)
    eprint("Found " + str(len(symbols.staff_fragments)) + " staff line fragments")

    noteheads_with_stems = combine_noteheads_with_stems(symbols.noteheads, symbols.stems_rest)
    debug.write_bounding_boxes_alternating_colors("notehead_with_stems", noteheads_with_stems)

    appdata.homr_progress = 10

    eprint("Found " + str(len(noteheads_with_stems)) + " noteheads")
    if len(noteheads_with_stems) == 0:
        raise Exception("No noteheads found")

    average_note_head_height = float(
        np.median([notehead.notehead.size[1] for notehead in noteheads_with_stems])
    )
    eprint("Average note head height: " + str(average_note_head_height))

    all_noteheads = [notehead.notehead for notehead in noteheads_with_stems]
    all_stems = [note.stem for note in noteheads_with_stems if note.stem is not None]
    bar_lines_or_rests = [
        line
        for line in symbols.bar_lines
        if not line.is_overlapping_with_any(all_noteheads)
        and not line.is_overlapping_with_any(all_stems)
    ]
    bar_line_boxes = detect_bar_lines(bar_lines_or_rests, average_note_head_height)
    debug.write_bounding_boxes_alternating_colors("bar_lines", bar_line_boxes)
    eprint("Found " + str(len(bar_line_boxes)) + " bar lines")

    debug.write_bounding_boxes(
        "anchor_input", symbols.staff_fragments + bar_line_boxes + symbols.clefs_keys
    )

    appdata.homr_progress = 15

    staffs = detect_staff(
        debug, predictions.staff, symbols.staff_fragments, symbols.clefs_keys, bar_line_boxes
    )

    appdata.homr_progress = 90

    if len(staffs) == 0:
        raise Exception("No staffs found")
    debug.write_bounding_boxes_alternating_colors("staffs", staffs)

    brace_dot_img = prepare_brace_dot_image(predictions.symbols, predictions.staff)
    debug.write_threshold_image("brace_dot", brace_dot_img)
    brace_dot = create_rotated_bounding_boxes(brace_dot_img, skip_merging=True, max_size=(100, -1))

    notes = add_notes_to_staffs(
        staffs, noteheads_with_stems, predictions.symbols, predictions.notehead
    )

    multi_staffs = find_braces_brackets_and_grand_staff_lines(debug, staffs, brace_dot)
    eprint(
        "Found",
        len(multi_staffs),
        "connected staffs (after merging grand staffs, multiple voices): ",
        [len(staff.staffs) for staff in multi_staffs],
    )

    debug.write_all_bounding_boxes_alternating_colors("notes", multi_staffs, notes)

    # Devolvemos tambien las barras detectadas y la imagen ORIGINAL (ya
    # autocropeada/redimensionada). Las coordenadas de las barras viven en ese
    # espacio, asi que el reproductor necesita esa misma imagen para que los
    # rectangulos calcen 1:1.
    return multi_staffs, predictions.preprocessed, debug, bar_line_boxes, predictions.original


# De donde se descargan los modelos. Cada modelo tiene una LISTA de fuentes en
# orden de preferencia: si una falla (404, sin red, hash distinto) se prueba la
# siguiente. Antes habia una sola URL por modelo y, cuando homr upstream saco el
# decoder 414 con logits de su release, una instalacion nueva quedaba sin poder
# reconocer partituras.
#
# Release propio: aloja copias de los tres modelos, para no depender de releases
# ajenos que pueden desaparecer. Requiere que el repo sea PUBLICO (desde un repo
# privado la app no puede descargar). Mientras no este publicado, esa fuente da
# 404 y se pasa sola a la siguiente.
_RELEASE_PROPIO = "https://github.com/ohcanmosk/MUSICOmr/releases/download/modelos-v1/"
_RELEASE_PROPIO_V2 = "https://github.com/ohcanmosk/MUSICOmr/releases/download/modelos-v2/"
_RELEASE_ANDROMR = "https://github.com/aicelen/Andromr/releases/download/v1.0/"
_RELEASE_HOMR = "https://github.com/liebharc/homr/releases/download/onnx_checkpoints/"
_HOMR_617 = "pytorch_model_617-b37c78a93962ecd3b4d64c17c1e4e9452e695497"

# hash_key: clave en AppData.hashes (globals.py) del zip de ESA fuente.
# extracted_name: nombre del archivo dentro del zip, si no coincide con el que
#   espera configs.py (se renombra despues de descomprimir).
_MODEL_SOURCES = {
    "segnet_308_int8": [
        {"url": _RELEASE_PROPIO + "segnet_308_int8.zip", "hash_key": "segnet_308_int8.zip"},
        {"url": _RELEASE_ANDROMR + "segnet_308_int8.zip", "hash_key": "segnet_308_int8.zip"},
    ],
    "encoder_414_int8": [
        {"url": _RELEASE_PROPIO + "encoder_414_int8.zip", "hash_key": "encoder_414_int8.zip"},
        {"url": _RELEASE_ANDROMR + "encoder_414_int8.zip", "hash_key": "encoder_414_int8.zip"},
    ],
    # ---- Modelo 617 (el actual, ver homr/transformer/configs.py) ----
    # Encoder: el nuestro es el fp32 de homr cuantizado a int8 con onnxruntime
    # (17 MB, mismos simbolos). Respaldo: el fp32 original de homr (53 MB),
    # que funciona igual pero pesa y tarda mas.
    "encoder_617_int8": [
        {"url": _RELEASE_PROPIO_V2 + "encoder_617_int8.zip", "hash_key": "encoder_617_int8.zip"},
        {
            "url": _RELEASE_HOMR + f"encoder_{_HOMR_617}.zip",
            "hash_key": f"encoder_{_HOMR_617}.zip",
            "extracted_name": f"encoder_{_HOMR_617}.onnx",
        },
    ],
    # Decoder: ya viene cuantizado y con logits en el release de homr; el
    # nuestro es el MISMO archivo con otro nombre.
    "decoder_617_logits": [
        {
            "url": _RELEASE_PROPIO_V2 + "decoder_617_logits.zip",
            "hash_key": "decoder_617_logits.zip",
        },
        {
            "url": _RELEASE_HOMR + f"decoder_{_HOMR_617}.zip",
            "hash_key": f"decoder_{_HOMR_617}.zip",
            "extracted_name": f"decoder_{_HOMR_617}.onnx",
        },
    ],
    # ---- Modelo 414 (anterior): se conserva para poder volver atras ----
    # Decoder con LOGITS: permite reintentar por la segunda mejor opcion cuando la
    # decodificacion se desvia (ver decoder_inference.py y staff_parsing.py).
    #
    # El de nuestro release se genero a partir del decoder_414_int8 de Andromr
    # sacandole del grafo los ArgMax+Squeeze finales: es el MISMO modelo y se
    # verifico que el argmax de sus logits da exactamente los mismos tokens (y
    # la misma cache) que el original en todos los pasos.
    #
    # Ultimo recurso: el decoder de Andromr tal cual, con el argmax horneado.
    # decoder_inference.py detecta solo que no trae logits (has_logits) y
    # funciona igual, solo que sin el reintento por segunda opcion.
    "decoder_414_logits": [
        {"url": _RELEASE_PROPIO + "decoder_414_logits.zip", "hash_key": "decoder_414_logits.zip"},
        {
            "url": _RELEASE_ANDROMR + "decoder_414_int8.zip",
            "hash_key": "decoder_414_int8.zip",
            "extracted_name": "decoder_414_int8.onnx",
        },
    ],
}


def _descargar_modelo(model: str) -> bool:
    """Prueba las fuentes de un modelo en orden. True si alguna funciono."""
    base_name = os.path.basename(model).split(".")[0]
    fuentes = _MODEL_SOURCES.get(
        base_name, [{"url": _RELEASE_ANDROMR + base_name + ".zip", "hash_key": base_name + ".zip"}]
    )
    destination_dir = os.path.dirname(model)
    for fuente in fuentes:
        downloaded_zip = os.path.join(destination_dir, fuente["hash_key"])
        try:
            eprint(f"Downloading {base_name} from {fuente['url']}")
            if not download_utils.download_file(fuente["url"], downloaded_zip, fuente["hash_key"]):
                continue
            download_utils.unzip_file(downloaded_zip, destination_dir)
            # Si el zip trae el archivo con OTRO nombre, se renombra al que espera
            # configs.py; si no, la app lo seguiria viendo como faltante y lo
            # volveria a descargar en cada arranque.
            extraido = os.path.join(destination_dir, fuente.get("extracted_name", ""))
            if fuente.get("extracted_name") and os.path.exists(extraido) and extraido != model:
                os.replace(extraido, model)
            if os.path.exists(model):
                return True
        except Exception as e:
            eprint(f"Download of {base_name} from {fuente['url']} failed: {e}")
        finally:
            if os.path.exists(downloaded_zip):
                os.remove(downloaded_zip)
    return False


def download_weights(pytest: bool = False) -> tuple[bool, str]:
    try:
        error_occured = False
        missing_models = check_for_missing_models(pytest=pytest)

        # if we run it inside a test it should not just skip the models
        if len(missing_models) == 0:
            return False, ""  # no error occured

        appdata.downloaded_assets = f"Downloaded 0 of {len(missing_models)}"

        eprint("Downloading", len(missing_models), "models - this is only required once")
        for idx, model in enumerate(missing_models):
            if not _descargar_modelo(model):
                error_occured = True

            appdata.downloaded_assets = f"Downloaded {idx + 1} of {len(missing_models)}"

    except Exception as e:
        error_msg = f"An error occured while trying to download the models: {e}"
        eprint(error_msg)
        error_occured = True
        return error_occured, error_msg
    return error_occured, "The downloaded file is not the same as expected. Please redownload"


def check_for_missing_models(pytest: bool = False) -> list:
    """
    Checks for missing models and returns a list with all the links to the missing models.
    """
    models = [
        segnet_path_tflite,
        default_config.filepaths.encoder_path,
        default_config.filepaths.decoder_path,
    ]
    if platform == "android":
        delete_unused_models(models)
    missing_models = [model for model in models if not os.path.exists(model)]
    if pytest:
        return models
    else:
        return missing_models


def delete_unused_models(models_used):
    models = os.listdir(MODEL_STORAGE)
    unused_models = [
        os.path.join(MODEL_STORAGE, x)
        for x in models
        if os.path.join(MODEL_STORAGE, x) not in models_used
    ]
    print(f"Deleting: {unused_models}")
    for path in unused_models:
        os.remove(path)


def homr(path, output_path):
    t0 = perf_counter()
    config = ProcessingConfig(False, False, False, False, -1, False)
    xml_generator_args = XmlGeneratorArguments(False, False, False)
    out_path = process_image(path, config, xml_generator_args, output_path=output_path)
    eprint(f"Homr took {perf_counter() - t0} seconds.")
    return out_path


if __name__ == "__main__":
    homr("test_data/entertainer/entertainer.png")
