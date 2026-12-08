"""
evaluar_referencias.py
----------------------
Corre la app (el pipeline de homr de este repo, igual que en escritorio) sobre
las partituras de `referencias/` y compara el resultado con la version correcta,
separando los errores por categoria (ver comparar_por_categoria.py).

Por cada pieza:
  1. reconoce cada pagina_N.png por separado, como la app;
  2. une las paginas con merge_xmls (homr/relieur.py), igual que la app con un
     documento de varias paginas;
  3. guarda el resultado como referencias/<pieza>/homr_<etiqueta>.musicxml;
  4. lo compara contra reference.musicxml.

La etiqueta por defecto es el modelo configurado (p. ej. "617"), asi los
resultados de modelos distintos quedan uno al lado del otro y se pueden
comparar despues con --solo-comparar.

Hay que correrlo con el entorno de la app (kivy, onnxruntime, tensorflow para
la segmentacion) y con los modelos en data/models.

Uso:
    python -m validation.evaluar_referencias                 # todas las piezas
    python -m validation.evaluar_referencias maple_leaf_rag
    python -m validation.evaluar_referencias --solo-comparar # no reconoce, solo compara
"""

import argparse
import glob
import os
import shutil
import sys
import tempfile
import time

# Kivy (que importa homr) se adueña de los argumentos de la linea de comandos
# al importarse, salvo que se le diga lo contrario.
os.environ.setdefault("KIVY_NO_ARGS", "1")

from validation.comparar_por_categoria import _sumar, comparar, informe

CARPETA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "referencias")


def _piezas(ids):
    todas = sorted(
        d for d in os.listdir(CARPETA)
        if os.path.exists(os.path.join(CARPETA, d, "reference.musicxml"))
    ) if os.path.isdir(CARPETA) else []
    return [p for p in todas if not ids or p in ids]


def _paginas(carpeta):
    return sorted(glob.glob(os.path.join(carpeta, "pagina_*.png")),
                  key=lambda p: int(p.rsplit("_", 1)[1].split(".")[0]))


def reconocer(pieza, etiqueta):
    """Reconoce las paginas de una pieza y devuelve la ruta del MusicXML unido."""
    from homr.main import homr  # noqa: PLC0415 - carga modelos: solo si hace falta
    from homr.relieur import merge_xmls  # noqa: PLC0415

    carpeta = os.path.join(CARPETA, pieza)
    salida = os.path.join(carpeta, f"homr_{etiqueta}.musicxml")
    with tempfile.TemporaryDirectory() as tmp:
        partes = []
        for i, pagina in enumerate(_paginas(carpeta), start=1):
            destino = os.path.join(tmp, f"p{i}.musicxml")
            homr(pagina, destino)
            partes.append(destino)
        if len(partes) == 1:
            # move y no replace: la carpeta temporal puede estar en otro disco
            shutil.move(partes[0], salida)
        else:
            merge_xmls(partes, salida)
    return salida


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("piezas", nargs="*", help="ids de referencias/ (por defecto, todas)")
    p.add_argument("--etiqueta", help="nombre del resultado (por defecto, el modelo)")
    p.add_argument("--solo-comparar", action="store_true",
                   help="no reconocer: comparar los homr_*.musicxml que ya existen")
    args = p.parse_args(argv)

    piezas = _piezas(args.piezas)
    if not piezas:
        sys.stderr.write("No hay piezas: correr antes validation.preparar_referencias\n")
        return 1

    if not args.solo_comparar:
        etiqueta = args.etiqueta
        if not etiqueta:
            from homr.transformer.configs import default_config  # noqa: PLC0415
            etiqueta = default_config.filepaths.model_name
        for pieza in piezas:
            t0 = time.time()
            reconocer(pieza, etiqueta)
            sys.stdout.write(f"reconocida {pieza} ({time.time() - t0:.0f} s)\n")

    # Comparar todo lo que haya (un resultado por modelo/etiqueta)
    por_etiqueta = {}
    for pieza in piezas:
        carpeta = os.path.join(CARPETA, pieza)
        ref = os.path.join(carpeta, "reference.musicxml")
        for hyp in sorted(glob.glob(os.path.join(carpeta, "homr_*.musicxml"))):
            etiqueta = os.path.basename(hyp)[len("homr_"):-len(".musicxml")]
            r = comparar(ref, hyp)
            r["homr"] = f"{pieza} [{etiqueta}]"
            por_etiqueta.setdefault(etiqueta, []).append(r)
            sys.stdout.write(informe(r, max_detalle=0) + "\n\n")

    for etiqueta, resultados in sorted(por_etiqueta.items()):
        total = _sumar(resultados)
        total["homr"] = f"TOTAL modelo {etiqueta} ({len(resultados)} piezas)"
        sys.stdout.write(informe(total) + "\n\n")
    sys.stdout.write(tabla_comparativa(por_etiqueta) + "\n")
    return 0


def _pct(a, b):
    return f"{100 * a / b:4.0f}%" if b else "    -"


def tabla_comparativa(por_etiqueta):
    """
    Una fila por pieza y una columna por modelo (etiqueta), para ver de un
    vistazo donde mejora o empeora cada uno. Se arma por NOMBRE de pieza: si un
    modelo no tiene resultado para una pieza, queda el hueco.
    """
    etiquetas = sorted(por_etiqueta)
    por_pieza = {}
    for et, resultados in por_etiqueta.items():
        for r in resultados:
            por_pieza.setdefault(r["homr"].split(" [")[0], {})[et] = r
    metricas = [
        ("perfectos", lambda r: _pct(r["compases_perfectos"], r["compases_ref"])),
        ("ritmo", lambda r: _pct(r["ritmo_ok"], r["emparejados"])),
        ("alturas", lambda r: _pct(r["alturas_f1_suma"], r["emparejados"])),
        ("barras", lambda r: f"{r['barras_faltantes'] + r['barras_de_mas']:5d}"),
        ("adornos", lambda r: f"{r['adornos_detectados']}/{r['adornos_ref']}"),
        ("8va mal", lambda r: f"{r['compases_8va_no_detectada']}/{r['compases_8va']}"),
        ("repeticiones", lambda r: f"{r['repeticiones_ok']}/{r['repeticiones_ref']}"),
    ]
    ancho = 6 * len(etiquetas) + 1
    cab = f"{'pieza':24s}" + "".join(
        f"|{m + ' ' + '/'.join(etiquetas):^{ancho}s}" for m, _ in metricas
    )
    lineas = ["Comparacion por pieza (" + " / ".join(etiquetas) + ")", cab, "-" * len(cab)]
    filas = sorted(por_pieza.items()) + [
        ("TOTAL", {et: _sumar(res) for et, res in por_etiqueta.items()})
    ]
    for pieza, res in filas:
        celdas = ""
        for _, f in metricas:
            vals = [f(res[et]) if et in res else "-" for et in etiquetas]
            celdas += "|" + " ".join(f"{v:>5s}" for v in vals) + " "
        lineas.append(f"{pieza:24s}{celdas}")
    return "\n".join(lineas)


if __name__ == "__main__":
    sys.exit(main())
