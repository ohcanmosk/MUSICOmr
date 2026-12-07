# MUSICOmr

Optical Music Recognition (convert a picture or PDF of sheet music into a machine-readable
MusicXML file) for Android, plus an in-app playback feature that reproduces the score
with audio while highlighting the active measure on the page image.

MUSICOmr is a fork of [Andromr](https://github.com/aicelen/Andromr) by
[aicelen](https://github.com/aicelen), which itself is built on
[homr](https://github.com/liebharc/homr) by
[Christian Liebhardt](https://github.com/liebharc). This fork keeps all of the
OMR functionality of Andromr and adds a score player on top of it.

## How to use
- Scan or open image(s)/pdf
- Run optical music recognition (leave the app focused)
- Export the resulting MusicXML via the Share button, or
- Tap the ♪ (play) button next to a processed score to open the in-app player

## Features
- All features of Andromr / homr (near state-of-the-art optical music recognition)
- Support for multiple pages
- Privacy (your scores stay on your device; see [Privacy Policy](privacy_policy.txt))
- **In-app score player**: plays back the MusicXML with synced page/measure
  highlighting, tap-to-select a measure range, adjustable BPM, loop, and zoom/pan
  on the score image
- **Selectable instruments** for playback: piano, acoustic guitar, electric
  guitar, electric bass, organ, and a fully offline synthesizer
- A classical computer-vision fallback measure detector (independent of the
  ML pipeline), used when homr's own measure geometry isn't available or
  reliable

## Technical Details
MUSICOmr uses **Kivy** and **KivyMD** for the UI, with **Buildozer** to generate the APK.
The OMR engine is based on [homr](https://github.com/liebharc/homr), which provides great
quality due to the use of Machine Learning. Big thanks to
[Christian Liebhardt](https://github.com/liebharc) for open-sourcing homr, and to
[aicelen](https://github.com/aicelen) for open-sourcing Andromr, the app shell this
project is forked from.

homr itself uses 2 different models: a segmentation model and a transformer model
(encoder and decoder). The segmentation model runs using LiteRT; the transformer
(homr model 617, encoder quantized to int8) runs using OnnxRuntime. The model files are
downloaded on first start from this repository's releases (`modelos-v1`, `modelos-v2`).

The inference code is written in Java and called from the python app using pyjnius. On
most recent phones you should be able to scan one page in around 30 seconds.

### The score player
The player runs inside an Android WebView and uses [Tone.js](https://tonejs.github.io/)
for audio synthesis/sample playback. Piano samples come from the Salamander Grand Piano
(Alexander Holm, CC BY 3.0); the other instruments (guitar, bass, organ) come from
[tonejs-instruments](https://github.com/nbrosowsky/tonejs-instruments) (nbrosowsky,
CC BY 3.0). Sampled instruments are downloaded over the network the first time they're
selected; the synthesizer option needs no download and works fully offline. See
`oss_licenses.txt` for the complete list.

## Build
*Note: Buildozer is really fragile and support is limited.*

MUSICOmr is built with buildozer under WSL. If you are new to buildozer you can follow
this [tutorial](https://www.youtube.com/watch?v=pzsvN3fuBA0) for setting buildozer up.

Modifications to buildozer are listed in `buildozer.spec`.

## Contributing
PRs are welcome :)

If you only want to change something about the homr backend please first think about
contributing to [homr](https://github.com/liebharc/homr) directly, or to
[Andromr](https://github.com/aicelen/Andromr) if it's an app-shell change unrelated to
the player feature. Changes made upstream benefit this fork too.

## Acknowledgments
Thanks to [aicelen](https://github.com/aicelen) for open-sourcing Andromr, and to
[Christian Liebhardt](https://github.com/liebharc) for open-sourcing homr.
All the other open-source licenses are listed in `oss_licenses.txt`.

## License
MUSICOmr is open-sourced under the AGPL 3.0 license, the same license as the Andromr
and homr projects it's built on. See `LICENSE` for the full text.
