import os
import json
import logging
from typing import List, Dict, Tuple, Any, Optional
import cv2
import numpy as np
from pdf2image import convert_from_path

logging.basicConfig(level=logging.INFO, format='%(asctime)s - [%(levelname)s] - %(message)s')
logger = logging.getLogger("OMR_Robust_Extractor")


class RobustMeasureExtractor:
    """
    Extrae los compases (measures) de una partitura, agrupando los pentagramas
    en sistemas completos (por ejemplo, agudo+bajo en piano) antes de buscar
    las barras de compás, en lugar de tratar cada pentagrama como un sistema
    independiente.
    """

    def __init__(self, dpi: int = 300, staves_per_system: Optional[int] = None):
        self.dpi = dpi
        self.min_bar_distance = 40
        # Si el usuario ya sabe cuántos pentagramas tiene cada sistema
        # (2 para piano, 1 para instrumento solista, 4 para cuarteto, etc.)
        # se puede fijar aquí. Si es None, se detecta automáticamente.
        self.staves_per_system = staves_per_system

    # ------------------------------------------------------------------ #
    # Carga de documento
    # ------------------------------------------------------------------ #

    def convert_pdf_to_images(self, pdf_path: str) -> List[np.ndarray]:
        logger.info(f"Convirtiendo PDF a {self.dpi} DPI...")
        try:
            images = convert_from_path(pdf_path, dpi=self.dpi)
            return [cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR) for img in images]
        except Exception as e:
            logger.error(f"Error al convertir PDF: {str(e)}")
            raise

    def preprocess_image(self, img: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        return gray, thresh

    def _preprocess_adaptive(self, gray: np.ndarray) -> np.ndarray:
        # Umbral adaptativo (local): en escaneos/PDFs limpios da un
        # resultado parecido al de Otsu, pero en capturas de pantalla o
        # fotos con compresión JPEG y contraste desparejo, Otsu suele
        # "romper" las líneas del pentagrama en tramos de distinta
        # densidad a lo largo de la página, mientras que el umbral local
        # se ajusta a cada zona y las mantiene continuas.
        return cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV,
            25, 10
        )

    def _pick_best_binarization(self, gray: np.ndarray) -> Tuple[np.ndarray, np.ndarray, List[Dict[str, Any]]]:
        """
        Prueba varios métodos de detección de líneas y se queda con el que
        produzca más pentagramas "limpios" (de exactamente 5 líneas con
        espaciado regular):
          1. Otsu + proyección  -> gana en escaneos/PDFs limpios
          2. Adaptativo + proyección -> gana con compresión JPEG leve
          3. Adaptativo + Hough -> gana en capturas de pantalla / fotos de
             baja calidad, donde las líneas se ven interrumpidas
        Todos son algoritmos clásicos de visión (sin IA), aptos para
        correr en un celular.
        """
        _, otsu_thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        adaptive_thresh = self._preprocess_adaptive(gray)

        candidates = []

        # 1 y 2: proyección sobre cada binarización
        for thresh in (otsu_thresh, adaptive_thresh):
            horiz_mask = self._compute_horiz_mask(thresh)
            line_groups = self._detect_staff_line_rows(thresh, horiz_mask)
            staves = self._group_lines_into_staves(line_groups)
            clean_staves = sum(1 for s in staves if s["n_lines"] == 5)
            candidates.append((clean_staves, thresh, horiz_mask, staves))

        # 3: Hough sobre la binarización adaptativa (la más completa)
        hough_groups = self._detect_staff_line_rows_hough(adaptive_thresh)
        hough_staves = self._group_lines_into_staves(hough_groups)
        hough_clean = sum(1 for s in hough_staves if s["n_lines"] == 5)
        hough_horiz_mask = self._compute_horiz_mask(adaptive_thresh)
        candidates.append((hough_clean, adaptive_thresh, hough_horiz_mask, hough_staves))

        # Ante empate se respeta el orden (Otsu primero), por ser el más
        # predecible en el caso típico de PDFs/escaneos limpios.
        best = max(candidates, key=lambda c: c[0])
        _, best_thresh, best_horiz_mask, best_staves = best
        return best_thresh, best_horiz_mask, best_staves

    # ------------------------------------------------------------------ #
    # Paso 1: detectar líneas de pentagrama individuales
    # ------------------------------------------------------------------ #

    def _compute_horiz_mask(self, thresh: np.ndarray) -> np.ndarray:
        height, width = thresh.shape
        horizontal_size = max(20, width // 40)
        horiz_structure = cv2.getStructuringElement(cv2.MORPH_RECT, (horizontal_size, 1))
        horiz_mask = cv2.erode(thresh, horiz_structure)
        horiz_mask = cv2.dilate(horiz_mask, horiz_structure)
        return horiz_mask

    def _detect_staff_line_rows(self, thresh: np.ndarray, horiz_mask: np.ndarray) -> List[Tuple[int, int]]:
        """
        Devuelve una lista de (y_start, y_end) para cada FILA de línea de
        pentagrama real (no confundir con vigas/ligaduras). Una línea de
        pentagrama es una de las pocas líneas que atraviesan prácticamente
        todo el ancho útil de la página, por lo que su densidad horizontal
        es mucho mayor y más estable que la de una viga de corcheas o una
        ligadura, que sólo cubre el ancho de un grupo de notas.
        """
        row_projection = np.sum(horiz_mask > 0, axis=1)
        if row_projection.max() == 0:
            return []

        # --- Limpieza previa: descartar bloques anormalmente gruesos ---
        # Una línea de pentagrama real es un trazo fino (unos pocos
        # píxeles). Barras de navegación de capturas de pantalla, bordes
        # negros de escaneo, logos, etc. también pueden tener densidad
        # horizontal alta, pero son mucho más gruesos que una línea real,
        # y si no se descartan distorsionan el umbral adaptativo (que se
        # calcula en base al máximo de densidad de la página).
        loose_threshold = 0.3 * row_projection.max()
        loose_rows = np.where(row_projection > loose_threshold)[0]
        cleaned_projection = row_projection.copy()
        if len(loose_rows) > 0:
            start = loose_rows[0]
            prev = loose_rows[0]

            def _flag_if_thick(a, b):
                if (b - a + 1) > 12:  # ninguna línea de pentagrama real es tan gruesa
                    cleaned_projection[a:b + 1] = 0

            for y in loose_rows[1:]:
                if y - prev > 3:
                    _flag_if_thick(start, prev)
                    start = y
                prev = y
            _flag_if_thick(start, prev)

        if cleaned_projection.max() == 0:
            return []

        # Umbral adaptativo: una línea de pentagrama real está cerca del
        # máximo de densidad de la página (las vigas/ligaduras se quedan
        # muy por debajo porque no cruzan toda la página).
        threshold = 0.6 * cleaned_projection.max()
        active_rows = np.where(cleaned_projection > threshold)[0]
        if len(active_rows) == 0:
            return []

        groups = []
        start = active_rows[0]
        prev = active_rows[0]
        for y in active_rows[1:]:
            if y - prev > 3:
                groups.append((int(start), int(prev)))
                start = y
            prev = y
        groups.append((int(start), int(prev)))
        return groups

    def _detect_staff_line_rows_hough(self, thresh: np.ndarray) -> List[Tuple[int, int]]:
        """
        Detecta líneas de pentagrama con la transformada de Hough
        probabilística (cv2.HoughLinesP). A diferencia del método por
        proyección (que exige que toda la fila tenga alta densidad de
        tinta y por eso falla cuando la imagen está comprimida o la línea
        se ve interrumpida por notas encima), Hough reconstruye segmentos
        de recta aunque tengan huecos, así que es mucho más robusto en
        capturas de pantalla y fotos de baja calidad.

        Es un algoritmo clásico de visión por computadora (sin IA, sin
        red neuronal): liviano y apto para correr en un celular.
        """
        height, width = thresh.shape
        lines = cv2.HoughLinesP(
            thresh, 1, np.pi / 180,
            threshold=100,
            minLineLength=width // 4,   # una línea de pentagrama es larga
            maxLineGap=20               # tolera cortes por notas/plicas encima
        )
        if lines is None:
            return []

        centers = []
        for l in lines:
            x1, y1, x2, y2 = l[0]
            # sólo segmentos casi perfectamente horizontales y largos
            if abs(y2 - y1) <= 2 and abs(x2 - x1) > width // 5:
                centers.append((y1 + y2) // 2)
        if not centers:
            return []

        centers.sort()
        # Fusionar detecciones que caen sobre la misma línea física
        # (Hough suele devolver varios segmentos por línea).
        groups = []
        start = centers[0]
        prev = centers[0]
        for y in centers[1:]:
            if y - prev > 4:
                groups.append((int(start), int(prev)))
                start = y
            prev = y
        groups.append((int(start), int(prev)))
        return groups

    # ------------------------------------------------------------------ #
    # Paso 2: agrupar líneas en pentagramas (grupos de 5)
    # ------------------------------------------------------------------ #

    def _group_lines_into_staves(self, line_groups: List[Tuple[int, int]]) -> List[Dict[str, Any]]:
        """
        Agrupa las líneas detectadas de a 5 (un pentagrama estándar),
        usando el espaciado local entre líneas para decidir dónde termina
        un pentagrama y empieza el siguiente.
        """
        if not line_groups:
            return []

        centers = [(a + b) / 2.0 for a, b in line_groups]

        staves = []
        current = [0]
        for i in range(1, len(centers)):
            gap = centers[i] - centers[i - 1]
            prev_gap = centers[i - 1] - centers[i - 2] if i >= 2 and len(current) > 1 else gap
            # Una nueva línea pertenece al mismo pentagrama si el salto es
            # comparable al espaciado interno ya visto en el pentagrama actual.
            if len(current) < 5 and (len(current) == 1 or gap < 1.8 * prev_gap):
                current.append(i)
            else:
                staves.append(current)
                current = [i]
        staves.append(current)

        result = []
        for idx_list in staves:
            if len(idx_list) < 3:
                # Ruido: descartamos grupos con muy pocas líneas (no es un
                # pentagrama completo, probablemente una detección espuria).
                continue
            top = line_groups[idx_list[0]][0]
            bottom = line_groups[idx_list[-1]][1]
            spacing = (bottom - top) / max(1, (len(idx_list) - 1))
            result.append({
                "top": top,
                "bottom": bottom,
                "line_spacing": spacing,
                "n_lines": len(idx_list),
            })

        # Filtro por espaciado: todos los pentagramas reales de una misma
        # página comparten (casi) el mismo espaciado entre líneas. Un
        # bloque con un espaciado muy distinto de la mediana no es un
        # pentagrama sino ruido con forma de líneas paralelas: barra de
        # navegación de una captura de pantalla, borde del papel, tabla,
        # etc. Se descarta.
        if len(result) >= 3:
            spacings = sorted(s["line_spacing"] for s in result)
            median_spacing = spacings[len(spacings) // 2]
            if median_spacing > 0:
                result = [s for s in result
                          if 0.6 * median_spacing <= s["line_spacing"] <= 1.6 * median_spacing]

        return result

    def _has_brace(self, thresh: np.ndarray, horiz_mask: np.ndarray,
                    staff_a: Dict[str, Any], staff_b: Dict[str, Any]) -> bool:
        """
        Detecta si dos pentagramas consecutivos están unidos por una llave
        o corchete (brace/bracket) en el margen izquierdo, como el que
        conecta los pentagramas de agudo y bajo en una partitura de piano.
        Es una señal mucho más directa y confiable que comparar distancias
        en píxeles, porque el editor de partituras dibuja esa llave
        justamente para indicar "estos pentagramas son un solo sistema".
        """
        gap_top, gap_bottom = staff_a["bottom"], staff_b["top"]
        if gap_bottom <= gap_top:
            return False

        # x0 = borde izquierdo real del pentagrama (donde arrancan las
        # líneas horizontales), usando horiz_mask para no confundirse con
        # la llave misma (que no es una línea horizontal larga y por lo
        # tanto ya quedó filtrada de horiz_mask).
        band = horiz_mask[staff_a["top"]:staff_a["bottom"] + 1, :]
        xs = np.where(band.sum(axis=0) > 0)[0]
        if len(xs) == 0:
            return False
        x0 = int(xs.min())

        x_start = max(0, x0 - 70)
        x_end = max(1, x0 - 5)
        if x_end <= x_start:
            return False

        search_region = thresh[gap_top:gap_bottom, x_start:x_end]
        if search_region.size == 0:
            return False

        coverage = float((search_region.sum(axis=1) > 0).mean())
        return coverage > 0.6

    # ------------------------------------------------------------------ #
    # Paso 3: agrupar pentagramas en sistemas (por ejemplo, piano = 2)
    # ------------------------------------------------------------------ #

    def _group_staves_into_systems(self, staves: List[Dict[str, Any]],
                                    thresh: np.ndarray, horiz_mask: np.ndarray) -> List[List[Dict[str, Any]]]:
        """
        Decide qué pentagramas consecutivos pertenecen al mismo sistema
        (por ejemplo agudo+bajo en piano) y cuáles son sistemas distintos.

        Método principal: buscar la llave/corchete que el editor de la
        partitura dibuja para unir los pentagramas de un mismo sistema
        (ver _has_brace). Es una señal directa y no depende de comparar
        distancias, que pueden variar de una línea a otra según cuánto
        texto/dinámica haya entre sistemas.

        Si no se detecta ninguna llave en toda la página (partituras de
        un solo pentagrama por sistema, por ejemplo), se usa como
        respaldo un agrupamiento por distancia entre pentagramas.
        """
        if not staves:
            return []
        if len(staves) == 1:
            return [[staves[0]]]

        if self.staves_per_system is not None and self.staves_per_system > 1:
            group_size = self.staves_per_system
            groups = []
            for i in range(0, len(staves), group_size):
                groups.append(staves[i:i + group_size])
            return groups

        brace_flags = [self._has_brace(thresh, horiz_mask, staves[i], staves[i + 1])
                        for i in range(len(staves) - 1)]

        if any(brace_flags):
            systems = []
            current = [staves[0]]
            for i, has_brace in enumerate(brace_flags):
                if not has_brace:
                    systems.append(current)
                    current = [staves[i + 1]]
                else:
                    current.append(staves[i + 1])
            systems.append(current)
            return systems

        # --- Respaldo: no se detectó ninguna llave en la página ---
        gaps = [staves[i + 1]["top"] - staves[i]["bottom"] for i in range(len(staves) - 1)]
        split_value = self._find_gap_split(gaps)

        def build_systems(split_value):
            systems, sizes = [], []
            current = [staves[0]]
            for i, gap in enumerate(gaps):
                is_intra_system = split_value is not None and gap < split_value
                if not is_intra_system:
                    systems.append(current)
                    sizes.append(len(current))
                    current = [staves[i + 1]]
                else:
                    current.append(staves[i + 1])
            systems.append(current)
            sizes.append(len(current))
            return systems, sizes

        systems, sizes = build_systems(split_value)

        # Validación: en una partitura bien tipografiada todos los sistemas
        # de una misma página deberían tener la misma cantidad de
        # pentagramas. Si el agrupamiento automático no produce un patrón
        # consistente, preferimos ser conservadores y no agrupar.
        if split_value is not None and len(set(sizes)) > 1:
            systems, sizes = build_systems(None)

        return systems

    @staticmethod
    def _find_gap_split(gaps: List[float]) -> Optional[float]:
        """
        Separa la lista de espacios entre pentagramas en dos grupos
        (espacios chicos "intra-sistema" vs. grandes "entre sistemas")
        usando un 1D k-means (k=2). Devuelve el valor umbral entre ambos
        grupos, o None si no hay una separación real (por ejemplo,
        partituras de un solo pentagrama por sistema).
        """
        if len(gaps) < 2:
            return None
        unique_vals = sorted(set(gaps))
        if len(unique_vals) < 2:
            return None

        c1, c2 = unique_vals[0], unique_vals[-1]
        for _ in range(50):
            g1 = [v for v in gaps if abs(v - c1) <= abs(v - c2)]
            g2 = [v for v in gaps if abs(v - c1) > abs(v - c2)]
            if not g1 or not g2:
                return None
            new_c1 = sum(g1) / len(g1)
            new_c2 = sum(g2) / len(g2)
            converged = abs(new_c1 - c1) < 0.5 and abs(new_c2 - c2) < 0.5
            c1, c2 = new_c1, new_c2
            if converged:
                break

        low, high = min(c1, c2), max(c1, c2)
        # Si los dos grupos quedaron demasiado cerca entre sí, no hay una
        # separación real: todos los espacios son "del mismo tipo".
        if high < low * 1.3:
            return None
        return (low + high) / 2.0

    # ------------------------------------------------------------------ #
    # Paso 4: detectar barras de compás dentro de cada sistema
    # ------------------------------------------------------------------ #

    def _detect_barlines(self, thresh: np.ndarray, y_min: int, y_max: int, width: int,
                          gap_ranges: Optional[List[Tuple[int, int]]] = None) -> List[int]:
        system_height = y_max - y_min
        if system_height <= 0:
            return []

        def crosses_all_gaps(x: int) -> bool:
            # Una barra de compás real es prácticamente lo único que tiene
            # tinta continua en el hueco vacío ENTRE pentagramas
            # (agudo/bajo). Una plica larga o un acorde puede alcanzar
            # buena parte de la altura del sistema sin cruzar ese hueco de
            # punta a punta, así que lo usamos para descartar falsos
            # positivos.
            for gap_top, gap_bottom in gap_ranges or []:
                if gap_bottom <= gap_top:
                    continue
                band = thresh[gap_top:gap_bottom, max(0, x - 2):x + 3]
                if band.size == 0:
                    return False
                coverage = (band.sum(axis=1) > 0).mean()
                if coverage < 0.9:
                    return False
            return True

        def detect(v_frac: float, thr_frac: float) -> List[int]:
            v_size = max(15, int(system_height * v_frac))
            vert_structure = cv2.getStructuringElement(cv2.MORPH_RECT, (1, v_size))
            region = thresh[y_min:y_max, :]
            vert_mask = cv2.erode(region, vert_structure)
            vert_mask = cv2.dilate(vert_mask, vert_structure)

            col_projection = np.sum(vert_mask > 0, axis=0)
            active = np.where(col_projection > system_height * thr_frac)[0]
            if gap_ranges:
                active = np.array([x for x in active if crosses_all_gaps(int(x))])

            # Fusionar columnas cercanas (≤15px), que corresponden al mismo
            # trazo vertical detectado por duplicado (una barra o una plica
            # gruesa suele activar varias columnas contiguas). No se
            # encadenan trazos separados por más que eso: una barra real y
            # la plica del primer acorde del compás siguiente pueden estar a
            # ~30px, y encadenarlas correría la barra o se comería compases.
            bars = []
            if len(active) > 0:
                run = [active[0]]
                for col in active[1:]:
                    if col - run[-1] <= 15:
                        run.append(col)
                    else:
                        bars.append(int(np.mean(run)))
                        run = [col]
                bars.append(int(np.mean(run)))
            return bars

        # Intento 1: parámetros estrictos (funcionan bien en alta
        # resolución / PDFs limpios). Intento 2: si se detectan muy pocas
        # barras internas (típico de imágenes de baja resolución, donde la
        # barra se "corta" en los huecos entre pentagramas al erosionar),
        # se reintenta con parámetros más laxos. En ese caso el filtro del
        # hueco vacío (crosses_all_gaps) es lo que evita falsos positivos.
        bar_lines_x = detect(0.75, 0.80)
        if gap_ranges and len(bar_lines_x) < 3:
            relaxed = detect(0.55, 0.60)
            if len(relaxed) > len(bar_lines_x):
                bar_lines_x = relaxed

        # Filtro de arpegios: descartar candidatas que en realidad son
        # símbolos de ARPEGIO (la línea ondulada en zigzag que se dibuja a
        # la izquierda de un acorde para tocarlo desplegado). Un arpegio
        # ocupa una franja vertical parecida a una barra y puede cruzar el
        # hueco entre pentagramas, pero serpentea: su trazo se corre de
        # columna fila a fila, mientras que una barra de compás real es
        # recta (trazo angosto y en la misma columna casi toda su altura).
        #
        # Regla: una candidata "ondulada" se descarta SÓLO si además tiene
        # una barra recta cerca (a menos de ~0.7 del ancho de compás
        # típico). Eso caracteriza al arpegio redundante que aparece junto
        # a los acordes de un pasaje denso. Si la candidata ondulada es la
        # única división en su zona, se conserva: puede haber una barra de
        # compás real "detrás" del arpegio (arpegio y barra en la misma x).
        straight_flags = {x: self._looks_like_straight_barline(thresh, x, y_min, y_max)
                          for x in bar_lines_x}
        straight_xs = [x for x in bar_lines_x if straight_flags[x]]

        measure_width = None
        if len(straight_xs) >= 2:
            sgaps = sorted(straight_xs[i + 1] - straight_xs[i]
                           for i in range(len(straight_xs) - 1))
            measure_width = sgaps[len(sgaps) // 2]

        def is_redundant_arpeggio(x: int) -> bool:
            if straight_flags[x] or measure_width is None or measure_width <= 0:
                return False
            # Debe tener una barra recta cerca (el arpegio acompaña a un
            # acorde que está pegado a una barra real ya detectada).
            has_straight_neighbor = any(
                sx != x and abs(x - sx) < 0.7 * measure_width for sx in straight_xs
            )
            if not has_straight_neighbor:
                # Es la única división en su zona: puede haber una barra de
                # compás real "detrás" del arpegio. Se conserva.
                return False
            # Aun teniendo una barra recta cerca, si al quitar esta
            # candidata quedara un compás anormalmente ancho (más de ~1.6
            # veces el ancho típico), significa que acá sí hacía falta una
            # división (barra real oculta tras el arpegio): se conserva.
            left = max((s for s in straight_xs if s < x), default=None)
            right = max([s for s in bar_lines_x if s > x and s != x], default=None)
            right = min((s for s in bar_lines_x if s > x), default=None)
            if left is not None and right is not None:
                if (right - left) > 1.3 * measure_width:
                    return False
            return True

        bar_lines_x = [x for x in bar_lines_x if not is_redundant_arpeggio(x)]

        start_margin = int(width * 0.06)
        end_margin = int(width * 0.97)

        if not bar_lines_x or bar_lines_x[0] > width * 0.2:
            bar_lines_x.insert(0, start_margin)
        if bar_lines_x[-1] < width * 0.8:
            bar_lines_x.append(end_margin)

        return sorted(set(bar_lines_x))

    def _looks_like_straight_barline(self, thresh: np.ndarray, xc: int,
                                     y_min: int, y_max: int) -> bool:
        """
        Devuelve True si la columna xc parece una barra de compás recta, y
        False si parece un arpegio ondulado (u otro trazo serpenteante).

        Mide, fila por fila dentro de una ventana angosta centrada en xc,
        el ancho horizontal que ocupa la tinta (ignorando las filas donde
        la ventana está casi llena, que son las líneas del pentagrama). En
        una barra recta ese ancho es chico en casi todas las filas; en un
        arpegio, el trazo se ensancha/desplaza y el ancho por fila es
        mayor en muchas filas.
        """
        halfw = 6
        x0 = max(0, xc - halfw)
        x1 = min(thresh.shape[1], xc + halfw + 1)
        win = thresh[y_min:y_max, x0:x1]
        if win.size == 0:
            return True
        full = win.shape[1]

        narrow_rows = 0
        total_rows = 0
        for r in range(win.shape[0]):
            cols = np.where(win[r] > 0)[0]
            if len(cols) == 0 or len(cols) >= full - 2:
                # fila vacía o línea de pentagrama (casi llena): se ignora
                continue
            total_rows += 1
            if (cols.max() - cols.min() + 1) <= 3:
                narrow_rows += 1

        if total_rows < 10:
            # muy poca evidencia; no arriesgamos a descartar una barra real
            return True

        narrow_fraction = narrow_rows / total_rows
        # Umbral calibrado: barras rectas ~0.85-0.97, arpegios ~0.25-0.60.
        return narrow_fraction >= 0.72

    # ------------------------------------------------------------------ #
    # Orquestación por página / documento
    # ------------------------------------------------------------------ #

    def process_document(self, file_path: str) -> Dict[str, Any]:
        _, ext = os.path.splitext(file_path.lower())
        images = []

        if ext == ".pdf":
            images = self.convert_pdf_to_images(file_path)
        elif ext in [".png", ".jpg", ".jpeg", ".tiff"]:
            img = cv2.imread(file_path)
            if img is None:
                raise FileNotFoundError(f"No se pudo cargar la imagen: {file_path}")
            images = [img]
        else:
            raise ValueError(f"Formato no soportado: {ext}")

        output_data = {"document": os.path.basename(file_path), "total_pages": len(images), "pages": []}

        for page_idx, img in enumerate(images):
            height, width, _ = img.shape
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            thresh, horiz_mask, staves = self._pick_best_binarization(gray)
            systems = self._group_staves_into_systems(staves, thresh, horiz_mask)

            measures = []
            measure_counter = 1

            for sys_idx, member_staves in enumerate(systems):
                raw_y_min = member_staves[0]["top"]
                raw_y_max = member_staves[-1]["bottom"]
                gap_ranges = [(member_staves[i]["bottom"], member_staves[i + 1]["top"])
                              for i in range(len(member_staves) - 1)]

                # Un pequeño margen arriba/abajo para cubrir plicas, ligaduras
                # y acentos pegados a la primera/última línea del sistema.
                margin = max(10, int((raw_y_max - raw_y_min) * 0.08))
                y_min = max(0, raw_y_min - margin)
                y_max = min(height, raw_y_max + margin)

                bar_lines_x = self._detect_barlines(thresh, y_min, y_max, width, gap_ranges)

                for i in range(len(bar_lines_x) - 1):
                    measures.append({
                        "measure_index": measure_counter,
                        "system_index": sys_idx + 1,
                        "bounding_box": {
                            "x": int(bar_lines_x[i]),
                            "y": int(y_min),
                            "width": int(bar_lines_x[i + 1] - bar_lines_x[i]),
                            "height": int(y_max - y_min),
                        }
                    })
                    measure_counter += 1

            self._save_debug_image(img.copy(), measures, page_idx)

            output_data["pages"].append({
                "page_number": page_idx + 1,
                "viewport_width": width,
                "viewport_height": height,
                "n_systems_detected": len(systems),
                "measures": measures
            })

        return output_data

    def _save_debug_image(self, img: np.ndarray, measures: List[Dict], page_idx: int):
        for m in measures:
            box = m["bounding_box"]
            cv2.rectangle(img, (box["x"], box["y"]), (box["x"] + box["width"], box["y"] + box["height"]), (0, 0, 255), 2)
            cv2.putText(img, f"M{m['measure_index']}", (box["x"] + 5, box["y"] + 25),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 0, 0), 2)
        debug_filename = f"debug_page_{page_idx + 1}.jpg"
        cv2.imwrite(debug_filename, img)
        logger.info(f"Imagen de debug guardada: {debug_filename}")


if __name__ == "__main__":
    import sys
    print("measure_extractor_v3 -- con deteccion de corchete/llave (brace)")
    test_file = sys.argv[1] if len(sys.argv) > 1 else "entertainer.png"
    extractor = RobustMeasureExtractor()

    if os.path.exists(test_file):
        try:
            result = extractor.process_document(test_file)
            output_json_path = "spatial_measures.json"
            with open(output_json_path, "w", encoding="utf-8") as f:
                json.dump(result, f, indent=4, ensure_ascii=False)
            print(f"\n--- EXTRACCIÓN COMPLETADA EXITOSAMENTE ---")
            print(f"JSON exportado a: {output_json_path}")
            print(f"Páginas procesadas: {result['total_pages']}")
            for page in result["pages"]:
                print(f" -> Página {page['page_number']}: {page['n_systems_detected']} sistemas, "
                      f"{len(page['measures'])} compases.")
        except Exception as e:
            print(f"Error durante el procesamiento: {e}")
            raise
    else:
        print(f"Por favor, coloca un archivo válido en '{test_file}' para probar el script.")
