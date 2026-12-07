from validation.comparar_por_categoria import comparar


def _nota(paso, octava, dur=1, grace=False, staff=1):
    g = "<grace/>" if grace else ""
    d = "" if grace else f"<duration>{dur}</duration>"
    return (f"<note>{g}<pitch><step>{paso}</step><octave>{octava}</octave></pitch>"
            f"{d}<staff>{staff}</staff></note>")


def _ocho(tipo):
    return (f'<direction><direction-type><octave-shift type="{tipo}" size="8"/>'
            "</direction-type><staff>1</staff></direction>")


def _xml(compases):
    cuerpo = "".join(
        f'<measure number="{i + 1}">'
        + ("<attributes><divisions>1</divisions></attributes>" if i == 0 else "")
        + c + "</measure>"
        for i, c in enumerate(compases)
    )
    return f'<score-partwise><part id="P1">{cuerpo}</part></score-partwise>'


def _escribir(tmp_path, nombre, compases):
    ruta = tmp_path / nombre
    ruta.write_text(_xml(compases), encoding="utf-8")
    return str(ruta)


BASE = [
    _nota("C", 4) + _nota("E", 4),
    _nota("G", 4) + _nota("A", 4),
    _nota("F", 4) + _nota("D", 4),
    _nota("B", 3) + _nota("C", 4),
]


def test_identicos_son_perfectos(tmp_path):
    r = comparar(_escribir(tmp_path, "ref.xml", BASE), _escribir(tmp_path, "h.xml", BASE))
    assert r["compases_perfectos"] == 4
    assert r["barras_faltantes"] == r["barras_de_mas"] == 0


def test_compas_fusionado_cuenta_barra_faltante(tmp_path):
    fusionado = [BASE[0], BASE[1] + BASE[2], BASE[3]]
    r = comparar(_escribir(tmp_path, "ref.xml", BASE), _escribir(tmp_path, "h.xml", fusionado))
    assert r["barras_faltantes"] == 1
    assert r["barras_de_mas"] == 0
    # el ultimo compas sigue emparejado bien pese al corrimiento
    assert any(d["ref"] == "4" and d["homr"] is None for d in r["detalle"]) is False


def test_compas_partido_cuenta_barra_de_mas(tmp_path):
    partido = [BASE[0], _nota("G", 4), _nota("A", 4), BASE[2], BASE[3]]
    r = comparar(_escribir(tmp_path, "ref.xml", BASE), _escribir(tmp_path, "h.xml", partido))
    assert r["barras_de_mas"] == 1
    assert r["barras_faltantes"] == 0


def test_8va_no_detectada(tmp_path):
    # Referencia: 8va sobre el compas 2 (la altura guardada es la que SUENA)
    ref = list(BASE)
    ref[1] = _ocho("down") + _nota("G", 5) + _nota("A", 5) + _ocho("stop")
    # homr lee lo escrito: una octava abajo
    r = comparar(_escribir(tmp_path, "ref.xml", ref), _escribir(tmp_path, "h.xml", BASE))
    assert r["compases_8va"] == 1
    assert r["compases_8va_no_detectada"] == 1
    assert r["alturas_f1_suma"] == 4.0   # fuera del 8va, las alturas estan bien


def test_adorno_no_detectado(tmp_path):
    ref = list(BASE)
    ref[0] = _nota("D", 4, grace=True) + BASE[0]
    r = comparar(_escribir(tmp_path, "ref.xml", ref), _escribir(tmp_path, "h.xml", BASE))
    assert r["adornos_ref"] == 1
    assert r["adornos_detectados"] == 0


def test_ritmo_distinto(tmp_path):
    hyp = list(BASE)
    hyp[0] = _nota("C", 4, dur=2) + _nota("E", 4, dur=1)  # la 2da nota arranca tarde
    r = comparar(_escribir(tmp_path, "ref.xml", BASE), _escribir(tmp_path, "h.xml", hyp))
    assert r["ritmo_ok"] == 3


def test_manos_en_partes_separadas(tmp_path):
    # Referencia con cada mano en su propia parte (como exporta el DCML)
    der = "".join(f'<measure number="{i + 1}">'
                  + ("<attributes><divisions>1</divisions></attributes>" if i == 0 else "")
                  + _nota("C", 5) + "</measure>" for i in range(3))
    izq = "".join(f'<measure number="{i + 1}">'
                  + ("<attributes><divisions>1</divisions></attributes>" if i == 0 else "")
                  + _nota("C", 3) + "</measure>" for i in range(3))
    ref = tmp_path / "ref.xml"
    ref.write_text(f'<score-partwise><part id="P1">{der}</part><part id="P2">{izq}</part>'
                   "</score-partwise>", encoding="utf-8")
    # homr: una sola parte, mano izquierda en el pentagrama 2
    una = [_nota("C", 5) + "<backup><duration>1</duration></backup>" + _nota("C", 3, staff=2)] * 3
    r = comparar(str(ref), _escribir(tmp_path, "h.xml", una))
    assert r["compases_perfectos"] == 3
