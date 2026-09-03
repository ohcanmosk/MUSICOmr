# Integración del reproductor en Andromr (ahora MUSICOmr)

> Nota histórica: este documento describe el plan original de integración del
> reproductor sobre el Andromr vanilla. El proyecto ya se rebrandeó a MUSICOmr
> (ver README.md), pero el contenido de abajo sigue siendo válido como
> referencia de cómo quedó armada la integración.

## Qué hacer (resumen)

1. Copiá a la **raíz** del proyecto (junto a `main.py`) estos archivos nuevos:
   - `player_data_builder.py`
   - `player.html`
   - `webview_player.py`
   - `play_score.py`

2. Reemplazá tu `main.py` por el **`main.py` ya editado** que te dejo en esta entrega
   (tiene los 5 cambios integrados; ver detalle abajo).

3. Corregí `export_measure_coordinates` en `music_xml_generator.py` con
   `export_measure_coordinates_FIX.py` (importante: el actual está roto).

4. Agregá `html` (y opcionalmente `json`) a `source.include_exts` en `buildozer.spec`.

Nada más. El resto ya está resuelto.

---

## main.py — ya viene editado (5 cambios)

Ya están aplicados en el `main.py` entregado:

1. **Import + ruta de trabajo** (junto a los "Own imports"):
   `from play_score import prepare_and_play` y
   `PLAYER_WORK = os.path.join(APP_STORAGE, "player")`.

2. **Guardar imagen + coordenadas junto al XML** (dentro de `run_homr`, después de
   `homr(...)` y antes de `os.remove(path)`): copia `<base>.png` y mueve
   `output_coordinates.json` a `<base>.coords.json`.

3. **Renombrado**: cuando el XML se renombra al título del usuario, también se
   renombran `.png` y `.coords.json`; al mergear varias páginas se limpian huérfanos.

4. **Botón "Reproducir"** con ícono de nota musical (`icon="music-note"`) en cada
   fila de la lista (`LandingPage.update_scrollview`), entre el nombre y exportar.
   Llama a `self.app.play_file(path)`.

5. **Método `Andromr.play_file(musicxml_path)`**: busca `<base>.png` y
   `<base>.coords.json` y llama a `prepare_and_play(...)`.

---

## music_xml_generator.py — CORREGIR el exportador (IMPORTANTE)

Tu `export_measure_coordinates` actual lee atributos que NO existen:

    x_coords = getattr(rotated_bbox, 'x', None)       # -> None (no tiene .x)
    y_coords = getattr(rotated_bbox, 'y', None)       # -> None (no tiene .y)
    size_coords = getattr(rotated_bbox, 'size', None) # -> (w, h) (este sí)

El `RotatedBoundingBox` de homr (ver `bounding_boxes.py`) expone `.center=(cx,cy)`,
`.size=(w,h)`, `.angle` y las 4 esquinas. Como usás `getattr(..., None)` no falla:
guarda `x:null, y:null`, y por eso el JSON nunca sirvió para posicionar.

Reemplazá la función por la de **`export_measure_coordinates_FIX.py`** (guarda
`center`, `size`, `angle` y `corners`). El `player_data_builder.py` ya lee ese formato.

Recomendado: al inicio de `generate_xml(...)`, borrá el JSON previo (la función
acumula con `data.update`):

    if os.path.exists("output_coordinates.json"):
        os.remove("output_coordinates.json")

---

## buildozer.spec — incluir el HTML en el APK (IMPORTANTE)

Buildozer solo empaqueta las extensiones de `source.include_exts` (por defecto
`py,png,jpg,kv,atlas`). El `.html` NO entra salvo que lo agregues:

    source.include_exts = py,png,jpg,kv,atlas,html,json,mp3,ttf

(agregá al menos `html`). El permiso de INTERNET ya lo tenés por la descarga de
modelos; el reproductor lo usa para bajar Tone.js y los samples de piano la primera vez.

---

## Cómo funciona en runtime

1. Se procesa imagen/PDF → homr genera `<nombre>.musicxml`, y se guardan
   `<nombre>.png` y `<nombre>.coords.json` al lado.
2. En Home, cada tema tiene el botón ♪. Al tocarlo, `play_file()` arma
   `APP_STORAGE/player/` con `player.html` + `player_data.js` (data inyectada) +
   `score.png`, y abre un WebView a pantalla completa (con botón "Cerrar").
3. El WebView reproduce con Tone.js y resalta el compás activo. Con coordenadas
   válidas muestra la imagen con compases clicables; si no, cae a modo grilla y
   reproduce igual (el audio no depende de las coordenadas).

## Estado

- **Audio**: funciona solo con el MusicXML. Listo.
- **Sincronizado visual**: depende de `.coords.json`. La conversión ya está calibrada
  al formato real de homr (center/size/corners) y arma el rectángulo de cada compás
  entre barras, detectando cambios de sistema. Conviene verificarlo con una
  transcripción real y, si hace falta, ajustar el margen del primer compás de cada
  renglón en `player_data_builder.build_measure_rects`.
