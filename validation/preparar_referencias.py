"""
preparar_referencias.py
-----------------------
Arma la carpeta `referencias/` (ignorada por git) con partituras de las que se
conoce la version CORRECTA, para medir que tan bien reconoce la app.

Por cada pieza queda:

    referencias/<pieza>/
        reference.musicxml   la partitura correcta (la que dice que hay que leer)
        pagina_1.png ...     las paginas dibujadas DESDE ese mismo archivo
        fuente.txt           de donde salio, licencia y que pone a prueba

Las paginas se dibujan a partir de la misma partitura que se usa como
referencia, asi la imagen y la respuesta correcta coinciden exactamente (si se
bajaran por separado un PDF y un MusicXML podrian ser ediciones distintas).

Fuentes:
  - music21: partituras en MusicXML del corpus de music21 (dominio publico).
    Se dibujan con Verovio.
  - dcml: partituras de piano del DCML (ETH/EPFL) en formato MuseScore (.mscx),
    licencia CC BY-NC-SA 4.0 (sirven para evaluar; ojo si se usaran para
    entrenar). Se convierten y dibujan con MuseScore, que hay que tener
    instalado; si no esta, esas piezas se saltean con un aviso.

Dependencias (solo para este script, no para la app):
    pip install verovio resvg-py requests pillow

Uso:
    python -m validation.preparar_referencias            # todas
    python -m validation.preparar_referencias maple_leaf_rag grieg_halling
    python -m validation.preparar_referencias --forzar   # rehacer aunque existan
"""

import argparse
import glob
import io
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

import requests

CARPETA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "referencias")

# Ancho de pagina en pixeles: parecido al de las fotos/PDF que guarda la app.
ANCHO_PX = 1920

_M21 = "https://raw.githubusercontent.com/cuthbertLab/music21/master/music21/corpus/"
_DCML = "https://raw.githubusercontent.com/DCMLab/{repo}/main/MS3/{archivo}"
_LIC_M21 = "Dominio publico (corpus de music21, github.com/cuthbertLab/music21)"
_LIC_DCML = "CC BY-NC-SA 4.0 (DCML, github.com/DCMLab) - no comercial"

