"""
comparar_por_categoria.py
-------------------------
Compara el MusicXML que genera homr contra una version CORRECTA de la misma
partitura (exportada de MuseScore, IMSLP, etc.) y separa los errores por
categoria, para saber QUE falla y cuanto:

  - barras de compas: compases fusionados (falta una barra) o partidos/inventados
    (barra de mas),
  - alturas (notas equivocadas),
  - ritmo (las notas no arrancan donde deben dentro del compas),
  - adornos (notas de adorno no detectadas o inventadas),
  - 8va (pasajes con 8va leidos una octava abajo).
  - repeticiones (|: :| y comienzo/fin de casillas 1a/2a, que el reproductor
    sigue en "Hasta el final").

La validacion de homr (rate_validation_result.py) da un solo porcentaje global,
que no dice si conviene reentrenar para barras, para adornos o para ritmo.

Los compases de ambos archivos se emparejan por CONTENIDO (alineamiento de
secuencias), no por numero: si homr fusiona dos compases, todos los siguientes
quedarian corridos y se contarian mal.

Uso:
    python -m validation.comparar_por_categoria --ref correcta.musicxml --homr salida.musicxml
    python -m validation.comparar_por_categoria --carpeta casos/
        (cada subcarpeta: un archivo con "reference" en el nombre + la salida de homr)

Acepta .musicxml, .xml y .mxl (comprimido, el que exporta MuseScore).
Solo usa la stdlib.
"""

import argparse
import json
import os
import sys
import xml.etree.ElementTree as ET  # noqa: S405 - archivos propios, no de terceros
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction

_PASOS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_NOMBRES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]


@dataclass
class Compas:
    numero: str
    # (pentagrama, midi) de las notas reales (sin adornos). En la referencia es
    # la altura que SUENA (MusicXML guarda la altura real aunque haya 8va).
    alturas: Counter = field(default_factory=Counter)
    # Lo mismo pero como esta ESCRITO (sin aplicar el 8va). En homr es igual a
    # 'alturas' porque homr no conoce el 8va.
    escritas: Counter = field(default_factory=Counter)
    adornos: Counter = field(default_factory=Counter)
    # pentagrama -> conjunto de instantes (en negras) donde arranca alguna nota
    ataques: dict = field(default_factory=dict)
    con_8va: bool = False
    # Repeticiones y casillas: "|:", ":|", "1." (empieza casilla 1), "]" (fin de casilla)
    marcas: set = field(default_factory=set)


# ----------------------------------------------------------------------
# Lectura
# ----------------------------------------------------------------------

def _leer_raiz(ruta):
    if ruta.lower().endswith(".mxl"):
        with zipfile.ZipFile(ruta) as z:
            principal = None
            if "META-INF/container.xml" in z.namelist():
                cont = ET.fromstring(z.read("META-INF/container.xml"))  # noqa: S314
                rf = cont.find(".//{*}rootfile")
                if rf is not None:
                    principal = rf.get("full-path")
            if principal is None:
                principal = next(n for n in z.namelist()
                                 if n.endswith(".xml") and not n.startswith("META-INF"))
            return ET.fromstring(z.read(principal))  # noqa: S314
    return ET.parse(ruta).getroot()  # noqa: S314


def _midi(pitch):
    paso = _PASOS.get(pitch.findtext("step", "C"), 0)
    alter = float(pitch.findtext("alter") or 0)
    octava = int(pitch.findtext("octave", "4"))
    return int(round((octava + 1) * 12 + paso + alter))


def leer_compases(ruta):
    """Devuelve la lista de Compas (solo los que tienen notas, igual que el
    reproductor: homr crea compases artificiales con solo una barra)."""
    raiz = _leer_raiz(ruta)
    partes = raiz.findall("part")
    # Varias partes (algunas exportaciones separan las manos, p. ej. el DCML):
    # se combinan por posicion y los pentagramas se numeran SEGUIDOS entre
    # partes (1, 2, ...), como los numera homr dentro de una sola parte. Asi la
    # mano izquierda en una parte aparte sigue siendo el pentagrama 2.
    por_parte = []
    base = 0
    for p in partes:
        por_parte.append(_leer_parte(p, base_pentagrama=base))
        base += _cantidad_de_pentagramas(p)
    if not por_parte:
        return []
    combinados = []
    for i in range(max(len(x) for x in por_parte)):
        c = None
        for lista in por_parte:
            if i >= len(lista):
                continue
            if c is None:
                c = lista[i]
                continue
            o = lista[i]
            c.alturas.update(o.alturas)
            c.escritas.update(o.escritas)
            c.adornos.update(o.adornos)
            c.ataques.update(o.ataques)
            c.con_8va = c.con_8va or o.con_8va
            c.marcas |= o.marcas
        combinados.append(c)
    return [c for c in combinados if c.alturas or c.adornos or c.ataques]


