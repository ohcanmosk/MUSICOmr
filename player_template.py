"""
player_template.py
------------------
El HTML del reproductor incrustado como string de Python.
Para editar: modifica player.html y regenera este archivo.
"""

PLAYER_HTML = r"""<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0, user-scalable=yes">
    <title>Reproductor OMR</title>
    <style>
        html, body { margin: 0; padding: 0; background: #1e1e1e; color: #fff;
            font-family: 'Segoe UI', Roboto, sans-serif; -webkit-tap-highlight-color: transparent; }
        body { padding: 0 12px 24px; }

        /* ---------- Barra fija (siempre visible al hacer scroll) ---------- */
        #sticky {
            position: sticky; top: 0; z-index: 100;
            background: #1e1e1e;
            padding: 6px 0 6px;
            box-shadow: 0 6px 12px -6px rgba(0,0,0,.9);
        }
        h1 { text-align: center; color: #FF9800; font-size: .95em; margin: 2px 0 6px; }

        /* Todo el panel va compacto: en el telefono ocupaba casi toda la
           pantalla y no dejaba lugar para ver la partitura. */
        #toolbar {
            background: #242424; padding: 8px; border-radius: 8px;
            display: flex; gap: 6px; align-items: center; flex-wrap: wrap;
            border-left: 4px solid #FF9800;
        }
        button {
            background: #FF9800; color: #1a1a1a; border: none; padding: 8px 9px;
            border-radius: 6px; font-weight: bold; font-size: .8em; cursor: pointer;
        }
        button:disabled { opacity: .5; }
        button#btn-stop { background: #f44336; color: #fff; }
        button#btn-close { background: #555; color: #fff; }
        button.toggle-off { background: #444; color: #bbb; }

        #bpm-row {
            display: flex; align-items: center; gap: 8px;
            margin-top: 6px; padding: 5px 8px; background: #242424; border-radius: 8px;
        }
        #bpm-row label { font-weight: bold; font-size: .85em; color: #ccc; }
        input[type=range] { flex: 1; accent-color: #FF9800; min-width: 80px; }
        #bpm-num {
            width: 56px; background: #1a1a1a; color: #FF9800; border: 2px solid #FF9800;
            border-radius: 6px; padding: 4px; font-size: .9em; font-weight: bold;
            text-align: center;
        }

        /* Instrumento y Adornos: UNA sola linea cada una. Los selectores se
           reparten el ancho que queda (min-width:0 deja que se achiquen en vez
           de saltar a otra linea). */
        #instrument-row, #grace-row {
            display: flex; align-items: center; gap: 6px; flex-wrap: nowrap;
            margin-top: 6px; padding: 5px 8px; background: #242424; border-radius: 8px;
        }
        #instrument-row label, #grace-row label {
            font-weight: bold; font-size: .78em; color: #ccc; flex: 0 0 auto; }
        #grace-row select:disabled { opacity: .45; }
        #instrument-select, #grace-row select {
            background: #1a1a1a; color: #FF9800; border: 2px solid #FF9800;
            border-radius: 6px; padding: 3px 4px; font-size: .78em; font-weight: bold;
            flex: 1 1 0; min-width: 0;
        }
        #instrument-status { flex: 0 1 auto; min-width: 0; }

        /* Rango / notas / ayuda: chicos, para que no le roben pantalla a la
           partitura. */
        #dashboard { display: flex; gap: 12px; padding: 4px 2px 0; flex-wrap: wrap; }
        .lbl { color: #888; font-size: .55em; text-transform: uppercase; }
        .val { font-size: .78em; font-weight: bold; }
        .hint { color: #999; font-size: .55em; font-style: italic; }

        /* ---------- Partitura ---------- */
        /* El viewport recorta; el contenido se escala con transform. Asi el zoom
           no afecta la barra de botones. touch-action:none deja que manejemos los
           gestos de pellizco nosotros. */
        /* touch-action: pan-y deja que el navegador haga el scroll vertical normal
           (con o sin zoom) y al mismo tiempo NOS entrega los gestos de pellizco y
           el desplazamiento horizontal. Con 'none' se bloqueaba todo y la
           partitura no se podia recorrer. */
        #score-viewport { overflow: hidden; margin: 12px auto 0; max-width: 1200px;
            background: #fff; box-shadow: 0 8px 18px rgba(0,0,0,.5); touch-action: pan-y; }
        #score-wrapper { position: relative; transform-origin: 0 0; }
        /* Sin borde a proposito: las lineas de 2px sobre la partitura caian
           encima de las notas y las plicas y costaba leerla. Queda solo un
           relleno translucido suave, que ubica el compas sin tapar nada. */
        .measure-box { position: absolute; border: none; cursor: pointer;
            box-sizing: border-box; transition: background-color .1s; }

        /* ---------- Grilla ---------- */
        #grid { display: flex; flex-wrap: wrap; gap: 8px; padding: 12px 0; }
        .m-cell { min-width: 56px; flex: 0 0 auto; text-align: center; padding: 14px 8px;
            border-radius: 8px; background: #2d2d2d; border: 2px solid #3d3d3d;
            cursor: pointer; font-weight: bold; }

        /* ---------- Estados de selección ----------
           Van separados a proposito: sobre la PARTITURA solo se pinta un
           relleno de alpha baja (hay que poder leer lo que hay debajo),
           mientras que en la GRILLA no hay nada abajo y conviene el contraste
           fuerte con borde. */
        .measure-box.sel-start   { background: rgba(33,150,243,.20); }
        .measure-box.in-range    { background: rgba(255,152,0,.16); }
        .measure-box.sel-end     { background: rgba(255,87,34,.20); }
        .measure-box.active-play { background: rgba(255,235,59,.34); }

        .m-cell.sel-start   { background: rgba(33,150,243,.35); border-color: #2196F3; }
        .m-cell.in-range    { background: rgba(255,152,0,.30); border-color: #FF9800; }
        .m-cell.sel-end     { background: rgba(255,152,0,.45); border-color: #FF5722; }
        .m-cell.active-play { background: rgba(255,235,59,.55); border-color: #FFEB3B; }

        /* ---------- Compases anulados ----------
           El doble toque cicla tres estados: normal -> silenciado -> salteado.
           Van DESPUES de los estados de seleccion para ganar en la cascada
           aunque el compas este seleccionado o sonando.

              muted   = suena como silencio pero CONSERVA su lugar en el tiempo.
              skipped = se omite: el compas siguiente suena de inmediato. */

        /* --- Silenciado: cruz suave roja + silencio de redonda --- */
        .measure-box.muted, .m-cell.muted { background: rgba(244,67,54,.15); }
        .m-cell.muted { position: relative; border-color: #e57373; }
        /* Cruz suave, pero del mismo rojo que el resto: en gris tenue no se
           distinguia sobre la partitura. Es mas fina y clara que la del
           salteado, que va llena y marcada. */
        .measure-box.muted::after, .m-cell.muted::after {
            content: ''; position: absolute; inset: 0; pointer-events: none;
            background:
              linear-gradient(to top right, transparent calc(50% - 1.5px),
                  rgba(211,47,47,.45) calc(50% - 1.5px), rgba(211,47,47,.45) calc(50% + 1.5px),
                  transparent calc(50% + 1.5px)),
              linear-gradient(to bottom right, transparent calc(50% - 1.5px),
                  rgba(211,47,47,.45) calc(50% - 1.5px), rgba(211,47,47,.45) calc(50% + 1.5px),
                  transparent calc(50% + 1.5px));
        }
        /* Silencio de redonda: el bloque colgado de la linea es el simbolo que se
           usa para callar un compas ENTERO, sea cual sea la metrica. Va como SVG
           embebido (data:) y no como caracter Unicode porque las fuentes
           musicales no estan garantizadas en el WebView de Android. Lleva un
           fondo claro detras para que se lea sobre la partitura. */
        .measure-box.muted::before, .m-cell.muted::before {
            content: ''; position: absolute; inset: 0;
            pointer-events: none; z-index: 2;
            background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 48 30'%3E%3Crect x='1' y='1' width='46' height='28' rx='6' fill='%23ffdede' fill-opacity='0.95' stroke='%23d32f2f' stroke-width='2'/%3E%3Crect x='9' y='12' width='30' height='2.6' fill='%23c62828'/%3E%3Crect x='16' y='14.6' width='16' height='8.4' fill='%23c62828'/%3E%3C/svg%3E");
            background-position: center;
            background-repeat: no-repeat;
            /* El simbolo se dibuja dentro del compas y NUNCA lo desborda: se
               toma el menor entre 34px y el 55% del ancho de la caja, asi en un
               compas angosto se achica solo. La primera declaracion es el
               respaldo para un WebView viejo que no entienda min(). */
            background-size: 34px auto;
            background-size: min(34px, 55%) auto;
        }

        /* --- Salteado: se omite. Cruz roja marcada, como estaba antes. --- */
        .measure-box.skipped, .m-cell.skipped { background: rgba(244,67,54,.16); }
        .m-cell.skipped { position: relative; border-color: #f44336; }
        .measure-box.skipped::after, .m-cell.skipped::after {
            content: ''; position: absolute; inset: 0; pointer-events: none;
            background:
              linear-gradient(to top right, transparent calc(50% - 1.5px),
                  rgba(211,47,47,.9) calc(50% - 1.5px), rgba(211,47,47,.9) calc(50% + 1.5px),
                  transparent calc(50% + 1.5px)),
              linear-gradient(to bottom right, transparent calc(50% - 1.5px),
                  rgba(211,47,47,.9) calc(50% - 1.5px), rgba(211,47,47,.9) calc(50% + 1.5px),
                  transparent calc(50% + 1.5px));
        }

        /* ---------- 8va ----------
           Linea violeta punteada ARRIBA del compas, como la del 8va impreso.
           Es un borde y no un ::before/::after porque esos ya los usan los
           estados silenciado/salteado. */
        .measure-box.ottava { border-top: 3px dashed #8e24aa; }
        .m-cell.ottava { border-top: 3px dashed #ba68c8; }
        button#btn-8va.toggle-on { background: #8e24aa; color: #fff; }
        /* Compas con alguna nota corregida a mano (no el compas entero). */
        .measure-box.ottava-parcial { border-top: 3px dotted #ba68c8; }
        .m-cell.ottava-parcial { border-top: 3px dotted #ba68c8; }

        /* Fila de correccion 8va nota por nota: una sola linea con scroll
           horizontal. Solo aparece con UN compas seleccionado y el boton 8va
           apretado. */
        #octava-row {
            display: none; align-items: center; gap: 5px; flex-wrap: nowrap;
            overflow-x: auto; margin-top: 6px; padding: 5px 8px;
            background: #242424; border-radius: 8px; border-left: 4px solid #8e24aa;
        }
        #octava-row.visible { display: flex; }
        #octava-row label {
            font-weight: bold; font-size: .78em; color: #ccc; flex: 0 0 auto; }
        button.oct-chip {
            flex: 0 0 auto; padding: 5px 7px; font-size: .75em;
            background: #444; color: #ddd;
        }
        button.oct-chip.up { background: #8e24aa; color: #fff; }
        button.oct-chip.down { background: #1565c0; color: #fff; }
        button.oct-chip.todo { border: 1px solid #ba68c8; }

        #fallback-note { color:#aaa; font-size:.78em; font-style:italic; margin: 10px 0 0; }

        /* ---------- Boton flotante: ocultar/mostrar controles ---------- */
        /* Vive FUERA de #sticky a proposito: tiene que seguir visible aunque
           #sticky este oculto, si no no habria forma de volver a mostrarlo. */
        #btn-toggle-ui {
            position: fixed; top: 8px; right: 8px; z-index: 300;
            padding: 8px 10px; border-radius: 50%; opacity: .82;
            box-shadow: 0 2px 6px rgba(0,0,0,.6);
        }
        /* Al ocultar controles quedan solo: Seleccion, Hasta el final, Parar
           y la barra de BPM, TODO en una sola fila y flotando sobre la
           partitura (sin fondo). El resto (titulo, loop, cerrar, instrumento,
           dashboard de rango/notas, linea de diagnostico) se esconde. */
        body.ui-hidden h1,
        body.ui-hidden #btn-loop,
        body.ui-hidden #btn-rep,
        body.ui-hidden #btn-8va,
        body.ui-hidden #btn-close,
        body.ui-hidden #instrument-row,
        body.ui-hidden #grace-row,
        body.ui-hidden #octava-row,
        body.ui-hidden #dashboard,
        body.ui-hidden #diag-line,
        body.ui-hidden #fallback-note { display: none; }

        /* Una sola fila: la barra de botones y la de BPM pasan a ser dos items
           de un mismo flex horizontal. padding-right deja libre la esquina
           donde vive #btn-toggle-ui para que no se solapen. */
        body.ui-hidden #sticky {
            box-shadow: none; background: transparent;
            padding: 6px 52px 6px 0;
            display: flex; align-items: center; gap: 8px; flex-wrap: nowrap;
        }
        /* Sin fondo ni barra lateral: los botones flotan sobre la partitura. */
        body.ui-hidden #toolbar {
            background: transparent; border-left: none; padding: 0;
            gap: 6px; flex-wrap: nowrap; flex: 0 0 auto;
        }
        body.ui-hidden #bpm-row {
            background: transparent; margin-top: 0; padding: 0;
            flex: 1 1 auto; min-width: 0; gap: 6px;
        }
        /* Solo el icono: se oculta la palabra de cada boton. */
        body.ui-hidden .btn-txt { display: none; }
        body.ui-hidden #bpm-row label { display: none; }
        /* Redondos y con sombra, para que se lean sobre la partitura blanca. */
        body.ui-hidden #toolbar button {
            padding: 9px 11px; border-radius: 50%; font-size: 1.05em;
            box-shadow: 0 2px 6px rgba(0,0,0,.55);
        }
        body.ui-hidden #bpm-num {
            width: 54px; padding: 4px; font-size: .9em;
            box-shadow: 0 2px 6px rgba(0,0,0,.55);
        }
    </style>
</head>
<body>

<button id="btn-toggle-ui" title="Ocultar/mostrar controles">🙈</button>

<div id="sticky">
    <h1>Reproductor de Partitura</h1>

    <div id="toolbar">
        <button id="btn-play" disabled>▶️<span class="btn-txt"> Selección</span></button>
        <button id="btn-play-end" disabled>⏭️<span class="btn-txt"> Hasta el final</span></button>
        <button id="btn-stop">⏹️<span class="btn-txt"> Parar</span></button>
        <button id="btn-loop" class="toggle-off">🔁 Loop: OFF</button>
        <button id="btn-rep" class="toggle-off"
                title="Hasta el final: respetar las repeticiones y las casillas 1a/2a">🔂 Rep: OFF</button>
        <button id="btn-8va" class="toggle-off"
                title="Varios compases: sube una octava el pentagrama de arriba. Un compas: abre la correccion nota por nota">8va</button>
        <button id="btn-close">✕ Cerrar</button>
    </div>

    <div id="bpm-row">
        <label for="bpm-num">BPM</label>
        <input type="number" id="bpm-num" min="30" max="240" step="1" value="100"
               inputmode="numeric" pattern="[0-9]*">
        <input type="range" id="bpm" min="30" max="240" value="100">
    </div>

    <div id="instrument-row">
        <label for="instrument-select">Instrumento</label>
        <select id="instrument-select"></select>
        <span id="instrument-status" class="hint"></span>
    </div>

    <div id="grace-row">
        <label for="grace-mode">Adornos</label>
        <select id="grace-mode"
                title="Donde suenan las notas de adorno (las notas chiquitas)"></select>
        <select id="grace-len"
                title="Que tan largos suenan los adornos cortos"></select>
    </div>

    <div id="octava-row">
        <label id="oct-label">8va</label>
        <button class="oct-chip todo" id="oct-todo">Todo</button>
        <span id="oct-notas" style="display:flex; gap:5px;"></span>
    </div>

    <div id="dashboard">
        <div>
            <div class="lbl">Rango</div>
            <div class="val" id="ui-range">--</div>
            <div class="hint">1er toque = inicio · 2do toque = fin · 3ro = reinicia</div>
            <div class="hint">doble toque en un compás: silenciar → saltear → normal</div>
        </div>
        <div>
            <div class="lbl">Notas (inicio)</div>
            <div class="val" id="ui-notes">--</div>
        </div>
    </div>
</div>

<div id="fallback-note" style="display:none;"></div>
<div id="score-viewport" style="display:none;"><div id="score-wrapper"></div></div>
<div id="grid" style="display:none;"></div>

<script src="https://cdnjs.cloudflare.com/ajax/libs/tone/14.8.49/Tone.js"></script>
<script src="player_data.js"></script>
<script>
// ======================================================================
// Estado
// ======================================================================
let startIdx = null;      // compás de inicio
let endIdx = null;        // compás de fin (puede ser igual al inicio)
let selPhase = 0;         // 0 = nada, 1 = inicio puesto, 2 = rango completo
let allMeasures = [];     // {index, data, els:[...]}  (puede haber 2 elementos: caja + celda)
let loopEnabled = false;
let lastPlayed = null;    // para re-programar si cambia el BPM
let posActual = 0;        // posicion (en lastPlayed) del compas que esta sonando
let playMode = null;      // 'sel' | 'end' : que boton se uso la ultima vez
let logicalMap = {};      // measure_index -> logical_data

// Compases anulados con doble toque. El indice NO esta en el mapa cuando el
// compas es normal; si esta, el valor dice de que forma se anula:
//
//   'muted'   -> no suena pero CONSERVA su tiempo (queda como un silencio).
//   'skipped' -> se omite del todo: el compas siguiente suena de inmediato.
//
// Es a proposito solo memoria: la marca dura mientras el reproductor este
// abierto y se pierde al cerrarlo.
const measureStates = new Map();
const ESTADOS = ['muted', 'skipped'];   // orden del ciclo al doble tocar
// Compases con 8va (indices). homr no reconoce el simbolo de octava (la linea
// "8- - -" sobre el pentagrama): lee las notas tal como estan escritas y suenan
// una octava abajo. Por eso se marca a mano con el boton 8va. A diferencia de
// silenciar/saltear, SI se guarda (localStorage, por documento): es una
// correccion de la partitura, no una preferencia del momento.
const ottava = new Set();
let ottavaKey = null;     // clave de localStorage para este documento
// Correcciones nota por nota: "compas|columna" -> +1 (sube) / -1 (baja) / 0.
// Mandan sobre la marca del compas entero. Sirven para los dos errores del
// 8va automatico: que termine antes o despues de lo que dice la partitura
// (el fin del 8va a veces es una estimacion, ver music_xml_generator.py).
const octNota = new Map();
let octNotaKey = null;
let editorOctava = false; // fila de correccion nota por nota abierta

// Toque a la espera de confirmarse como simple o doble (ver register).
let dobleToque = null;    // {idx, snap, timer}

// Ventana para distinguir un toque de dos. Hace falta porque el toque simple ya
// tiene accion (elegir inicio/fin de la seleccion): sin esperar, un doble toque
// dispararia ademas dos selecciones antes de silenciar.
const DOUBLE_TAP_MS = 260;

async function loadData() {
    if (window.SCORE_DATA) return window.SCORE_DATA;
    const r = await fetch('unified_player_data.json?v=' + Date.now());
    return await r.json();
}

function register(index, data, el) {
    let m = allMeasures.find(x => x.index === index);
    if (!m) { m = { index, data, els: [] }; allMeasures.push(m); }
    m.els.push(el);
    // Las cajas se crean cuando carga la imagen (despues de leer el 8va guardado).
    if (ottava.has(index)) el.classList.add('ottava');
    else if (tieneCorreccion(index)) el.classList.add('ottava-parcial');

    // Un toque = seleccionar; dos toques sobre el MISMO compas = cambiar su
    // estado.
    //
    // La seleccion se aplica en el acto (es solo pintar clases) y lo unico que
    // se posterga es reprogramar el audio, que es lo caro. Antes se retrasaba
    // TODO el toque DOUBLE_TAP_MS y se sentia lento. Si llega el segundo toque,
    // se deshace la seleccion del primero con el estado guardado en 'snap'.
    el.addEventListener('click', () => {
        if (dobleToque && dobleToque.idx === index) {
            clearTimeout(dobleToque.timer);
            restaurarSeleccion(dobleToque.snap);
            dobleToque = null;
            cycleMeasureState(index);
            return;
        }
        // Toque sobre otro compas: el anterior ya cuenta como simple, y no hace
        // falta reprogramar por el porque este toque lo va a hacer igual.
        if (dobleToque) { clearTimeout(dobleToque.timer); dobleToque = null; }

        const snap = snapSeleccion();
        handleTap(index);
        dobleToque = {
            idx: index,
            snap: snap,
            timer: setTimeout(() => { dobleToque = null; reprogramarSiSuena(); }, DOUBLE_TAP_MS),
        };
    });
}

/** Copia del estado de seleccion, para poder deshacer un toque simple. */
function snapSeleccion() { return { startIdx: startIdx, endIdx: endIdx, selPhase: selPhase }; }

function restaurarSeleccion(s) {
    startIdx = s.startIdx; endIdx = s.endIdx; selPhase = s.selPhase;
}

/**
 * Reprograma la reproduccion en curso. Es la parte cara (recorre todas las
 * notas del rango y las vuelve a agendar), por eso se llama una sola vez al
 * final y no en cada toque.
 */
function reprogramarSiSuena() {
    if (Tone.Transport.state !== 'started' || !playMode) return;
    const nueva = playMode === 'end' ? listaHastaElFinal() : listaSeleccion();
    playMeasures(nueva, posicionEquivalente(lastPlayed, posActual, nueva));
}

/**
 * Donde cae en "nueva" el compas que suena en "vieja": la misma vez que suena
 * (1a, 2a...) del mismo compas; si ya no esta, el primero que venga despues.
 */
function posicionEquivalente(vieja, pos, nueva) {
    if (!vieja || !vieja[pos]) return 0;
    const idx = vieja[pos].index;
    let vez = 0;
    for (let k = 0; k <= pos; k++) if (vieja[k].index === idx) vez++;
    let vistas = 0;
    for (let k = 0; k < nueva.length; k++) {
        if (nueva[k].index === idx && ++vistas === vez) return k;
    }
    const k = nueva.findIndex(m => m.index >= idx);
    return k < 0 ? 0 : k;
}

/**
 * Cicla el estado del compas: normal -> silenciado -> salteado -> normal.
 * Lo refleja al instante si algo esta sonando.
 */
function cycleMeasureState(idx) {
    const actual = measureStates.get(idx);
    const siguiente = ESTADOS[ESTADOS.indexOf(actual) + 1];  // undefined = vuelve a normal
    if (siguiente) measureStates.set(idx, siguiente);
    else measureStates.delete(idx);
    updateVisuals();

    // Las notas se programan por adelantado, asi que para que el cambio tenga
    // efecto sobre lo que ya esta sonando hay que reprogramar la reproduccion.
    reprogramarSiSuena();
}

// ======================================================================
// Render: imagen (si existe) y/o grilla
// ======================================================================
function renderPages(scoreData) {
    const wrapper = document.getElementById('score-wrapper');
    const pages = (scoreData.pages || []).filter(p => p.image);
    if (!pages.length) return 0;

    document.getElementById('score-viewport').style.display = 'block';
    wrapper.innerHTML = '';
    let placed = 0;

    pages.forEach(pageData => {
        const container = document.createElement('div');
        container.style.position = 'relative';
        container.style.marginBottom = '16px';

        const img = document.createElement('img');
        img.style.width = '100%';
        img.style.display = 'block';

        img.onload = () => {
            const vpW = pageData.viewport_width || img.naturalWidth;
            const vpH = pageData.viewport_height || img.naturalHeight;
            (pageData.boxes || []).forEach(bx => {
                const b = bx.bounding_box;
                if (!b) return;
                const d = document.createElement('div');
                d.className = 'measure-box';
                d.style.left   = (b.x / vpW * 100) + '%';
                d.style.top    = (b.y / vpH * 100) + '%';
                d.style.width  = (b.width / vpW * 100) + '%';
                d.style.height = (b.height / vpH * 100) + '%';
                d.title = 'Compas ' + bx.measure_index;
                register(bx.measure_index, logicalMap[bx.measure_index], d);
                container.appendChild(d);
            });
        };
        img.onerror = () => { note('No se pudo cargar la imagen de una pagina.'); };
        img.src = pageData.image;

        container.appendChild(img);
        wrapper.appendChild(container);

        placed += (pageData.boxes || []).length;
    });

    return placed;
}

function renderGrid(scoreData) {
    const grid = document.getElementById('grid');
    grid.style.display = 'flex';
    grid.innerHTML = '';
    (scoreData.measures || []).forEach(m => {
        const c = document.createElement('div');
        c.className = 'm-cell';
        c.innerText = m.measure_index;
        register(m.measure_index, m.logical_data, c);
        grid.appendChild(c);
    });
}

function note(txt) {
    const n = document.getElementById('fallback-note');
    n.style.display = 'block';
    n.innerText = txt;
}

// ======================================================================
// Selección por toques (sin mantener presionado)
// ======================================================================
function handleTap(idx) {
    if (selPhase === 0 || selPhase === 2) {
        startIdx = idx; endIdx = idx; selPhase = 1;
    } else {
        endIdx = idx;
        if (startIdx > endIdx) { const t = startIdx; startIdx = endIdx; endIdx = t; }
        selPhase = 2;
    }
    updateVisuals();
    // El audio NO se reprograma aca: lo hace reprogramarSiSuena() cuando se
    // confirma que el toque era simple (ver register).
}

function updateVisuals() {
    // UNA sola pasada por el DOM. Antes eran tres (clearClasses + anulados +
    // seleccion), o sea el triple de operaciones sobre cada elemento en cada
    // toque: con 106 compases y dos elementos por compas eso son cientos de
    // cambios de clase por toque, y se notaba en el telefono.
    allMeasures.forEach(m => {
        const estado = measureStates.get(m.index);
        let sel = '';
        if (startIdx !== null) {
            if (m.index === startIdx) sel = 'sel-start';
            else if (m.index > startIdx && m.index < endIdx) sel = 'in-range';
            else if (m.index === endIdx && endIdx !== startIdx) sel = 'sel-end';
        }
        m.els.forEach(e => {
            const c = e.classList;
            c.toggle('sel-start', sel === 'sel-start');
            c.toggle('in-range', sel === 'in-range');
            c.toggle('sel-end', sel === 'sel-end');
            c.toggle('muted', estado === 'muted');
            c.toggle('skipped', estado === 'skipped');
            c.toggle('ottava', ottava.has(m.index));
            c.toggle('ottava-parcial', !ottava.has(m.index) && tieneCorreccion(m.index));
            c.remove('active-play');
        });
    });
    actualizarBoton8va();
    dibujarEditorOctava();
    if (startIdx === null) return;
    document.getElementById('ui-range').innerText =
        (startIdx === endIdx) ? ('M' + startIdx) : ('M' + startIdx + ' → M' + endIdx);
    const sd = allMeasures.find(m => m.index === startIdx)?.data;
    const notes = sd?.notes_preview || [];
    document.getElementById('ui-notes').innerText = notes.length ? notes.join(' - ') : 'Silencio';
}

// ======================================================================
// Audio
// ======================================================================
const btnPlay = document.getElementById('btn-play');
const btnPlayEnd = document.getElementById('btn-play-end');
const btnLoop = document.getElementById('btn-loop');
const bpmSlider = document.getElementById('bpm');
const bpmNum = document.getElementById('bpm-num');

// ---------------------------------------------------------------------
// Instrumentos disponibles.
// "sampler": muestras de audio reales (requieren descarga por internet la
//   primera vez que se elige ese instrumento; el navegador las cachea
//   despues). "synth": sintetizado en el momento por Tone.js, sin ningun
//   archivo que descargar, asi que funciona incluso sin conexion.
//
// Las muestras no-piano vienen de tonejs-instruments (nbrosowsky, samples
// libres en GitHub Pages). No incluyen un piano "distinto" ni clave/
// harpsichord real: esa libreria no los tiene, asi que no se ofrecen (mejor
// no ofrecer una opcion que en realidad no suena a lo que dice).
// ---------------------------------------------------------------------
const INSTRUMENTS = {
    piano: {
        label: "🎹 Piano",
        type: "sampler",
        baseUrl: "https://tonejs.github.io/audio/salamander/",
        urls: {
            "A0":"A0.mp3","C1":"C1.mp3","D#1":"Ds1.mp3","F#1":"Fs1.mp3","A1":"A1.mp3",
            "C2":"C2.mp3","D#2":"Ds2.mp3","F#2":"Fs2.mp3","A2":"A2.mp3",
            "C3":"C3.mp3","D#3":"Ds3.mp3","F#3":"Fs3.mp3","A3":"A3.mp3",
            "C4":"C4.mp3","D#4":"Ds4.mp3","F#4":"Fs4.mp3","A4":"A4.mp3",
            "C5":"C5.mp3","D#5":"Ds5.mp3","F#5":"Fs5.mp3","A5":"A5.mp3",
            "C6":"C6.mp3","D#6":"Ds6.mp3","F#6":"Fs6.mp3","A6":"A6.mp3",
            "C7":"C7.mp3","D#7":"Ds7.mp3","F#7":"Fs7.mp3","A7":"A7.mp3","C8":"C8.mp3"
        }
    },
    guitar_acoustic: {
        label: "🎸 Guitarra acústica",
        type: "sampler",
        baseUrl: "https://nbrosowsky.github.io/tonejs-instruments/samples/guitar-acoustic/",
        urls: {
            "D#2":"Ds2.mp3","F#2":"Fs2.mp3","A2":"A2.mp3",
            "C3":"C3.mp3","D#3":"Ds3.mp3","F#3":"Fs3.mp3","A3":"A3.mp3",
            "C4":"C4.mp3","D#4":"Ds4.mp3","F#4":"Fs4.mp3","A4":"A4.mp3","C5":"C5.mp3"
        }
    },
    guitar_electric: {
        label: "🎸 Guitarra eléctrica",
        type: "sampler",
        baseUrl: "https://nbrosowsky.github.io/tonejs-instruments/samples/guitar-electric/",
        urls: {
            "F#2":"Fs2.mp3","A2":"A2.mp3",
            "C3":"C3.mp3","D#3":"Ds3.mp3","F#3":"Fs3.mp3","A3":"A3.mp3",
            "C4":"C4.mp3","D#4":"Ds4.mp3","F#4":"Fs4.mp3","A4":"A4.mp3",
            "C5":"C5.mp3","D#5":"Ds5.mp3","F#5":"Fs5.mp3","A5":"A5.mp3","C6":"C6.mp3"
        }
    },
    bass_electric: {
        label: "🎸 Bajo eléctrico",
        type: "sampler",
        baseUrl: "https://nbrosowsky.github.io/tonejs-instruments/samples/bass-electric/",
        urls: {
            "C#1":"Cs1.mp3","E1":"E1.mp3","G1":"G1.mp3","A#1":"As1.mp3",
            "C#2":"Cs2.mp3","E2":"E2.mp3","G2":"G2.mp3","A#2":"As2.mp3",
            "C#3":"Cs3.mp3","E3":"E3.mp3","G3":"G3.mp3","A#3":"As3.mp3",
            "C#4":"Cs4.mp3","E4":"E4.mp3","G4":"G4.mp3","A#4":"As4.mp3","C#5":"Cs5.mp3"
        }
    },
    organ: {
        label: "🎺 Órgano",
        type: "sampler",
        baseUrl: "https://nbrosowsky.github.io/tonejs-instruments/samples/organ/",
        urls: {
            "C1":"C1.mp3","D#1":"Ds1.mp3","F#1":"Fs1.mp3","A1":"A1.mp3",
            "C2":"C2.mp3","D#2":"Ds2.mp3","F#2":"Fs2.mp3","A2":"A2.mp3",
            "C3":"C3.mp3","D#3":"Ds3.mp3","F#3":"Fs3.mp3","A3":"A3.mp3",
            "C4":"C4.mp3","D#4":"Ds4.mp3","F#4":"Fs4.mp3","A4":"A4.mp3",
            "C5":"C5.mp3","D#5":"Ds5.mp3","F#5":"Fs5.mp3","A5":"A5.mp3","C6":"C6.mp3"
        }
    },
    synth: {
        label: "🎛️ Sintetizador",
        type: "synth"
    }
};
const DEFAULT_INSTRUMENT = "piano";

let synth = null;              // instrumento activo (Tone.Sampler o Tone.PolySynth)
let instrumentReady = false;   // false mientras se cargan las muestras del instrumento activo
let currentInstrumentKey = null;

const instrumentSelect = document.getElementById('instrument-select');
const instrumentStatus = document.getElementById('instrument-status');

Object.keys(INSTRUMENTS).forEach(key => {
    const opt = document.createElement('option');
    opt.value = key;
    opt.innerText = INSTRUMENTS[key].label;
    instrumentSelect.appendChild(opt);
});

function setPlayButtonsEnabled(enabled) {
    btnPlay.disabled = !enabled;
    btnPlayEnd.disabled = !enabled;
}

function loadInstrument(key) {
    const cfg = INSTRUMENTS[key] || INSTRUMENTS[DEFAULT_INSTRUMENT];
    currentInstrumentKey = key;
    instrumentSelect.value = key;

    // Si habia algo sonando con el instrumento anterior, lo cortamos: las
    // notas ya programadas quedaron atadas a la variable `synth` y sonarian
    // con el instrumento nuevo (o con uno todavia sin cargar) si las
    // dejamos seguir.
    try { Tone.Transport.stop(); Tone.Transport.cancel(); } catch (e) {}
    allMeasures.forEach(m => m.els.forEach(e => e.classList.remove('active-play')));
    playMode = null;

    if (synth) { try { synth.dispose(); } catch (e) {} }

    instrumentReady = false;
    setPlayButtonsEnabled(false);
    instrumentStatus.innerText = (cfg.type === 'sampler') ? 'Cargando sonido…' : '';

    if (cfg.type === 'synth') {
        synth = new Tone.PolySynth(Tone.Synth, {
            maxPolyphony: 64,
            envelope: { attack: 0.005, decay: 0.25, sustain: 0.35, release: 1 }
        }).toDestination();
        instrumentReady = true;
        setPlayButtonsEnabled(true);
        return;
    }

    synth = new Tone.Sampler({
        urls: cfg.urls,
        release: 1,
        baseUrl: cfg.baseUrl
    }).toDestination();
    synth.maxPolyphony = 64;

    Tone.loaded().then(() => {
        // El usuario pudo haber cambiado de instrumento mientras esto cargaba.
        if (currentInstrumentKey !== key) return;
        instrumentReady = true;
        instrumentStatus.innerText = '';
        setPlayButtonsEnabled(true);
    });
}

instrumentSelect.addEventListener('change', (e) => {
    const key = e.target.value;
    try { localStorage.setItem('omr_instrument', key); } catch (e) {}
    loadInstrument(key);
});

let storedInstrument = DEFAULT_INSTRUMENT;
try {
    const saved = localStorage.getItem('omr_instrument');
    if (saved && INSTRUMENTS[saved]) storedInstrument = saved;
} catch (e) {}
loadInstrument(storedInstrument);

// --- BPM: slider + campo numérico sincronizados ---
function setBpm(v) {
    v = Math.max(30, Math.min(240, parseInt(v, 10) || 100));
    bpmSlider.value = v;
    bpmNum.value = v;
    Tone.Transport.bpm.value = v;
    // Si está sonando, re-programamos para que el cambio se aplique al toque.
    if (lastPlayed && Tone.Transport.state === 'started') playMeasures(lastPlayed, posActual);
}
bpmSlider.addEventListener('input', e => setBpm(e.target.value));
bpmNum.addEventListener('change', e => setBpm(e.target.value));
bpmNum.addEventListener('focus', e => e.target.select());

// --- Loop on/off ---
btnLoop.addEventListener('click', () => {
    loopEnabled = !loopEnabled;
    btnLoop.innerText = loopEnabled ? "🔁 Loop: ON" : "🔁 Loop: OFF";
    btnLoop.classList.toggle('toggle-off', !loopEnabled);
    Tone.Transport.loop = loopEnabled;
});

// --- 8va ---
const btn8va = document.getElementById('btn-8va');
const octavaRow = document.getElementById('octava-row');

/** true si TODOS los compases seleccionados tienen 8va. */
function seleccionEn8va() {
    if (startIdx === null) return false;
    for (let i = startIdx; i <= endIdx; i++) if (!ottava.has(i)) return false;
    return true;
}

function unSoloCompas() { return startIdx !== null && startIdx === endIdx; }

function actualizarBoton8va() {
    const on = editorOctava || seleccionEn8va();
    btn8va.classList.toggle('toggle-on', on);
    btn8va.classList.toggle('toggle-off', !on);
}

function guardar8va() {
    if (!ottavaKey) return;
    try {
        localStorage.setItem(ottavaKey, JSON.stringify([...ottava]));
        localStorage.setItem(octNotaKey, JSON.stringify([...octNota]));
    } catch (e) {}
}

function cargar8va(doc) {
    ottavaKey = 'ottava:' + (doc || '');
    octNotaKey = 'ottava-notas:' + (doc || '');
    try {
        const v = JSON.parse(localStorage.getItem(ottavaKey) || '[]');
        v.forEach(i => ottava.add(i));
        const w = JSON.parse(localStorage.getItem(octNotaKey) || '[]');
        w.forEach(([k, d]) => octNota.set(k, d));
    } catch (e) {}
}

// Varios compases: si toda la seleccion ya tiene 8va se la quita; si no, se la
// pone a toda. Un solo compas: abre/cierra la correccion nota por nota.
btn8va.addEventListener('click', () => {
    if (startIdx === null) { note('Selecciona primero los compases que van con 8va.'); return; }
    if (unSoloCompas()) {
        editorOctava = !editorOctava;
        updateVisuals();
        return;
    }
    editorOctava = false;
    const quitar = seleccionEn8va();
    for (let i = startIdx; i <= endIdx; i++) {
        if (quitar) ottava.delete(i); else ottava.add(i);
        borrarCorrecciones(i);
    }
    guardar8va();
    updateVisuals();
    reprogramarSiSuena();
});

// ---------- Columnas del pentagrama de arriba ----------
// Una "columna" = las notas que suenan juntas (un acorde) o un adorno. Su clave
// no depende del orden en el archivo, asi una correccion guardada sigue
// apuntando a la misma nota mientras no se reprocese la partitura.
function claveColumna(n) {
    if (n.grace_group !== undefined)
        return 'g' + n.grace_group + '.' + n.grace_pos;
    return 't' + Number(n.time_quarters).toFixed(3);
}

function columnasArriba(m) {
    if (m._cols) return m._cols;
    const porClave = new Map();
    (m.data.notes_detail || []).forEach(n => {
        if (n.pitch === 'rest' || (n.staff && n.staff !== '1')) return;
        const k = claveColumna(n);
        if (!porClave.has(k)) porClave.set(k, { clave: k, notas: [], t: n.time_quarters,
            adorno: n.grace_group !== undefined, pos: n.grace_pos || 0 });
        porClave.get(k).notas.push(n);
    });
    // En orden de tiempo; los adornos antes de su nota principal (el mas
    // lejano primero).
    const lista = [...porClave.values()].sort((a, b) =>
        (a.t - b.t) || ((b.adorno ? 1 : 0) - (a.adorno ? 1 : 0)) || (b.pos - a.pos));
    m._cols = lista;
    return lista;
}

function tieneCorreccion(idx) {
    const pre = idx + '|';
    for (const k of octNota.keys()) if (k.startsWith(pre)) return true;
    return false;
}

function borrarCorrecciones(idx) {
    const pre = idx + '|';
    for (const k of [...octNota.keys()]) if (k.startsWith(pre)) octNota.delete(k);
}

/** Octavas a sumar a una nota: la correccion de su columna o la del compas. */
function desplazamiento(n, idx) {
    if (n.staff && n.staff !== '1') return 0;
    const k = idx + '|' + claveColumna(n);
    if (octNota.has(k)) return octNota.get(k);
    return ottava.has(idx) ? 1 : 0;
}

function transportar(pitch, oct) {
    if (!oct) return pitch;
    return pitch.replace(/(-?\d+)$/, d => String(parseInt(d, 10) + oct));
}

/** "Bb5" -> "Bb6" segun la marca 8va (compas entero o nota por nota). */
function conOctava(pitch, n, idx) {
    return transportar(pitch, desplazamiento(n, idx));
}

const SEMI = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };
function midiDe(p) {
    const r = /^([A-G])(#|b)?(-?\d+)$/.exec(p);
    if (!r) return 0;
    return SEMI[r[1]] + (r[2] === '#' ? 1 : r[2] === 'b' ? -1 : 0) + 12 * (parseInt(r[3], 10) + 1);
}
function bonito(p) { return p.replace(/^([A-G])b/, '$1♭').replace('#', '♯'); }

// ---------- Fila de correccion nota por nota ----------
// Cada boton es una columna y muestra como SUENA. Tocarlo cicla:
// normal -> 8va arriba (violeta) -> 8va abajo (azul) -> normal, y la toca para
// escuchar el cambio.
function dibujarEditorOctava() {
    if (editorOctava && !unSoloCompas()) editorOctava = false;
    octavaRow.classList.toggle('visible', editorOctava);
    actualizarBoton8va();
    if (!editorOctava) return;

    const idx = startIdx;
    const m = allMeasures.find(x => x.index === idx);
    document.getElementById('oct-label').innerText = '8va M' + idx;
    const todo = document.getElementById('oct-todo');
    todo.classList.toggle('up', ottava.has(idx) && !tieneCorreccion(idx));

    const cont = document.getElementById('oct-notas');
    cont.innerHTML = '';
    const cols = m ? columnasArriba(m) : [];
    if (!cols.length) { cont.innerText = '(sin notas arriba)'; return; }
    cols.forEach(col => {
        const off = desplazamiento(col.notas[0], idx);
        const alto = col.notas.reduce((a, n) => midiDe(n.pitch) > midiDe(a.pitch) ? n : a);
        const b = document.createElement('button');
        b.className = 'oct-chip' + (off > 0 ? ' up' : off < 0 ? ' down' : '');
        b.innerText = (col.adorno ? '♪' : '') + bonito(transportar(alto.pitch, off)) +
            (col.notas.length > 1 ? '+' + (col.notas.length - 1) : '') +
            (off > 0 ? ' ↑' : off < 0 ? ' ↓' : '');
        b.addEventListener('click', () => cambiarColumna(idx, col));
        cont.appendChild(b);
    });
}

async function cambiarColumna(idx, col) {
    const actual = desplazamiento(col.notas[0], idx);
    const nuevo = actual === 0 ? 1 : actual === 1 ? -1 : 0;
    const k = idx + '|' + col.clave;
    if (nuevo === (ottava.has(idx) ? 1 : 0)) octNota.delete(k); else octNota.set(k, nuevo);
    guardar8va();
    updateVisuals();
    reprogramarSiSuena();
    // Se escucha como queda (si el instrumento ya esta cargado).
    try {
        await Tone.start();
        if (synth && Tone.Transport.state !== 'started')
            synth.triggerAttackRelease(col.notas.map(n => transportar(n.pitch, nuevo)), 0.4);
    } catch (e) {}
}

// "Todo": el compas entero con 8va (o sin), borrando las correcciones por nota.
document.getElementById('oct-todo').addEventListener('click', () => {
    if (!unSoloCompas()) return;
    const idx = startIdx;
    const poner = !(ottava.has(idx) && !tieneCorreccion(idx));
    borrarCorrecciones(idx);
    if (poner) ottava.add(idx); else ottava.delete(idx);
    guardar8va();
    updateVisuals();
    reprogramarSiSuena();
});

function measuresBetween(a, b) {
    return allMeasures
        .filter(m => m.index >= a && m.index <= b)
        .sort((x, y) => x.index - y.index);
}

// ---------- Adornos (notas de adorno / grace notes) ----------
// En la partitura los adornos no ocupan tiempo (el compas cierra sin ellos),
// pero hay que sacarlo de algun lado para que se escuchen. Criterio unificado,
// basado en la practica habitual (tratados clasicos, MuseScore y Dorico):
//
//  Notacion                          | Donde suena     | Cuanto dura
//  ----------------------------------+-----------------+---------------------------------
//  1 adorno sin tachar, corchea o    | siempre en el   | la mitad de la principal (2/3
//  mas largo (apoyatura larga)       | tiempo          | si la principal tiene puntillo)
//  1 adorno sin tachar, semicorchea  | segun "Adornos" | la duracion elegida
//  o mas corto                       |                 | (Normales = 100 ms)
//  grupo de 2 o mas adornos          | segun "Adornos" | 85 % de esa duracion, cada uno
//  adorno tachado (acciaccatura)     | segun "Adornos" | 60 % de esa duracion
//
//  - "Sobre el tiempo": los adornos arrancan en el tiempo, uno detras de otro, y
//    la nota principal (con su acorde) entra despues y termina donde terminaba:
//    el compas no cambia y la otra mano sigue intacta.
//  - "Antes del tiempo": los adornos se adelantan (le quitan ese instante al
//    final de lo anterior) y la principal queda en el tiempo, entera.
//  - Los adornos cortos se miden en SEGUNDOS, no en figuras, para que se oigan
//    igual a cualquier BPM; nunca se llevan mas de la mitad de la principal.
//  - homr hoy no distingue el adorno tachado; si el XML lo trae, se respeta.
const GRACE_MODES = {
    on:     "Sobre el tiempo",
    before: "Antes del tiempo",
    off:    "No tocar",
};
const GRACE_LENGTHS = { 70: "Cortos", 100: "Normales", 140: "Largos" };
let graceMode = 'on';
let graceMs = 100;

// Devuelve un Map nota -> {start, dur} (segundos, relativos al compas) para los
// adornos y sus notas principales; null = no tocar esa nota.
function graceTimings(nd, spq) {
    const out = new Map();
    const groups = {};
    const grp = id => (groups[id] = groups[id] || { graces: [], principals: [] });
    nd.forEach(n => {
        if (n.grace_group) grp(n.grace_group).graces.push(n);
        else if (n.principal_of) grp(n.principal_of).principals.push(n);
    });
    const base = graceMs / 1000;
    for (const id in groups) {
        const g = groups[id];
        if (!g.graces.length) continue;
        if (graceMode === 'off') { g.graces.forEach(n => out.set(n, null)); continue; }

        const count = g.graces[0].grace_count || 1;
        const P = g.principals[0];
        const pStart = (P ? P.time_quarters : g.graces[0].time_quarters) * spq;
        const pDur = P ? P.dur_quarters * spq : 0;
        const slash = g.graces.some(n => n.grace_slash);

        // Apoyatura larga: siempre en el tiempo, se lleva 1/2 (o 2/3) de la principal.
        if (count === 1 && !slash && (g.graces[0].grace_type_q || 0) >= 0.5 && pDur > 0) {
            const d = pDur * (P.principal_dots > 0 ? 2 / 3 : 1 / 2);
            g.graces.forEach(n => out.set(n, { start: pStart, dur: d }));
            g.principals.forEach(n => out.set(n, {
                start: pStart + d, dur: Math.max(n.dur_quarters * spq - d, 0.02) }));
            continue;
        }

        let step = slash ? base * 0.6 : (count === 1 ? base : base * 0.85);
        if (pDur > 0 && step * count > pDur / 2) step = pDur / 2 / count;
        const sound = step * 1.3;   // un poco de legato para que no suenen secos

        if (graceMode === 'before' || pDur <= 0) {
            g.graces.forEach(n => out.set(n, {
                start: pStart - n.grace_pos * step, dur: sound }));
        } else {
            const total = step * count;
            g.graces.forEach(n => out.set(n, {
                start: pStart + (count - n.grace_pos) * step, dur: sound }));
            g.principals.forEach(n => out.set(n, {
                start: pStart + total, dur: Math.max(n.dur_quarters * spq - total, 0.02) }));
        }
    }
    return out;
}

const graceModeSelect = document.getElementById('grace-mode');
const graceLenSelect = document.getElementById('grace-len');
Object.keys(GRACE_MODES).forEach(k => {
    const o = document.createElement('option'); o.value = k; o.innerText = GRACE_MODES[k];
    graceModeSelect.appendChild(o);
});
Object.keys(GRACE_LENGTHS).forEach(k => {
    const o = document.createElement('option'); o.value = k; o.innerText = GRACE_LENGTHS[k];
    graceLenSelect.appendChild(o);
});
try {
    const m = localStorage.getItem('omr_grace_mode');
    if (m && GRACE_MODES[m]) graceMode = m;
    const l = parseInt(localStorage.getItem('omr_grace_ms'), 10);
    if (GRACE_LENGTHS[l]) graceMs = l;
} catch (e) {}
graceModeSelect.value = graceMode;
graceLenSelect.value = String(graceMs);
graceLenSelect.disabled = graceMode === 'off';

function onGraceChange() {
    graceMode = graceModeSelect.value;
    graceMs = parseInt(graceLenSelect.value, 10) || 100;
    graceLenSelect.disabled = graceMode === 'off';
    try {
        localStorage.setItem('omr_grace_mode', graceMode);
        localStorage.setItem('omr_grace_ms', String(graceMs));
    } catch (e) {}
    // Igual que con el BPM: si esta sonando, se re-programa para oir el cambio.
    if (lastPlayed && Tone.Transport.state === 'started') playMeasures(lastPlayed, posActual);
}
graceModeSelect.addEventListener('change', onGraceChange);
graceLenSelect.addEventListener('change', onGraceChange);

/**
 * Toca la lista de compases. "desde" = posicion en la lista donde arrancar: al
 * cambiar la velocidad (u otra opcion) mientras suena se re-programa todo pero
 * se retoma desde el compas que estaba sonando, no desde el principio. El loop
 * sigue abarcando la lista entera.
 */
async function playMeasures(list, desde = 0) {
    if (!list.length) return;
    lastPlayed = list;
    if (desde < 0 || desde >= list.length) desde = 0;
    posActual = desde;
    const inicios = [];   // segundo (del Transport) donde empieza cada compas

    await Tone.start();
    Tone.Transport.stop();
    Tone.Transport.cancel();
    Tone.Transport.position = 0;

    const secPerQuarter = 60 / Tone.Transport.bpm.value;

    // Tiempos de los adornos de cada compas (ver graceTimings, mas arriba).
    const timings = list.map(m => graceTimings(m.data.notes_detail || [], secPerQuarter));

    // Si el primer compas reproducido empieza con adornos tocados ANTES del
    // tiempo, no hay compas anterior donde ponerlos: se agrega una pequena
    // entrada para que no se pierdan.
    let leadIn = 0;
    if (timings.length) {
        timings[0].forEach(t => { if (t && -t.start > leadIn) leadIn = -t.start; });
    }
    let timeOffset = leadIn;

    list.forEach((measure, mi) => {
        const nd = measure.data.notes_detail || [];
        const timing = timings[mi];
        inicios[mi] = timeOffset;

        Tone.Transport.schedule((time) => {
            posActual = mi;
            Tone.Draw.schedule(() => {
                allMeasures.forEach(m => m.els.forEach(e => e.classList.remove('active-play')));
                measure.els.forEach(e => e.classList.add('active-play'));
            }, time);
        }, timeOffset);

        const estado = measureStates.get(measure.index);

        // Salteado: se sale ANTES de programar nada y antes de sumar su
        // duracion, asi el compas siguiente arranca de inmediato. Es la
        // diferencia con 'muted', que si suma su tiempo mas abajo.
        if (estado === 'skipped') return;

        // Silenciado: se saltean las notas pero NO el tiempo, asi el resto de la
        // pieza sigue cayendo donde corresponde y el compas queda como un silencio.
        const silenciado = estado === 'muted';

        const groups = {};
        nd.forEach(n => {
            if (!silenciado && n.pitch !== "rest" && !n.tie_stop) {
                let start = n.time_quarters * secPerQuarter;
                let dur = n.dur_quarters * secPerQuarter;
                if (timing.has(n)) {
                    const t = timing.get(n);
                    if (!t) return;            // adorno con "No tocar"
                    start = t.start;
                    dur = t.dur;
                }
                const key = start.toFixed(4);
                if (!groups[key]) groups[key] = { start, pitches: [], durs: [] };
                groups[key].pitches.push(conOctava(n.pitch, n, measure.index));
                groups[key].durs.push(dur);
            }
        });

        for (const key in groups) {
            const g = groups[key];
            Tone.Transport.schedule((time) => {
                for (let k = 0; k < g.pitches.length; k++)
                    synth.triggerAttackRelease(g.pitches[k], g.durs[k], time);
            }, timeOffset + g.start);
        }

        let mdur = measure.data.measure_duration_quarters;
        if (!mdur || mdur <= 0) {
            mdur = 0;
            nd.forEach(n => { const e = n.time_quarters + n.dur_quarters; if (e > mdur) mdur = e; });
            if (mdur <= 0) mdur = 2;
        }
        timeOffset += mdur * secPerQuarter;
    });

    // Si TODO lo seleccionado quedo salteado no hay nada que reproducir. Hay que
    // cortar aca: con loopEnd = 0 y el loop activo, el Transport quedaria
    // girando en vacio a toda velocidad.
    if (timeOffset <= leadIn) return;

    // Loop infinito de lo seleccionado, o una sola vez.
    Tone.Transport.loopStart = 0;
    Tone.Transport.loopEnd = timeOffset;
    Tone.Transport.loop = loopEnabled;

    if (!loopEnabled) {
        Tone.Transport.scheduleOnce((time) => {
            Tone.Draw.schedule(() => {
                Tone.Transport.stop();
                allMeasures.forEach(m => m.els.forEach(e => e.classList.remove('active-play')));
            }, time);
        }, timeOffset + 0.05);
    }

    // Retomar: un poco antes del compas, por si tiene adornos antes del tiempo
    const offset = desde > 0 ? Math.max(0, inicios[desde] - 0.02) : 0;
    Tone.Transport.start(undefined, offset);
}

// playSelection/playToEnd son las mismas acciones de los botones "Selección" y
// "Hasta el final", pero como funciones con nombre: asi handleTap() (arriba)
// puede llamarlas para continuar la reproduccion cuando se toca OTRO compas
// mientras algo esta sonando, sin tener que volver a tocar el boton.
//
// Si no hay ningun compas seleccionado (startIdx === null), reproducen la
// pieza completa desde el principio en vez de no hacer nada.
function todosLosCompases() {
    const first = Math.min(...allMeasures.map(m => m.index));
    const last = Math.max(...allMeasures.map(m => m.index));
    return measuresBetween(first, last);
}

/** Lo seleccionado (o la obra entera si no hay seleccion). */
function listaSeleccion() {
    const todo = todosLosCompases();
    if (!repeticiones) return startIdx === null ? todo : measuresBetween(startIdx, endIdx);
    if (startIdx === null) return ordenConRepeticiones(todo);
    const a = todo.findIndex(m => m.index >= startIdx);
    let b = todo.length - 1;
    while (b > 0 && todo[b].index > endIdx) b--;
    return ordenConRepeticiones(todo, a, b);
}

/** Desde lo seleccionado hasta el final, siguiendo la musica. */
function listaHastaElFinal() {
    let lista = todosLosCompases();
    if (repeticiones) lista = ordenConRepeticiones(lista);
    if (startIdx !== null) {
        // Desde la PRIMERA vez que suena el compas elegido
        const desde = lista.findIndex(m => m.index >= startIdx);
        lista = lista.slice(Math.max(0, desde));
    }
    return lista;
}

function playSelection() {
    playMode = 'sel';
    playMeasures(listaSeleccion());
}

function playToEnd() {
    playMode = 'end';
    playMeasures(listaHastaElFinal());
}

// ---------- Repeticiones ----------
// Siguen las barras de repeticion y las casillas 1a/2a que reconocio homr:
//  - "Hasta el final": desde la primera vez que suena el compas elegido.
//  - Una seleccion: repite solo las secciones que estan ENTERAS adentro (desde
//    el compas al que vuelve el :|). Ej. Para Elisa: M1-M15 repite M1-M9;
//    M2-M15 no incluye M1, asi que suena todo derecho (M9 y M10 incluidos).
let repeticiones = true;
try { repeticiones = localStorage.getItem('repeticiones') !== 'off'; } catch (e) {}
const btnRep = document.getElementById('btn-rep');

function actualizarBotonRep() {
    btnRep.innerText = repeticiones ? '🔂 Rep: ON' : '🔂 Rep: OFF';
    btnRep.classList.toggle('toggle-off', !repeticiones);
}

btnRep.addEventListener('click', () => {
    repeticiones = !repeticiones;
    try { localStorage.setItem('repeticiones', repeticiones ? 'on' : 'off'); } catch (e) {}
    actualizarBotonRep();
    reprogramarSiSuena();
});

/**
 * Orden real de los compases. Cada compas puede traer (player_data_builder):
 *   repeat_start (|:)  repeat_end (:|, cuantas veces se toca)
 *   ending ([1] / [2]: casilla de esa vuelta)  ending_stop (fin de la casilla)
 * Ej. Para Elisa: M1..M9(1a) M1..M8 M10(2a) M11.. — la casilla 1a se saltea en
 * la segunda vuelta.
 */
function ordenConRepeticiones(lista, a = 0, b = lista.length - 1) {
    // 1) A donde vuelve cada :| (recorriendo la obra entera, sin saltar)
    const destino = new Map();
    let ini = 0;
    for (let i = 0; i < lista.length; i++) {
        const d = lista[i].data || {};
        if (d.repeat_start) ini = i;
        if (d.repeat_end) { destino.set(i, ini); ini = i + 1; }
        else if (d.ending_stop) ini = i + 1;
    }

    // 2) Recorrido dentro de [a, b]
    const orden = [];
    const vecesTocado = new Map();   // indice del :| -> vueltas ya hechas
    let vuelta = 1;        // vuelta actual de la seccion repetida
    let derecho = false;   // seccion cortada por la seleccion: todo derecho
    let volviendo = false; // recien saltamos atras: no reiniciar la vuelta
    const limite = lista.length * 4;   // por si las marcas vienen incoherentes
    for (let i = a; i <= b && orden.length < limite;) {
        const d = lista[i].data || {};
        if (d.repeat_start && !volviendo) { vuelta = 1; derecho = false; }
        volviendo = false;
        if (d.ending && !derecho && !d.ending.includes(vuelta)) { i++; continue; }
        orden.push(lista[i]);
        if (d.repeat_end && !derecho) {
            const hechas = (vecesTocado.get(i) || 0) + 1;
            const vuelveA = destino.get(i);
            if (vuelveA < a) {
                // El comienzo de la seccion quedo afuera de la seleccion
                derecho = true;
                i++;
                continue;
            }
            if (hechas < d.repeat_end) {
                vecesTocado.set(i, hechas);
                vuelta++;
                i = vuelveA;
                volviendo = true;
                continue;
            }
        }
        if ((d.repeat_end && !derecho) || (d.ending_stop && !d.repeat_end)) {
            vuelta = 1;        // termino la seccion
            derecho = false;
        }
        i++;
    }
    return orden;
}

btnPlay.addEventListener('click', playSelection);
btnPlayEnd.addEventListener('click', playToEnd);

document.getElementById('btn-stop').addEventListener('click', () => {
    playMode = null;
    Tone.Transport.stop();
    Tone.Transport.loop = false;
    allMeasures.forEach(m => m.els.forEach(e => e.classList.remove('active-play')));
});

// El botón Cerrar marca el título; Python lee webview.getTitle() y saca el WebView.
document.getElementById('btn-close').addEventListener('click', () => {
    try { Tone.Transport.stop(); } catch (e) {}
    document.title = "__CLOSE__";
});

// Ocultar/mostrar controles: deja limpia solo la partitura para leerla mejor.
document.getElementById('btn-toggle-ui').addEventListener('click', (e) => {
    const hidden = document.body.classList.toggle('ui-hidden');
    e.target.innerText = hidden ? '👁️' : '🙈';
});

// ======================================================================
// Zoom y paneo con los dedos sobre la partitura
// ======================================================================
const viewport = document.getElementById('score-viewport');
const content = document.getElementById('score-wrapper');
// El desplazamiento VERTICAL lo hace siempre el navegador (scroll nativo, con
// inercia), tambien con zoom: touch-action queda en pan-y todo el tiempo.
// Nosotros solo manejamos el pellizco y el paneo HORIZONTAL con zoom.
//
// Antes, con zoom, se pasaba a touch-action:none y se desplazaba en ambos ejes
// a mano con panY: no tenia inercia, panY no tenia limite inferior (la
// partitura se podia "perder" hacia arriba) y el alto del viewport se achicaba
// al panear, asi que el scroll de la pagina saltaba.
let zoom = 1, panX = 0;
let pinchStartDist = 0, pinchStartZoom = 1;
let panStart = null, touchStart = null, movedWhileTouching = false;
// Cuanto se tiene que mover el dedo para que deje de ser un TOQUE. Antes
// cualquier touchmove contaba como paneo, y un dedo real casi siempre se mueve
// un par de pixeles al tocar: con zoom, el toque sobre el compas se descartaba
// (el compas "no respondia").
const TAP_SLOP_PX = 12;

function applyTransform() {
    content.style.transform = 'translate(' + panX + 'px,0) scale(' + zoom + ')';
    // El alto del viewport acompania el zoom para que no queden huecos ni cortes.
    if (content.firstChild) {
        viewport.style.height = (zoom > 1) ? (content.offsetHeight * zoom) + 'px' : '';
    }
}

function setZoom(z, cx, cy) {
    const prev = zoom;
    zoom = Math.max(1, Math.min(6, z));
    let dy = 0;
    // Zoom centrado en el punto tocado
    if (cx !== undefined) {
        const rect = viewport.getBoundingClientRect();
        const px = cx - rect.left, py = cy - rect.top;
        panX = px - (px - panX) * (zoom / prev);
        // En vertical el punto se mantiene bajo los dedos con el scroll nativo.
        dy = py * (zoom / prev - 1);
    }
    if (zoom === 1) panX = 0;
    clampPan();
    applyTransform();
    if (dy) window.scrollBy(0, dy);
}

function clampPan() {
    if (zoom <= 1) { panX = 0; return; }
    const w = viewport.clientWidth;
    const minX = w - content.offsetWidth * zoom;
    if (panX > 0) panX = 0;
    if (panX < minX) panX = minX;
}

function dist(t1, t2) {
    const dx = t1.clientX - t2.clientX, dy = t1.clientY - t2.clientY;
    return Math.sqrt(dx * dx + dy * dy);
}

viewport.addEventListener('touchstart', (e) => {
    movedWhileTouching = false;
    touchStart = { x: e.touches[0].clientX, y: e.touches[0].clientY };
    if (e.touches.length === 2) {
        pinchStartDist = dist(e.touches[0], e.touches[1]);
        pinchStartZoom = zoom;
        panStart = null;
        movedWhileTouching = true;   // un pellizco nunca es un toque de compas
        e.preventDefault();
    } else if (e.touches.length === 1 && zoom > 1) {
        panStart = { x: e.touches[0].clientX - panX };
    }
}, { passive: false });

viewport.addEventListener('touchmove', (e) => {
    if (e.touches.length === 2 && pinchStartDist > 0) {
        const d = dist(e.touches[0], e.touches[1]);
        const cx = (e.touches[0].clientX + e.touches[1].clientX) / 2;
        const cy = (e.touches[0].clientY + e.touches[1].clientY) / 2;
        setZoom(pinchStartZoom * (d / pinchStartDist), cx, cy);
        movedWhileTouching = true;
        e.preventDefault();
        return;
    }
    if (e.touches.length !== 1 || !touchStart) return;
    const t = e.touches[0];
    if (!movedWhileTouching &&
        Math.abs(t.clientX - touchStart.x) <= TAP_SLOP_PX &&
        Math.abs(t.clientY - touchStart.y) <= TAP_SLOP_PX) {
        return;   // todavia es un toque
    }
    movedWhileTouching = true;
    if (panStart && zoom > 1) {
        // Solo horizontal; el vertical lo sigue haciendo el navegador.
        panX = t.clientX - panStart.x;
        clampPan();
        applyTransform();
    }
}, { passive: false });

viewport.addEventListener('touchend', (e) => {
    if (e.touches.length === 0) {
        pinchStartDist = 0;
        panStart = null;
        touchStart = null;
    }
}, { passive: true });

// Si el dedo se movio (zoom/paneo) no queremos que cuente como toque de compas.
viewport.addEventListener('click', (e) => {
    if (movedWhileTouching) { e.stopPropagation(); movedWhileTouching = false; }
}, true);

// Al girar la pantalla cambia el ancho: se reajustan el limite del paneo y el alto.
window.addEventListener('resize', () => { clampPan(); applyTransform(); });

// Doble click/tap en una zona de la partitura SIN compas (el target no es una
// .measure-box) borra la seleccion actual.
viewport.addEventListener('dblclick', (e) => {
    if (e.target.closest && e.target.closest('.measure-box')) return;
    startIdx = null; endIdx = null; selPhase = 0;
    updateVisuals();
});

// ======================================================================
// Init
// ======================================================================
loadData().then(scoreData => {
    (scoreData.measures || []).forEach(m => { logicalMap[m.measure_index] = m.logical_data; });
    cargar8va(scoreData.document);
    actualizarBotonRep();

    const total = (scoreData.measures || []).length;
    const placed = renderPages(scoreData);   // dibuja las paginas que tengan imagen

    // Linea de diagnostico: cuantos compases detecto la imagen vs cuantos tiene el
    // MusicXML, y que version de la geometria genero las coordenadas. Sirve para
    // saber de un vistazo si hay que reprocesar la partitura.
    const d = scoreData.diag;
    if (d) {
        const el = document.createElement('div');
        el.id = 'diag-line';
        el.style.cssText = 'color:#777;font-size:.52em;margin:3px 0 0;';
        el.innerText = 'imagen: ' + d.detectados + ' · musicxml: ' + d.en_xml
                     + ' · sistemas: ' + (d.sistemas || '?')
                     + (d.huerfanos ? ' · huerfanos: ' + d.huerfanos : '')
                     + ' · ' + (d.modo || '?') + ' · ' + d.geom;
        document.getElementById('sticky').appendChild(el);
    }

    // Si no todos los compases quedaron ubicados sobre la imagen, mostramos ademas
    // la grilla para poder seleccionarlos igual. register() une ambos elementos
    // bajo el mismo compas, asi que el resaltado funciona en los dos lugares.
    if (placed < total) {
        renderGrid(scoreData);
        if (placed === 0 && !(scoreData.pages || []).some(p => p.image)) {
            note('Este archivo no tiene imagen de partitura guardada: usa las celdas.');
        } else if (placed === 0) {
            note('Se muestra la partitura, pero sin coordenadas de compases: usa las celdas.');
        } else {
            note('Algunos compases no tienen posicion en la imagen: usa las celdas para esos.');
        }
    }
}).catch(err => {
    document.getElementById('ui-notes').innerText = '❌ Error cargando datos';
    console.error(err);
});
</script>
</body>
</html>
"""