CATALOGO = [
    # --- music21: MusicXML directo ---
    {"id": "maple_leaf_rag", "titulo": "Joplin - Maple Leaf Rag", "fuente": "music21",
     "url": _M21 + "joplin/maple_leaf_rag.mxl", "licencia": _LIC_M21,
     "prueba": "ritmo sincopado, barras, acordes (mismo estilo que el Entertainer)"},
    {"id": "cpe_bach_h186", "titulo": "C. P. E. Bach - H. 186", "fuente": "music21",
     "url": _M21 + "cpebach/h186.mxl", "licencia": _LIC_M21,
     "prueba": "adornos y tresillos"},
    {"id": "mozart_k545_expo", "titulo": "Mozart - Sonata K. 545, I (exposicion)",
     "fuente": "music21", "url": _M21 + "mozart/k545/movement1_exposition.mxl",
     "licencia": _LIC_M21, "prueba": "escalas rapidas, bajo Alberti"},
    {"id": "clara_polonesa_1", "titulo": "Clara Schumann - Polonesa Op. 1 n.1",
     "fuente": "music21", "url": _M21 + "schumann_clara/polonaise_op1n1.mxl",
     "licencia": _LIC_M21, "prueba": "tresillos"},
    {"id": "clara_polonesa_2", "titulo": "Clara Schumann - Polonesa Op. 1 n.2",
     "fuente": "music21", "url": _M21 + "schumann_clara/polonaise_op1n2.mxl",
     "licencia": _LIC_M21, "prueba": "adornos y tresillos"},
    {"id": "clara_polonesa_3", "titulo": "Clara Schumann - Polonesa Op. 1 n.3",
     "fuente": "music21", "url": _M21 + "schumann_clara/polonaise_op1n3.mxl",
     "licencia": _LIC_M21, "prueba": "muchos adornos"},
    {"id": "clara_polonesa_4", "titulo": "Clara Schumann - Polonesa Op. 1 n.4",
     "fuente": "music21", "url": _M21 + "schumann_clara/polonaise_op1n4.mxl",
     "licencia": _LIC_M21, "prueba": "adornos"},
    # --- DCML: .mscx, necesita MuseScore ---
    {"id": "schumann_paises_lejanos", "titulo": "Schumann - Kinderszenen 1",
     "fuente": "dcml", "repo": "schumann_kinderszenen", "archivo": "n01.mscx",
     "licencia": _LIC_DCML, "prueba": "tresillos, pieza facil (linea base)"},
    {"id": "schumann_traumerei", "titulo": "Schumann - Traumerei (Kinderszenen 7)",
     "fuente": "dcml", "repo": "schumann_kinderszenen", "archivo": "n07.mscx",
     "licencia": _LIC_DCML, "prueba": "adornos, varias voces"},
    {"id": "grieg_halling", "titulo": "Grieg - Piezas liricas Op. 38 n.4 Halling",
     "fuente": "dcml", "repo": "grieg_lyric_pieces", "archivo": "op38n04.mscx",
     "licencia": _LIC_DCML, "prueba": "8va y adornos"},
    {"id": "grieg_cuna", "titulo": "Grieg - Piezas liricas Op. 68 n.5",
     "fuente": "dcml", "repo": "grieg_lyric_pieces", "archivo": "op68n05.mscx",
     "licencia": _LIC_DCML, "prueba": "8va"},
    {"id": "chopin_mazurka_17_1", "titulo": "Chopin - Mazurka Op. 17 n.1",
     "fuente": "dcml", "repo": "chopin_mazurkas", "archivo": "BI77-1op17-1.mscx",
     "licencia": _LIC_DCML, "prueba": "8va y muchos adornos"},
    {"id": "tchaikovsky_junio", "titulo": "Tchaikovsky - Las estaciones, Junio",
     "fuente": "dcml", "repo": "tchaikovsky_seasons", "archivo": "op37a06.mscx",
     "licencia": _LIC_DCML, "prueba": "8va, adornos, pieza larga"},
    {"id": "tchaikovsky_octubre", "titulo": "Tchaikovsky - Las estaciones, Octubre",
     "fuente": "dcml", "repo": "tchaikovsky_seasons", "archivo": "op37a10.mscx",
     "licencia": _LIC_DCML, "prueba": "muchos tresillos y adornos"},
]


def _bajar(url):
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    return r.content


def _musicxml_de_mxl(datos):
    """Un .mxl es un zip: devuelve el MusicXML principal."""
    z = zipfile.ZipFile(io.BytesIO(datos))
    nombres = [n for n in z.namelist() if n.endswith((".xml", ".musicxml"))
               and not n.startswith("META-INF")]
    return z.read(nombres[0])


def _dibujar_con_verovio(ruta_xml, carpeta):
    import resvg_py  # noqa: PLC0415
    import verovio  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415

    tk = verovio.toolkit()
    # A4 (2100 x 2970 en decimas de mm) con un tamanio de pentagrama tipico
    tk.setOptions({"pageWidth": 2100, "pageHeight": 2970, "scale": 40,
                   "adjustPageHeight": False, "footer": "none", "breaks": "auto"})
    if not tk.loadFile(ruta_xml):
        raise RuntimeError("Verovio no pudo leer " + ruta_xml)
    for pagina in range(1, tk.getPageCount() + 1):
        svg = tk.renderToSVG(pagina)
        png = bytes(resvg_py.svg_to_bytes(svg_string=svg, width=ANCHO_PX, background="white"))
        Image.open(io.BytesIO(png)).convert("L").save(
            os.path.join(carpeta, f"pagina_{pagina}.png"))
    return tk.getPageCount()


def _buscar_musescore():
    for nombre in ("MuseScoreStudio", "MuseScore4", "mscore4portable", "MuseScore3", "mscore"):
        ruta = shutil.which(nombre)
        if ruta:
            return ruta
    # Desde la 4.4 se llama "MuseScore Studio"; MuseHub lo instala en Program Files
    candidatos = [r"C:\Program Files\MuseScore 4\bin\MuseScore4.exe",
                  r"C:\Program Files\MuseScore Studio 4\bin\MuseScoreStudio.exe",
                  r"C:\Program Files\MuseScore 3\bin\MuseScore3.exe"]
    candidatos += glob.glob(r"C:\Program Files\MuseScore*\bin\MuseScore*.exe")
    for ruta in candidatos:
        if os.path.exists(ruta):
            return ruta
    return None


