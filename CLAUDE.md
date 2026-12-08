# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

MUSICOmr is an Android app (Kivy/KivyMD, packaged with Buildozer) that performs Optical Music Recognition: it turns a photo/PDF of sheet music into a MusicXML file, using the [homr](https://github.com/liebharc/homr) engine vendored under `homr/`. MUSICOmr is a fork of [Andromr](https://github.com/aicelen/Andromr) (aicelen) and adds an in-app playback feature (audio + synced page highlighting, selectable instruments) on top of upstream homr/Andromr.

If a change is purely to the homr OMR backend (not Android/UI-specific), consider whether it belongs upstream in homr instead of here (see README.md "Contributing").

## Commands

- Install deps: `pip install -r requirements.txt`
- Lint: `ruff check .` (config in `ruff.toml`, line length 100, target py310)
- Run tests: `pytest pytests/` — `test_hashes_of_models.py` (model download/hash verification; needs the full app env) and `test_comparar_por_categoria.py` (the MusicXML comparator, stdlib only)
- Run OMR standalone (no Android/UI): call `homr.main.homr(image_path, output_path)`. Note the `if __name__ == "__main__"` block at the bottom of `homr/main.py` passes only one argument and is broken.
- Desktop test env (Windows): Python 3.10 with `requirements.txt` plus `tensorflow==2.19.0` (the segmentation model is `.tflite` and desktop runs it through TensorFlow). Models go in `data/models/` (ignored by git). Kivy grabs CLI arguments on import — scripts that take arguments must set `KIVY_NO_ARGS=1` first.
- Evaluate recognition quality against known-correct scores (see "Evaluation" below):
  - `python -m validation.preparar_referencias` — builds `referencias/`
  - `python -m validation.evaluar_referencias [pieces] [--etiqueta X] [--solo-comparar]` — runs the app's pipeline on them and prints a per-category / per-piece table
  - `python -m validation.comparar_por_categoria --ref correct.musicxml --homr output.musicxml` — compare any two files
- Build the Android APK: done via `buildozer` under WSL (see README.md "Build"). Buildozer is fragile; config lives in `buildozer.spec`. `source.include_exts` controls which file extensions get packaged into the APK — new asset types (e.g. `.html`) must be added there explicitly.

There is no build/lint/test step for the Kivy UI itself beyond running the app (`python main.py` on desktop, where `plyer` is used instead of Android-specific APIs).

## Architecture

### Two layers: Android app shell vs. OMR engine

- **`main.py`** — the Kivy/KivyMD app (`MUSICOmr(MDApp)`), screens (`LandingPage`, `ProgressPage`, `SettingsPage`, etc.), file picking/scanning, model downloads, and orchestration of OMR runs on background threads (`ThreadPoolExecutor`). Platform branches on `kivy.utils.platform == "android"` throughout (Android uses `pyjnius`/`jnius`, `androidstorage4kivy`, document scanner; desktop uses `plyer.filechooser`).
- **`homr/`** — the vendored OMR pipeline (image → symbols → MusicXML). Entry point is `homr/main.py:homr(path, output_path)`, which calls `process_image` through this rough sequence: `autocrop` → `resize_image` → CLAHE color adjust → segmentation inference (`homr/segmentation/`) → noise filtering → bounding-box/staff/bar-line/notehead/rest detection → `find_braces_brackets_and_grand_staff_lines` (grand staff merging) → `parse_staffs` (transformer model, `homr/transformer/`) → `homr/music_xml_generator.py:generate_xml`. Staff detection (`homr/staff_detection.py`): a mid-system clef change can break a staff's lines into two pieces; `remove_duplicate_staffs` merges pieces that sit side by side at the same height (`_are_pieces_of_the_same_staff`) instead of keeping only one — dropping one cut half the system out of the transformer input (Para Elisa p.2, M31–M32). Core geometry types (`RotatedBoundingBox`, `BoundingEllipse`, `Staff`, `MultiStaff`) live in `homr/bounding_boxes.py` and `homr/model.py`; parsed/decoded musical results live in `homr/results.py` (`ResultStaff`, `ResultMeasure`, `ResultNote`, etc.).
- **`globals.py`** — resolves `APP_STORAGE` (Android external files dir vs. local `./data`), model/image/XML paths, and `AppData` (persisted settings + expected model hashes, used for download verification).
- **`config.py`** — trivial app-wide constants (`CONFIG_PATH`, `DEFAULT_VOLUME`).
- **`training/`, `torch2tflite/`, `validation/`** — offline model training/conversion/validation tooling for the segmentation and transformer models; not part of the runtime app. (`training/` comes from an older homr version than the current model 617.)

### Models and inference

- **Segmentation**: `segnet_308_int8.tflite`, run with LiteRT (TensorFlow on Windows desktop).
- **Transformer: homr model 617** (since app 1.9.0; before it was Andromr's 414). Paths/names in `homr/transformer/configs.py`:
  - encoder `encoder_617_int8.onnx` — homr's fp32 ONNX encoder dynamically quantized to int8 with onnxruntime (17 MB; verified to produce the same symbols as fp32);
  - decoder `decoder_617_logits.onnx` — homr's decoder as released (already int8, outputs raw logits plus an unused `attention` output).
- `homr/transformer/vocabulary.py` is copied from upstream homr and **must match the model exactly** (617: 285 rhythm / 72 pitch / 7 lift / 5 position / 96 articulation / 17 slur tokens). New tokens vs 414: `octaveShift_8va`/`8vb`/`octaveShiftStop`, `dynamic_*`, octave clefs (`clef_G2_8vb`…), positions `upper2`/`lower2`, slur tokens that also carry beam state (`beamStart_slurStop`…).
- **On Android the transformer runs in Java** (`java/Staff2Score.java`, called via pyjnius from `homr/transformer/tromr.py`): `OnnxEncoder.java` for `.onnx` encoders, `LiteRTModel.java` for `.tflite` (chosen by file extension, so rolling back to 414 needs no code change); the decoder uses onnxruntime-android (version pinned in `buildozer.spec` `android.gradle_dependencies`). XNNPACK is optional (falls back to plain CPU). On desktop the same flow is Python: `encoder_inference.py` / `decoder_inference.py`.
- The decoder logits enable the "second best" retry (`staff_parsing.py`): greedy decoding can derail, and forcing the 2nd-best rhythm token at the least-confident step explores another branch.
- `homr/music_xml_generator.py` handles the 617 tokens: octave shifts and octave clefs are written as `<octave-shift>` / `<clef-octave-change>` and pitches are transposed to **sounding** pitch (the model always outputs written pitch; a shift ends at `octaveShiftStop` or the end of the staff line). The model often misses `octaveShiftStop`, so `_fin_de_8va_implicito` **estimates** the end: the melody moves by step and the next written note jumps up ~an octave (≥ 9 semitones with the shift, ≤ 2 without) — the engraver ended the 8va. It is a heuristic; the player's per-note 8va correction is the fallback. `group_into_chords` splits non-note symbols (8va, dynamics, clefs) out of note chords — left inside they became fake rests / zero durations. Dynamics are not written yet; unknown articulations are skipped with a warning instead of aborting. Barlines/repeats/voltas follow upstream homr's rule: a sign that ends a measure goes to its right barline and closes it, but if the current measure has no notes yet (start of a line, or right after another sign: `repeatEnd voltaStop barline`, `doublebarline repeatStart`) it belongs to the previous measure; `voltaStop` also goes to the measure before. Before, each sign closed its own measure: empty measures and 1st/2nd endings shifted by one.

### Model distribution (GitHub releases)

- Models are **not** in git (`.onnx`/`.tflite`/`.pth` are ignored). The app downloads them on first start from releases of this (public) repo: `modelos-v1` (segnet 308, plus the 414 encoder/decoder kept for rollback) and `modelos-v2` (617 encoder/decoder).
- `homr/main.py:_MODEL_SOURCES` lists, per model file, ordered download sources (own release first, then upstream homr/Andromr as fallback); each source has a `hash_key` into `globals.AppData.hashes` (SHA-256 of the **zip**) and optionally an `extracted_name` to rename after unzipping. A failing source (404, network, hash) falls through to the next one.
- Rules: **never delete a published release and never replace a file inside one** (installed app versions verify the hash and would break). A new model = new release (`modelos-vN`) + new file name in `configs.py` (the app then downloads it and `delete_unused_models` removes the old one on Android). Rolling back = pointing `configs.py` at the old names.

### Player feature (this fork's addition on top of upstream Andromr)

Adds a "Reproducir" (Play) button per score in `LandingPage` that opens an in-app WebView player synced to the page image, driven by MusicXML timing plus per-measure bounding-box coordinates.

Flow: `main.py` (`MUSICOmr.play_file`) → `play_score.py:prepare_and_play` → assembles a work directory (`player.html` + injected `player_data.js` + copied page PNGs) → `webview_player.py:open_player` opens it in an Android WebView.

- **`homr/music_xml_generator.py:export_measure_coordinates`** — while generating the XML, also dumps each measure's `RotatedBoundingBox` (`center`, `size`, `angle`, `corners` — note: `RotatedBoundingBox` has no `.x`/`.y`/`.size`-as-tuple-of-scalars, see `homr/bounding_boxes.py`) to `output_coordinates.json`.
- **`measure_geometry.py`** — post-processes/exports the raw measure geometry from a homr run.
- **`measure_extractor.py` / `measure_extractor_cv.py`** — an alternative, classical-CV (OpenCV) measure/staff detector, independent of homr's ML pipeline; used as a fallback method (`method="cv"` in `prepare_and_play`) when homr's own coordinates aren't available or reliable.
- **`measure_mapper_mixer.py`** — merges a MusicXML file with the spatial (bounding-box) JSON produced above.
- **`player_data_builder.py`** — builds the JSON payload (`window.SCORE_DATA`) consumed by the player: parses the MusicXML for timing/measures and combines it with per-page image size + measure rectangles (`build_measure_rects`) so the frontend can highlight the active measure during playback. Its timing repairs homr's XML: hybrid shared/per-voice cursor, false-triplet correction, misread time signatures, cross-barline tie merging, and `_comprimir_voces_desbordadas` (a single voice longer than its measure — fast figures misread — is compressed to fit so no notes fall past the barline). Each note in `notes_detail` carries `staff` ("1" = upper). Each measure may carry `repeat_start`, `repeat_end` (times), `ending` ([1]/[2]) and `ending_stop`; marks found on empty measures (XML from older versions) are moved to the neighbouring measure.
- **`player_template.py`** — holds the player HTML as an embedded Python string constant (`PLAYER_HTML`), because Buildozer does not reliably package `.html` as a data file unless added to `source.include_exts`; `player.html` at the repo root is the source-of-truth/dev copy. Both files must be kept in sync manually — there is no build step that regenerates one from the other.
- **Instrument selection** (inside `player.html`/`player_template.py`'s `<script>`): an `INSTRUMENTS` registry maps a key to either a `Tone.Sampler` (piano/guitar-acoustic/guitar-electric/bass-electric/organ, samples fetched over the network from Tone.js/tonejs-instruments CDNs) or a `Tone.PolySynth` (`synth`, fully offline, no download). `loadInstrument()` disposes the previous instrument, stops playback, and rebuilds `synth` from the selected entry; the choice persists in `localStorage`.
- **Player interactions** (in `player.html`): tap = select range start/end, double tap = cycle mute → skip → normal. Pinch zoom + horizontal pan are handled in JS; **vertical scroll is always native** (`touch-action: pan-y`) and a 12 px slop separates taps from pans (without it, finger jitter swallowed taps while zoomed). The **8va button**: with several measures selected it shifts their upper staff up an octave; with one measure it opens a per-note row (each chip = one onset/chord or grace of the upper staff, tap cycles normal → +8va → −8va, keyed `measure|column` so it survives reloads) that overrides the measure flag — fixes an automatic 8va that ends too early or too late. Both stored per document in `localStorage` (`ottava:` / `ottava-notas:`); reprocessing the score can make per-note keys stale.
- **Repeats** (`ordenConRepeticiones` in `player.html`, toggle **🔂 Rep**, default on): "Hasta el final" follows repeats and 1st/2nd endings from the first time the chosen measure sounds; a selection repeats only the sections it contains entirely (the measure a `:|` jumps back to must be inside it; otherwise that section plays straight, both endings included). D.C./D.S./Coda/Fine are not handled yet. Changing BPM or any option while playing re-schedules and resumes at the measure that was sounding (`playMeasures(list, desde)`, `posicionEquivalente`).
- **`webview_player.py`** — Android WebView integration. Notable constraints (see file header comments): loads via `file://` (not `http://127.0.0.1`, blocked by Android 9+ cleartext policy); avoids `PythonJavaClass` proxies and direct Java field assignment because jnius failures inside the Android UI thread are silently swallowed; the player's "Cerrar" (Close) button signals Python by setting `document.title = "__CLOSE__"`, polled from the Kivy clock.
- Player asset layout: `<PLAYER_ASSETS>/<xml stem>/pN.png` + `pN.coords.json` per page, kept in a separate `player_assets` directory from `XML_PATH` — anything saved directly next to the `.musicxml` would show up as a spurious extra document in the Home screen's file list.

When touching the coordinate/geometry pipeline, keep `homr/music_xml_generator.py` (coordinate export), `measure_geometry.py`, `measure_mapper_mixer.py`, and `player_data_builder.py:build_measure_rects` consistent — they share the same on-disk JSON schema (`center`/`size`/`angle`/`corners`).

### Evaluation (measuring recognition quality)

- `validation/comparar_por_categoria.py` compares homr's MusicXML with a correct one, aligning measures by content (Needleman-Wunsch, so a merged/split measure doesn't shift everything after it) and splitting errors into categories: missing/extra barlines, pitches (F1), rhythm (onsets per staff), grace notes, undetected 8va, and repeats/endings (`|:`, `:|`, ending start/stop) (reference `<octave-shift>` vs homr reading written pitch). It measures the XML as written; the player's timing repairs are not applied.
- `validation/preparar_referencias.py` builds `referencias/<piece>/` (**ignored by git**): `reference.musicxml`, `pagina_N.png` rendered *from that same file* (Verovio + resvg for the music21 corpus pieces; MuseScore for the DCML `.mscx` piano pieces, which are CC BY-NC-SA — fine for evaluation, careful for training) and `fuente.txt`. Extra deps (dev only): `verovio`, `resvg-py`, and MuseScore 4 installed.
- `validation/evaluar_referencias.py` recognizes each page like the app, merges pages with `homr/relieur.py:merge_xmls`, saves `homr_<label>.musicxml` next to the reference and prints the comparison. Results of different models live side by side (label defaults to the model name).
- Baseline (14 pieces, 815 measures): model 414 → 617: perfect measures 49% → 71%, rhythm 60% → 77%, pitches 98% → 99%, undetected 8va 6/6 → 1/6; repeats/endings 44/50 with 617. Weakest area: rhythm with several voices in one staff (homr's `<backup>` placement), e.g. Schumann Kinderszenen 1 and Maple Leaf Rag.
- Never use the reference pieces for training — the measurement would stop being valid.

## Conventions

- Ruff is configured with `ban-relative-imports = "all"` — use absolute imports (e.g. `from homr.model import ...`, not relative dots) throughout.
- Comments and docstrings in the player-feature files above are written in Spanish, matching the rest of that subsystem; upstream homr code is in English.
- Commit messages are in Spanish and **carry no AI attribution** (no `Co-Authored-By: Claude`, no session links): the project is published under the maintainer's name only.
- License is AGPL-3.0 (inherited from homr/Andromr): the app is on Play Store, so the repo is public and each published version gets a git tag (`vX.Y.Z`) on the exact commit that was compiled; bump `version` in `buildozer.spec` and `license_text.txt` together.