def _cantidad_de_pentagramas(parte):
    staves = parte.find(".//attributes/staves")
    try:
        return max(1, int(staves.text)) if staves is not None else 1
    except (TypeError, ValueError):
        return 1


def _leer_parte(parte, base_pentagrama=0):
    divisiones = 1
    # pentagrama -> octavas que hay que restar para obtener lo ESCRITO
    octava_activa = {}
    compases = []
    izq_pendiente = set()
    for m in parte.findall("measure"):
        izq, der = _marcas(m)
        if not m.findall("note"):
            # Compas artificial (solo una barra): sus marcas van a los vecinos
            if compases:
                compases[-1].marcas |= der
            izq_pendiente |= izq
            continue
        c = Compas(numero=m.get("number", "?"), marcas=izq | der | izq_pendiente)
        izq_pendiente = set()
        cursor = Fraction(0)
        anterior = Fraction(0)
        for e in m:
            if e.tag == "attributes":
                d = e.findtext("divisions")
                if d:
                    divisiones = int(d)
            elif e.tag == "backup":
                cursor -= Fraction(int(e.findtext("duration", "0")), divisiones)
            elif e.tag == "forward":
                cursor += Fraction(int(e.findtext("duration", "0")), divisiones)
            elif e.tag == "direction":
                _leer_8va(e, octava_activa, base_pentagrama)
            elif e.tag == "note":
                pentagrama = base_pentagrama + int(e.findtext("staff", "1"))
                es_acorde = e.find("chord") is not None
                es_adorno = e.find("grace") is not None
                dur = Fraction(int(e.findtext("duration") or 0), divisiones)
                inicio = anterior if es_acorde else cursor
                if not es_acorde and not es_adorno:
                    anterior = cursor
                    cursor += dur
                pitch = e.find("pitch")
                if pitch is None:
                    continue  # silencio: cuenta para el cursor, no como nota
                midi = _midi(pitch)
                corr = octava_activa.get(pentagrama, 0)
                if es_adorno:
                    c.adornos[(pentagrama, midi)] += 1
                    continue
                c.alturas[(pentagrama, midi)] += 1
                c.escritas[(pentagrama, midi - 12 * corr)] += 1
                if corr:
                    c.con_8va = True
                c.ataques.setdefault(pentagrama, set()).add(inicio)
        compases.append(c)
    return compases


def _marcas(measure):
    """(marcas de la barra izquierda, marcas de la derecha) de un compas."""
    izq, der = set(), set()
    for b in measure.findall("barline"):
        lado = der if b.get("location", "right") == "right" else izq
        r = b.find("repeat")
        if r is not None:
            if r.get("direction") == "forward":
                izq.add("|:")
            else:
                der.add(":|")
        e = b.find("ending")
        if e is not None:
            if e.get("type") == "start":
                lado.add(e.get("number", "1").split(",")[0].strip() + ".")
            else:
                lado.add("]")
    return izq, der


def _leer_8va(direction, octava_activa, base_pentagrama):
    pentagrama = base_pentagrama + int(direction.findtext("staff", "1"))
    for os_ in direction.iter("octave-shift"):
        tipo = os_.get("type")
        octavas = {"8": 1, "15": 2, "22": 3}.get(os_.get("size", "8"), 1)
        # En MusicXML, type="down" = 8va: las notas se DIBUJAN una octava abajo
        # de la altura guardada (que es la que suena).
        if tipo == "down":
            octava_activa[pentagrama] = octavas
        elif tipo == "up":
            octava_activa[pentagrama] = -octavas
        elif tipo == "stop":
            octava_activa.pop(pentagrama, None)


# ----------------------------------------------------------------------
# Comparacion
# ----------------------------------------------------------------------

def _clases(c):
    """Clases de altura sin octava: para emparejar compases aunque haya
    errores de octava (8va)."""
    return Counter((p, m % 12) for (p, m), n in (c.alturas + c.adornos).items()
                   for _ in range(n))


def _parecido(a, b):
    ca, cb = _clases(a), _clases(b)
    union = sum((ca | cb).values())
    if union == 0:
        return 1.0
    return sum((ca & cb).values()) / union


def _f1(ref, hyp):
    total_ref, total_hyp = sum(ref.values()), sum(hyp.values())
    if total_ref == 0 and total_hyp == 0:
        return 1.0
    comunes = sum((ref & hyp).values())
    if comunes == 0:
        return 0.0
    precision, recall = comunes / total_hyp, comunes / total_ref
    return 2 * precision * recall / (precision + recall)


