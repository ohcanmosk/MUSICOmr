# Integración del reproductor en Andromr

Archivos nuevos (copiar a la raíz del proyecto, junto a `main.py`):

- `player_data_builder.py`  — arma el dataset del reproductor desde el MusicXML (+ coords).
- `player.html`             — el reproductor (WebView).
- `webview_player.py`       — abre el WebView nativo de Android.
- `play_score.py`           — orquesta: prepara la carpeta y abre el reproductor.

Solo hay que tocar **dos** archivos existentes. Los parches son mínimos.

---

## 1) `main.py` — imports (arriba, junto a los "Own imports")

```python
from play_score import prepare_and_play
```

Y donde defines rutas (usás `APP_STORAGE`/`XML_PATH` de globals), agregá una carpeta
temporal para el reproductor. Si no tenés una, podés usar:

```python
PLAYER_WORK = os.path.join(APP_STORAGE, "player")
```

---

## 2) `main.py` — guardar imagen + coords junto al MusicXML (en `run_homr`)

Hoy `run_homr` **borra** las imágenes (`os.remove(path)`) y no conserva las
coordenadas. Para que el reproductor pueda mostrar la partitura, guardá una copia
de la imagen y del `output_coordinates.json` con el mismo nombre base del XML.

Dentro de `run_homr`, en el bucle `for path, out_path in zip_longest(...)`,
**después** de llamar a `homr(...)` y antes de `os.remove(path)`:

```python
            # --- guardar imagen y coords para el reproductor ---
            base = os.path.splitext(out_path)[0]
            try:
                # imagen de la partitura (copiamos, no movemos, por si verify)
                import shutil
                shutil.copyfile(path, base + ".png")
            except Exception as e:
                eprint(f"No se pudo guardar la imagen del reproductor: {e}")

            # homr escribe las coordenadas en 'output_coordinates.json' en el cwd
            # (ver music_xml_generator.export_measure_coordinates). Lo movemos al
            # lado del XML si existe.
            coords_default = "output_coordinates.json"
            if os.path.exists(coords_default):
                try:
                    os.replace(coords_default, base + ".coords.json")
                except Exception as e:
                    eprint(f"No se pudo guardar las coords del reproductor: {e}")
            # ----------------------------------------------------
```

> Nota: si más adelante renombrás el XML al título del usuario (al final de
> `run_homr`), renombrá también los `.png` y `.coords.json` que acompañan.
> Ejemplo, junto al `os.rename(out_paths_final[0], new_path)`:
> ```python
> old_base = os.path.splitext(out_paths_final[0])[0]
> new_base = os.path.splitext(new_path)[0]
> for ext in (".png", ".coords.json"):
>     if os.path.exists(old_base + ext):
>         os.rename(old_base + ext, new_base + ext)
> ```

---

## 3) `main.py` — botón "Reproducir" en la lista (en `LandingPage.update_scrollview`)

Junto a los botones `b_export` y `b_delete`, agregá un botón de play:

```python
            b_play = MDIconButton(
                icon="play-circle-outline",
                on_release=lambda func, path=os.path.join(XML_PATH, file): self.app.play_file(path),
                size_hint_x=None,
                pos_hint={"center_y": 0.5},
                theme_icon_color="Custom",
                icon_color=self.app.theme_cls.primary_color,
            )
            row.add_widget(l_name)
            row.add_widget(b_play)      # <--- nuevo
            row.add_widget(b_export)
            row.add_widget(b_delete)
```

---

## 4) `main.py` — método `play_file` en la clase `Andromr`

Agregá este método a la clase `Andromr` (junto a `change_screen`, `show_toast`, etc.):

```python
    def play_file(self, musicxml_path):
        """Abre el reproductor visual para un .musicxml de la lista."""
        base = os.path.splitext(musicxml_path)[0]
        image_path = base + ".png"
        coords_path = base + ".coords.json"
        image_path = image_path if os.path.exists(image_path) else None
        coords_path = coords_path if os.path.exists(coords_path) else None
        try:
            prepare_and_play(
                musicxml_path=musicxml_path,
                work_dir=PLAYER_WORK,
                image_path=image_path,
                coordinates_path=coords_path,
            )
        except Exception as e:
            self.show_info(text=f"No se pudo abrir el reproductor: {e}", title="Error")
```

---

## 5) `music_xml_generator.py` — ruta determinística del JSON de coordenadas (opcional pero recomendado)

Hoy `export_measure_coordinates` escribe siempre en `output_coordinates.json` en el
directorio actual, y ACUMULA sobre corridas previas (hace `data.update`). Para que
cada transcripción arranque limpia, borrá ese archivo al comenzar cada documento, o
pasale un `output_path` propio por corrida. Lo más simple: en `music_xml_generator.py`,
al inicio de `generate_xml(...)`, borrá el archivo previo:

```python
    if os.path.exists("output_coordinates.json"):
        os.remove("output_coordinates.json")
```

(Así el `.coords.json` que guarda `run_homr` corresponde solo al documento recién
procesado.)

---

## Requisitos Android (buildozer.spec)

- Permiso de internet ya lo tenés (descarga de modelos). El reproductor usa internet
  para bajar Tone.js (CDN) y los samples de piano (Salamander) la primera vez.
- No hace falta ninguna receta extra: el WebView usa `android.webkit` vía jnius,
  que ya está disponible. `android.runnable.run_on_ui_thread` viene con
  python-for-android.

## Estado del sincronizado visual (importante)

El AUDIO funciona solo con el MusicXML (no necesita coordenadas). El resaltado
sobre la imagen necesita `output_coordinates.json`. La conversión de esas
coordenadas al rectángulo de cada compás está en
`player_data_builder.build_measure_rects` / `_barline_bbox_from_coords`, hecha de
forma defensiva porque el formato exacto de `x/y/size` de homr hay que confirmarlo
con un ejemplo real. Mientras no haya coords válidas, el reproductor cae al modo
grilla (compases como celdas) y reproduce igual. Pasá un `output_coordinates.json`
real (de una transcripción) para terminar de calibrar los rectángulos.
