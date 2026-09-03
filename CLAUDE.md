# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

MUSICOmr is an Android app (Kivy/KivyMD, packaged with Buildozer) that performs Optical Music Recognition: it turns a photo/PDF of sheet music into a MusicXML file, using the [homr](https://github.com/liebharc/homr) engine vendored under `homr/`. MUSICOmr is a fork of [Andromr](https://github.com/aicelen/Andromr) (aicelen) and adds an in-app playback feature (audio + synced page highlighting, selectable instruments) on top of upstream homr/Andromr.

If a change is purely to the homr OMR backend (not Android/UI-specific), consider whether it belongs upstream in homr instead of here (see README.md "Contributing").

## Commands

- Install deps: `pip install -r requirements.txt`
- Lint: `ruff check .` (config in `ruff.toml`, line length 100, target py310)
- Run tests: `pytest pytests/` (there's currently one test, `pytests/test_hashes_of_models.py`, which checks the OMR model-download/hash-verification logic)
- Run OMR standalone (no Android/UI) on a sample image: `python -m homr.main` (see `if __name__ == "__main__"` at the bottom of `homr/main.py`; it currently hardcodes `test_data/entertainer/entertainer.png`)
- Build the Android APK: done via `buildozer` under WSL (see README.md "Build"). Buildozer is fragile; config lives in `buildozer.spec`. `source.include_exts` controls which file extensions get packaged into the APK — new asset types (e.g. `.html`) must be added there explicitly.

There is no build/lint/test step for the Kivy UI itself beyond running the app (`python main.py` on desktop, where `plyer` is used instead of Android-specific APIs).

## Architecture

### Two layers: Android app shell vs. OMR engine

- **`main.py`** — the Kivy/KivyMD app (`MUSICOmr(MDApp)`), screens (`LandingPage`, `ProgressPage`, `SettingsPage`, etc.), file picking/scanning, model downloads, and orchestration of OMR runs on background threads (`ThreadPoolExecutor`). Platform branches on `kivy.utils.platform == "android"` throughout (Android uses `pyjnius`/`jnius`, `androidstorage4kivy`, document scanner; desktop uses `plyer.filechooser`).
- **`homr/`** — the vendored OMR pipeline (image → symbols → MusicXML). Entry point is `homr/main.py:homr(path, output_path)`, which calls `process_image` through this rough sequence: `autocrop` → `resize_image` → CLAHE color adjust → segmentation inference (`homr/segmentation/`) → noise filtering → bounding-box/staff/bar-line/notehead/rest detection → `find_braces_brackets_and_grand_staff_lines` (grand staff merging) → `parse_staffs` (transformer model, `homr/transformer/`) → `homr/music_xml_generator.py:generate_xml`. Core geometry types (`RotatedBoundingBox`, `BoundingEllipse`, `Staff`, `MultiStaff`) live in `homr/bounding_boxes.py` and `homr/model.py`; parsed/decoded musical results live in `homr/results.py` (`ResultStaff`, `ResultMeasure`, `ResultNote`, etc.).
- **`globals.py`** — resolves `APP_STORAGE` (Android external files dir vs. local `./data`), model/image/XML paths, and `AppData` (persisted settings + expected model hashes, used for download verification).
- **`config.py`** — trivial app-wide constants (`CONFIG_PATH`, `DEFAULT_VOLUME`).
- **`training/`, `torch2tflite/`, `validation/`** — offline model training/conversion/validation tooling for the segmentation and transformer models; not part of the runtime app.

### Player feature (this fork's addition on top of upstream Andromr)

Adds a "Reproducir" (Play) button per score in `LandingPage` that opens an in-app WebView player synced to the page image, driven by MusicXML timing plus per-measure bounding-box coordinates.

Flow: `main.py` (`MUSICOmr.play_file`) → `play_score.py:prepare_and_play` → assembles a work directory (`player.html` + injected `player_data.js` + copied page PNGs) → `webview_player.py:open_player` opens it in an Android WebView.

- **`homr/music_xml_generator.py:export_measure_coordinates`** — while generating the XML, also dumps each measure's `RotatedBoundingBox` (`center`, `size`, `angle`, `corners` — note: `RotatedBoundingBox` has no `.x`/`.y`/`.size`-as-tuple-of-scalars, see `homr/bounding_boxes.py`) to `output_coordinates.json`.
- **`measure_geometry.py`** — post-processes/exports the raw measure geometry from a homr run.
- **`measure_extractor.py` / `measure_extractor_cv.py`** — an alternative, classical-CV (OpenCV) measure/staff detector, independent of homr's ML pipeline; used as a fallback method (`method="cv"` in `prepare_and_play`) when homr's own coordinates aren't available or reliable.
- **`measure_mapper_mixer.py`** — merges a MusicXML file with the spatial (bounding-box) JSON produced above.
- **`player_data_builder.py`** — builds the JSON payload (`window.SCORE_DATA`) consumed by the player: parses the MusicXML for timing/measures and combines it with per-page image size + measure rectangles (`build_measure_rects`) so the frontend can highlight the active measure during playback.
- **`player_template.py`** — holds the player HTML as an embedded Python string constant (`PLAYER_HTML`), because Buildozer does not reliably package `.html` as a data file unless added to `source.include_exts`; `player.html` at the repo root is the source-of-truth/dev copy. Both files must be kept in sync manually — there is no build step that regenerates one from the other.
- **Instrument selection** (inside `player.html`/`player_template.py`'s `<script>`): an `INSTRUMENTS` registry maps a key to either a `Tone.Sampler` (piano/guitar-acoustic/guitar-electric/bass-electric/organ, samples fetched over the network from Tone.js/tonejs-instruments CDNs) or a `Tone.PolySynth` (`synth`, fully offline, no download). `loadInstrument()` disposes the previous instrument, stops playback, and rebuilds `synth` from the selected entry; the choice persists in `localStorage`.
- **`webview_player.py`** — Android WebView integration. Notable constraints (see file header comments): loads via `file://` (not `http://127.0.0.1`, blocked by Android 9+ cleartext policy); avoids `PythonJavaClass` proxies and direct Java field assignment because jnius failures inside the Android UI thread are silently swallowed; the player's "Cerrar" (Close) button signals Python by setting `document.title = "__CLOSE__"`, polled from the Kivy clock.
- Player asset layout: `<PLAYER_ASSETS>/<xml stem>/pN.png` + `pN.coords.json` per page, kept in a separate `player_assets` directory from `XML_PATH` — anything saved directly next to the `.musicxml` would show up as a spurious extra document in the Home screen's file list.

When touching the coordinate/geometry pipeline, keep `homr/music_xml_generator.py` (coordinate export), `measure_geometry.py`, `measure_mapper_mixer.py`, and `player_data_builder.py:build_measure_rects` consistent — they share the same on-disk JSON schema (`center`/`size`/`angle`/`corners`).

## Conventions

- Ruff is configured with `ban-relative-imports = "all"` — use absolute imports (e.g. `from homr.model import ...`, not relative dots) throughout.
- Comments and docstrings in the player-feature files above are written in Spanish, matching the rest of that subsystem; upstream homr code is in English.