def alinear(ref, hyp, costo_hueco=0.6):
    """Needleman-Wunsch sobre compases. Devuelve pares (i_ref|None, j_hyp|None)."""
    n, m = len(ref), len(hyp)
    puntaje = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        puntaje[i][0] = -costo_hueco * i
    for j in range(1, m + 1):
        puntaje[0][j] = -costo_hueco * j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            puntaje[i][j] = max(
                puntaje[i - 1][j - 1] + 2 * _parecido(ref[i - 1], hyp[j - 1]) - 1,
                puntaje[i - 1][j] - costo_hueco,
                puntaje[i][j - 1] - costo_hueco,
            )
    pares = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and abs(
            puntaje[i][j]
            - (puntaje[i - 1][j - 1] + 2 * _parecido(ref[i - 1], hyp[j - 1]) - 1)
        ) < 1e-9:
            pares.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif i > 0 and abs(puntaje[i][j] - (puntaje[i - 1][j] - costo_hueco)) < 1e-9:
            pares.append((i - 1, None))
            i -= 1
        else:
            pares.append((None, j - 1))
            j -= 1
    pares.reverse()
    return pares


def _ritmo_igual(a, b):
    """Mismos instantes de ataque en cada pentagrama (tolerancia: 1/48 de negra)."""
    def norm(c):
        return {p: {round(float(t) * 48) for t in s} for p, s in c.ataques.items()}
    return norm(a) == norm(b)


def comparar(ruta_ref, ruta_homr):
    ref, hyp = leer_compases(ruta_ref), leer_compases(ruta_homr)
    pares = alinear(ref, hyp)
    r = {
        "referencia": os.path.basename(ruta_ref),
        "homr": os.path.basename(ruta_homr),
        "compases_ref": len(ref),
        "compases_homr": len(hyp),
        "emparejados": 0,
        "barras_faltantes": 0,   # compases de la referencia sin par: homr los fusiono
        "barras_de_mas": 0,      # compases de homr sin par: partidos o inventados
        "alturas_f1_suma": 0.0,
        "ritmo_ok": 0,
        "adornos_ref": 0,
        "adornos_detectados": 0,
        "adornos_inventados": 0,
        "compases_8va": 0,
        "compases_8va_no_detectada": 0,
        "repeticiones_ref": 0,
        "repeticiones_ok": 0,
        "repeticiones_inventadas": 0,
        "compases_perfectos": 0,
        "detalle": [],
    }
    for i, j in pares:
        if j is None:
            r["barras_faltantes"] += 1
            r["detalle"].append({"ref": ref[i].numero, "homr": None,
                                 "problemas": ["falta barra (compas fusionado)"]})
            continue
        if i is None:
            r["barras_de_mas"] += 1
            r["detalle"].append({"ref": None, "homr": hyp[j].numero,
                                 "problemas": ["barra de mas (compas partido o inventado)"]})
            continue
        a, b = ref[i], hyp[j]
        r["emparejados"] += 1
        problemas = []

        f1 = _f1(a.alturas, b.alturas)
        if a.con_8va:
            r["compases_8va"] += 1
            f1_escrita = _f1(a.escritas, b.alturas)
            if f1_escrita > f1:
                r["compases_8va_no_detectada"] += 1
                problemas.append("8va no detectada")
                f1 = f1_escrita   # el resto de las alturas se evalua sin el 8va
        r["alturas_f1_suma"] += f1
        if f1 < 0.999:
            faltan = a.alturas - b.alturas
            sobran = b.alturas - a.alturas
            problemas.append(
                f"alturas {100 * f1:.0f}% (faltan {_fmt(faltan)}, sobran {_fmt(sobran)})"
            )

        if _ritmo_igual(a, b):
            r["ritmo_ok"] += 1
        else:
            problemas.append("ritmo")

        r["adornos_ref"] += sum(a.adornos.values())
        detect = sum((a.adornos & b.adornos).values())
        invent = sum((b.adornos - a.adornos).values())
        r["adornos_detectados"] += detect
        r["adornos_inventados"] += invent
        if detect < sum(a.adornos.values()):
            problemas.append("adornos no detectados: " + _fmt(a.adornos - b.adornos))
        if invent:
            problemas.append("adornos inventados: " + _fmt(b.adornos - a.adornos))

        r["repeticiones_ref"] += len(a.marcas)
        r["repeticiones_ok"] += len(a.marcas & b.marcas)
        r["repeticiones_inventadas"] += len(b.marcas - a.marcas)
        if a.marcas != b.marcas:
            problemas.append("repeticiones: esperaba {} y hay {}".format(
                " ".join(sorted(a.marcas)) or "-", " ".join(sorted(b.marcas)) or "-"))

        if problemas:
            r["detalle"].append({"ref": a.numero, "homr": b.numero, "problemas": problemas})
        else:
            r["compases_perfectos"] += 1
    return r