def _desde_musescore(mscore, ruta_mscx, carpeta):
    """Convierte con MuseScore: MusicXML de referencia + paginas en PNG."""
    ref = os.path.join(carpeta, "reference.musicxml")
    # MuseScore local con rutas propias: no hay entrada de terceros en el comando
    subprocess.run([mscore, "-o", ref, ruta_mscx], check=True, capture_output=True)  # noqa: S603
    # PNG por pagina; el DPI da ~ANCHO_PX de ancho en A4 (8.27 pulgadas)
    base = os.path.join(carpeta, "pagina.png")
    subprocess.run(  # noqa: S603
        [mscore, "-r", str(round(ANCHO_PX / 8.27)), "-o", base, ruta_mscx],
        check=True, capture_output=True,
    )
    paginas = sorted(glob.glob(os.path.join(carpeta, "pagina-*.png")),
                     key=lambda p: int(p.rsplit("-", 1)[1].split(".")[0]))
    for i, p in enumerate(paginas, start=1):
        _a_fondo_blanco(p, os.path.join(carpeta, f"pagina_{i}.png"))
        os.remove(p)
    return len(paginas)


def _a_fondo_blanco(origen, destino):
    """MuseScore exporta PNG con fondo TRANSPARENTE: se aplana sobre blanco y
    se pasa a escala de grises, igual que las paginas de Verovio."""
    from PIL import Image  # noqa: PLC0415

    im = Image.open(origen).convert("RGBA")
    fondo = Image.new("RGBA", im.size, (255, 255, 255, 255))
    Image.alpha_composite(fondo, im).convert("L").save(destino)


def preparar(pieza, forzar=False, mscore=None):
    carpeta = os.path.join(CARPETA, pieza["id"])
    if not forzar and os.path.exists(os.path.join(carpeta, "reference.musicxml")) \
            and glob.glob(os.path.join(carpeta, "pagina_*.png")):
        return "ya estaba"
    if pieza["fuente"] == "dcml" and not mscore:
        return "SALTEADA: hace falta MuseScore para convertir el .mscx"

    os.makedirs(carpeta, exist_ok=True)
    for viejo in glob.glob(os.path.join(carpeta, "pagina_*.png")):
        os.remove(viejo)

    if pieza["fuente"] == "music21":
        datos = _bajar(pieza["url"])
        xml = _musicxml_de_mxl(datos) if pieza["url"].endswith(".mxl") else datos
        ref = os.path.join(carpeta, "reference.musicxml")
        with open(ref, "wb") as f:
            f.write(xml)
        paginas = _dibujar_con_verovio(ref, carpeta)
        url = pieza["url"]
    else:
        url = _DCML.format(repo=pieza["repo"], archivo=pieza["archivo"])
        with tempfile.TemporaryDirectory() as tmp:
            mscx = os.path.join(tmp, pieza["archivo"])
            with open(mscx, "wb") as f:
                f.write(_bajar(url))
            paginas = _desde_musescore(mscore, mscx, carpeta)

    with open(os.path.join(carpeta, "fuente.txt"), "w", encoding="utf-8") as f:
        f.write(f"{pieza['titulo']}\nFuente: {url}\nLicencia: {pieza['licencia']}\n"
                f"Pone a prueba: {pieza['prueba']}\n")
    return f"ok ({paginas} paginas)"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("piezas", nargs="*", help="ids a preparar (por defecto, todas)")
    p.add_argument("--forzar", action="store_true", help="rehacer aunque ya existan")
    args = p.parse_args(argv)

    elegidas = [x for x in CATALOGO if not args.piezas or x["id"] in args.piezas]
    mscore = _buscar_musescore()
    if not mscore and any(x["fuente"] == "dcml" for x in elegidas):
        sys.stdout.write("Aviso: no se encontro MuseScore; las piezas del DCML se saltean.\n")
    for pieza in elegidas:
        try:
            estado = preparar(pieza, args.forzar, mscore)
        except Exception as e:  # una pieza que falla no frena a las demas
            estado = f"ERROR: {e}"
        sys.stdout.write(f"{pieza['id']:26s} {estado}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