def _fmt(cnt):
    if not cnt:
        return "-"
    # "(MI)" = pentagrama de abajo (mano izquierda en piano); sin marca = arriba.
    return " ".join(
        f"{_NOMBRES[m % 12]}{m // 12 - 1}"
        + ("" if p == 1 else "(MI)")
        + ("" if n == 1 else f"x{n}")
        for (p, m), n in sorted(cnt.items(), key=lambda kv: (kv[0][0], kv[0][1]))
    )


# ----------------------------------------------------------------------
# Informe
# ----------------------------------------------------------------------

def _pct(a, b):
    return f"{100 * a / b:5.1f}%" if b else "   - "


def informe(r, max_detalle=40):
    e = r["emparejados"]
    lineas = [
        "== {}  vs  {}".format(r["homr"], r["referencia"]),
        "Compases: referencia {}, homr {}, emparejados {}".format(
            r["compases_ref"], r["compases_homr"], e),
        "  Barras faltantes (compases fusionados) : {}".format(r["barras_faltantes"]),
        "  Barras de mas (partidos o inventados)  : {}".format(r["barras_de_mas"]),
        "  Alturas (F1 promedio)                  : {}".format(
            _pct(r["alturas_f1_suma"], e)),
        "  Ritmo correcto                         : {}  ({}/{})".format(
            _pct(r["ritmo_ok"], e), r["ritmo_ok"], e),
        "  Adornos detectados                     : {}  ({}/{}, inventados {})".format(
            _pct(r["adornos_detectados"], r["adornos_ref"]), r["adornos_detectados"],
            r["adornos_ref"], r["adornos_inventados"]),
        "  8va no detectada                       : {}/{} compases".format(
            r["compases_8va_no_detectada"], r["compases_8va"]),
        "  Repeticiones/casillas detectadas       : {}  ({}/{}, inventadas {})".format(
            _pct(r["repeticiones_ok"], r["repeticiones_ref"]), r["repeticiones_ok"],
            r["repeticiones_ref"], r["repeticiones_inventadas"]),
        "  Compases perfectos                     : {}  ({}/{})".format(
            _pct(r["compases_perfectos"], r["compases_ref"]), r["compases_perfectos"],
            r["compases_ref"]),
    ]
    if r["detalle"]:
        lineas.append("  Compases con problemas (ref -> homr):")
        for d in r["detalle"][:max_detalle]:
            lineas.append("    M{} -> M{}: {}".format(
                d["ref"] or "-", d["homr"] or "-", "; ".join(d["problemas"])))
        if len(r["detalle"]) > max_detalle:
            lineas.append("    ... y {} mas".format(len(r["detalle"]) - max_detalle))
    return "\n".join(lineas)


def _sumar(resultados):
    claves = ["compases_ref", "compases_homr", "emparejados", "barras_faltantes",
              "barras_de_mas", "alturas_f1_suma", "ritmo_ok", "adornos_ref",
              "adornos_detectados", "adornos_inventados", "compases_8va",
              "compases_8va_no_detectada", "repeticiones_ref", "repeticiones_ok",
              "repeticiones_inventadas", "compases_perfectos"]
    total = {k: sum(r[k] for r in resultados) for k in claves}
    total.update({"referencia": "TODAS", "homr": "TOTAL", "detalle": []})
    return total


def _es_xml(nombre):
    return nombre.lower().endswith((".musicxml", ".xml", ".mxl"))


def _casos_de_carpeta(carpeta):
    for sub in sorted(os.listdir(carpeta)):
        ruta = os.path.join(carpeta, sub)
        if not os.path.isdir(ruta):
            continue
        archivos = [f for f in sorted(os.listdir(ruta)) if _es_xml(f)]
        refs = [f for f in archivos if "reference" in f.lower()]
        otros = [f for f in archivos if "reference" not in f.lower()]
        if refs and otros:
            for o in otros:
                yield os.path.join(ruta, refs[0]), os.path.join(ruta, o)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--ref", help="MusicXML correcto")
    p.add_argument("--homr", help="MusicXML generado por homr")
    p.add_argument("--carpeta", help="carpeta con un caso por subcarpeta")
    p.add_argument("--json", help="guardar los resultados completos en este archivo")
    args = p.parse_args(argv)

    if args.carpeta:
        resultados = [comparar(r, h) for r, h in _casos_de_carpeta(args.carpeta)]
        if not resultados:
            sys.stderr.write(f"No se encontraron casos en {args.carpeta}\n")
            return 1
    elif args.ref and args.homr:
        resultados = [comparar(args.ref, args.homr)]
    else:
        p.error("usar --ref y --homr, o --carpeta")

    for r in resultados:
        sys.stdout.write(informe(r) + "\n\n")
    if len(resultados) > 1:
        sys.stdout.write(informe(_sumar(resultados)) + "\n")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(resultados, f, indent=2, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
