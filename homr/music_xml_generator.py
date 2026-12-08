import math
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
import os
import json

import musicxml.xmlelement.xmlelement as mxl
import numpy as np

from homr import constants
from homr.simple_logging import eprint
from homr.transformer.vocabulary import (
    OCTAVE_SHIFT_STOP,
    OCTAVE_SHIFTS,
    EncodedSymbol,
    SymbolDuration,
    empty,
    is_lower_position,
    nonote,
    octaves_of_clef,
    octaves_of_shift,
    sort_token_chords,
    split_slur_and_beam,
    transpose_octaves,
)


def export_measure_coordinates(measure_number, rotated_bbox, output_path="output_coordinates.json"):
    """
    Exporta las coordenadas del bounding box (de la barra que cierra el compás)
    asociándolas a su measure_number del XML.
    """
    def _pair(v):
        # Convierte (a, b), [a, b] o np.array a [float, float]; si no, None.
        if v is None:
            return None
        try:
            return [float(v[0]), float(v[1])]
        except Exception:
            return None

    center = _pair(getattr(rotated_bbox, "center", None))
    size = _pair(getattr(rotated_bbox, "size", None))
    angle = getattr(rotated_bbox, "angle", None)
    try:
        angle = float(angle) if angle is not None else None
    except Exception:
        angle = None

    corners = {
        "top_left": _pair(getattr(rotated_bbox, "top_left", None)),
        "top_right": _pair(getattr(rotated_bbox, "top_right", None)),
        "bottom_left": _pair(getattr(rotated_bbox, "bottom_left", None)),
        "bottom_right": _pair(getattr(rotated_bbox, "bottom_right", None)),
    }

    bbox_data = {
        "center": center,     # [cx, cy]
        "size": size,         # [w, h]
        "angle": angle,       # grados
        "corners": corners,   # esquinas (center ± size/2)
    }

    data = {}
    if os.path.exists(output_path):
        try:
            with open(output_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError:
            data = {}

    data[str(measure_number)] = bbox_data

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)

class ConversionState:
    def __init__(self, division: int, nominator: Fraction):
        self.beats = 4 * constants.duration_of_quarter
        self.division = division
        self.nominator = nominator
        self.tremolo_state = "stop"
        self.volta_number = 1
        self.last_volta_measure = -10
        # Octavas entre lo ESCRITO y lo que SUENA, por pentagrama (modelo 617):
        #  - clef_octaves: claves con octava (clef_G2_8vb, ...). Duran hasta la
        #    proxima clave del mismo pentagrama.
        #  - shift_octaves: lineas de 8va/8vb. Duran hasta octaveShiftStop o
        #    hasta el fin del renglon (igual que homr upstream: si el 8va sigue
        #    en el renglon siguiente, el modelo lo vuelve a marcar ahi).
        # Las alturas del modelo son siempre las escritas; en el MusicXML van
        # las que suenan, que es lo que reproduce el player.
        self.clef_octaves: dict[int, int] = {}
        self.shift_octaves: dict[int, int] = {}
        # Ultimas alturas QUE SUENAN de la melodia (nota mas aguda de cada
        # acorde) por pentagrama; las usa _fin_de_8va_implicito.
        self.melodia: dict[int, list[int]] = {}

    def octaves_for(self, staff: int) -> int:
        return self.clef_octaves.get(staff, 0) + self.shift_octaves.get(staff, 0)

    def start_volta(self, measure_no: int) -> int:
        if measure_no == self.last_volta_measure + 1:
            self.volta_number += 1
        else:
            self.volta_number = 1
        return self.volta_number

    def stop_volta(self, measure_no: int) -> int:
        self.last_volta_measure = measure_no
        return self.volta_number

    def toggle_tremolo_state(self) -> str:
        if self.tremolo_state == "start":
            self.tremolo_state = "stop"
        else:
            self.tremolo_state = "start"
        return self.tremolo_state


class SymbolChord:
    def __init__(self, symbols: list[EncodedSymbol], tuplet_mark: str = "") -> None:
        self.symbols = symbols
        self.tuplet_mark = tuplet_mark

    def __str__(self) -> str:
        return str.join("&", [str(s) for s in self.symbols])

    def __repr__(self) -> str:
        return str(self)

    def is_barline(self) -> bool:
        if len(self.symbols) == 0:
            return False
        first_rhythm = self.symbols[0].rhythm
        return "barline" in first_rhythm or "repeat" in first_rhythm

    def get_duration(self) -> Fraction:
        notes_rests = [
            s.get_duration().fraction for s in self.symbols if s.rhythm.startswith(("note", "rest"))
        ]
        if len(notes_rests) == 0:
            return Fraction(0)
        return min(notes_rests)

    def into_positions(self) -> list["SymbolChord"]:
        upper = []
        lower = []
        lower_is_only_rest = True
        for symbol in self.symbols:
            if symbol.position.startswith("upper"):
                upper.append(symbol)
            else:
                lower.append(symbol)
                lower_is_only_rest = lower_is_only_rest and symbol.rhythm.startswith("rest")
        chords = (
            SymbolChord(upper, self.tuplet_mark),
            SymbolChord(lower, self.tuplet_mark),
        )
        if lower_is_only_rest:
            chords = (chords[1], chords[0])
        return [chord for chord in chords if len(chord.symbols) > 0]


class XmlGeneratorArguments:
    def __init__(
        self, large_page: bool | None = None, metronome: int | None = None, tempo: int | None = None
    ):
        self.large_page = large_page
        self.metronome = metronome
        self.tempo = tempo


def build_identification() -> mxl.XMLIdentification:
    """Identification/encoding so validators and apps (e.g. MuseScore) can attribute the file."""
    ident = mxl.XMLIdentification()
    enc = mxl.XMLEncoding()
    enc.add_child(mxl.XMLSoftware(value_="homr"))
    ident.add_child(enc)
    return ident


def generate_xml(
    args: XmlGeneratorArguments, staffs: list[list[EncodedSymbol]], title: str
) -> mxl.XMLElement:
    root = mxl.XMLScorePartwise(version="4.0")
    root.add_child(build_work(title))
    root.add_child(build_identification())
    root.add_child(build_defaults(args))
    has_two_staves_by_part = [_voice_has_two_staves(staff) for staff in staffs]
    root.add_child(build_part_list(has_two_staves_by_part))
    for index, staff in enumerate(staffs):
        root.add_child(build_part(args, staff, index, has_two_staves_by_part[index]))
    return root


def _voice_has_two_staves(voice: list[EncodedSymbol]) -> bool:
    """True if any symbol uses the lower staff (e.g. piano left hand / bass clef)."""
    return any(is_lower_position(s.position) for s in voice)


def build_part(
    args: XmlGeneratorArguments, voice: list[EncodedSymbol], index: int, has_two_staves: bool
) -> mxl.XMLPart:
    part = mxl.XMLPart(id=get_part_id(index))
    is_first_part = index == 0
    measures = build_measures(args, voice, is_first_part, has_two_staves)
    for measure in measures:
        part.add_child(measure)
    return part


def build_measures(
    args: XmlGeneratorArguments,
    voice: list[EncodedSymbol],
    is_first_part: bool,
    has_two_staves: bool = False,
) -> list[mxl.XMLMeasure]:
    def close_current_measure() -> None:
        rebalance_measure_voices(current_measure)
        measures.append(current_measure)

    measure_number = 1
    groups = add_tuplet_start_stop(group_into_chords(voice))
    division, nominator = find_division_and_time_signature_nominator(groups)
    state = ConversionState(division, nominator)
    measures: list[mxl.XMLMeasure] = []
    current_measure = mxl.XMLMeasure(number=str(measure_number))
    first_attributes = build_or_get_attributes(current_measure, None)
    first_attributes.add_child(build_divisions(division))
    if has_two_staves:
        first_attributes.add_child(mxl.XMLStaves(value_=2))
        first_attributes.add_child(mxl.XMLPartSymbol(value_="brace"))
    if is_first_part:
        direction = build_add_time_direction(args)
        if direction:
            current_measure.add_child(direction)
    attributes: mxl.XMLAttributes | None = first_attributes
    for group_no, group in enumerate(groups):
        symbol = group.symbols[0]
        rhythm = symbol.rhythm
        last_attributes = attributes
        attributes = None
        if rhythm.startswith(("note", "rest")):
            if len(group.symbols) == 1 and rhythm.endswith("m"):
                attributes = build_or_get_attributes(current_measure, last_attributes)
                build_multi_measure_rest(symbol, attributes)
            else:
                staff_positions = group.into_positions()
                for pos_no, staff_pos in enumerate(staff_positions):
                    chord_duration = (
                        group.get_duration() if pos_no == len(staff_positions) - 1 else Fraction(0)
                    )
                    for note_xml in build_note_chord(staff_pos, state, chord_duration):
                        current_measure.add_child(note_xml)
            continue
        if rhythm == "newline":
            # Un 8va termina con su renglon (ver ConversionState.shift_octaves)
            stop_octave_shifts(current_measure, state)
            is_last_measure = group_no == len(groups) - 1
            if not is_last_measure:
                current_measure.add_child(mxl.XMLPrint(new_system="yes"))
        elif rhythm.startswith("clef"):
            attributes = build_or_get_attributes(current_measure, last_attributes, force_new=True)
            for should_be_clef in group.symbols:
                if should_be_clef.rhythm.startswith("clef"):
                    build_clef(should_be_clef, attributes, state)
        elif rhythm.startswith("keySignature"):
            attributes = build_or_get_attributes(current_measure, last_attributes)
            build_key(symbol, attributes)
        elif rhythm.startswith("timeSignature"):
            attributes = build_or_get_attributes(current_measure, last_attributes)
            build_time_signature(symbol, attributes, state)
        elif "barline" in rhythm or rhythm in _REPEATS:
            # Barras y repeticiones (como homr upstream). Una marca que termina un
            # compas va a su barra derecha y lo cierra. Si el compas actual todavia
            # no tiene notas (la marca esta al principio del renglon o justo despues
            # de otra: "repeatEnd voltaStop barline", "doublebarline repeatStart")
            # pertenece al compas ANTERIOR. Antes cada marca cerraba un compas
            # aparte: quedaban compases vacios y las casillas 1a/2a corridas uno.
            right, left = _REPEATS.get(rhythm, (rhythm, None))
            if right is not None:
                is_empty_pickup = "barline" in rhythm and not measures
                if is_empty_pickup or _has_notes(current_measure):
                    ending = current_measure
                else:
                    ending = measures[-1] if measures else None
                if ending is not None and right != "barline":  # la barra simple no se escribe
                    barline = build_or_get_barline(ending, "right")
                    if right == "repeatEnd":
                        build_repeat(EncodedSymbol("repeatEnd"), barline)
                    else:
                        build_barline_style(EncodedSymbol(right), barline)
                if ending is current_measure:
                    close_current_measure()
                    measure_number += 1
                    current_measure = mxl.XMLMeasure(number=str(measure_number))
            elif _has_notes(current_measure):
                # "|:" sin barra antes: la seccion repetida empieza en el compas siguiente
                close_current_measure()
                measure_number += 1
                current_measure = mxl.XMLMeasure(number=str(measure_number))
            if left is not None:
                build_repeat(EncodedSymbol("repeatStart"), build_or_get_barline(current_measure, "left"))
        elif rhythm.startswith("voltaStart"):
            volta_number = state.start_volta(measure_number)
            barline = build_or_get_barline(current_measure, "left")
            build_barline_ending(symbol, barline, volta_number)
        elif rhythm.startswith(("voltaStop", "voltaDiscontinue")):
            # El fin de una casilla llega DESPUES de la barra que cerro su ultimo compas
            stopped = current_measure if _has_notes(current_measure) or not measures else measures[-1]
            volta_number = state.stop_volta(int(stopped.number))
            barline = build_or_get_barline(stopped, "right")
            build_barline_ending(symbol, barline, volta_number)
        elif rhythm in OCTAVE_SHIFTS or rhythm == OCTAVE_SHIFT_STOP:
            build_octave_shift(symbol, current_measure, state)
        elif rhythm.startswith("dynamic"):
            # Dinamicas (p, f, sfz...) del modelo 617: no cambian lo que suena en
            # el reproductor, asi que por ahora no se escriben.
            pass
        else:
            eprint("Symbol isn't supported yet ", symbol)

    if len(current_measure.get_children()) > 0:
        # Un 8va abierto al terminar la obra se cierra en su ultimo compas
        stop_octave_shifts(current_measure, state)
        close_current_measure()
    return measures


def build_work(title_text: str) -> mxl.XMLWork:
    work = mxl.XMLWork()
    title = mxl.XMLWorkTitle()
    title._value = title_text
    work.add_child(title)
    return work


def build_defaults(args: XmlGeneratorArguments) -> mxl.XMLDefaults:
    if not args.large_page:
        return mxl.XMLDefaults()
    # These values are larger than a letter or A4 format so that
    # we only have to break staffs with every new detected staff
    # This works well for electronic formats, if the results are supposed
    # to get printed then they might need to be scaled down to fit the page
    page_width = 110  # Unit is in tenths: https://www.w3.org/2021/06/musicxml40/musicxml-reference/elements/page-height/
    page_height = 300
    defaults = mxl.XMLDefaults()
    page_layout = mxl.XMLPageLayout()
    page_height = mxl.XMLPageHeight(value_=page_height)
    page_width = mxl.XMLPageWidth(value_=page_width)
    page_layout.add_child(page_height)
    page_layout.add_child(page_width)
    defaults.add_child(page_layout)
    return defaults


def get_part_id(index: int) -> str:
    return "P" + str(index + 1)


def _part_metadata(has_two_staves: bool) -> tuple[str, str, str, int]:
    """Return (part_name, instrument_name, instrument_sound, midi_program) for a part.

    We classify by staff layout only:
    - single-staff parts -> Voice
    - two-staff parts -> Piano
    midi_program is 1-based (MusicXML: 1-128; 1 = Acoustic Grand Piano, 54 = Voice Oohs).
    """
    if has_two_staves:
        return ("Piano", "Piano", "keyboard.piano", 1)
    return ("Voice", "Voice", "voice", 54)


def build_part_list(has_two_staves_by_part: list[bool]) -> mxl.XMLPartList:
    part_list = mxl.XMLPartList()
    for part, has_two_staves in enumerate(has_two_staves_by_part):
        part_id = get_part_id(part)
        part_name_str, instrument_name_str, instrument_sound_str, midi_program = _part_metadata(
            has_two_staves
        )
        score_part = mxl.XMLScorePart(id=part_id)
        part_name = mxl.XMLPartName(value_=part_name_str)
        score_part.add_child(part_name)
        score_instrument = mxl.XMLScoreInstrument(id=part_id + "-I1")
        instrument_name = mxl.XMLInstrumentName(value_=instrument_name_str)
        score_instrument.add_child(instrument_name)
        instrument_sound = mxl.XMLInstrumentSound(value_=instrument_sound_str)
        score_instrument.add_child(instrument_sound)
        score_part.add_child(score_instrument)
        midi_instrument = mxl.XMLMidiInstrument(id=part_id + "-I1")
        midi_instrument.add_child(mxl.XMLMidiChannel(value_=part + 1))
        midi_instrument.add_child(mxl.XMLMidiProgram(value_=midi_program))
        midi_instrument.add_child(mxl.XMLVolume(value_=100))
        midi_instrument.add_child(mxl.XMLPan(value_=0))
        score_part.add_child(midi_instrument)
        part_list.add_child(score_part)
    return part_list


def build_or_get_attributes(
    measure: mxl.XMLMeasure, last_attributes: mxl.XMLAttributes | None, force_new: bool = False
) -> mxl.XMLAttributes:
    if last_attributes is not None and not force_new:
        return last_attributes

    attributes = mxl.XMLAttributes()
    measure.add_child(attributes)
    return attributes


# Repeticiones: (marca para la barra DERECHA del compas que cierra, o None si no
# cierra ninguno; marca para la barra IZQUIERDA del compas siguiente)
_REPEATS: dict[str, tuple[str | None, str | None]] = {
    "repeatStart": (None, "repeatStart"),
    "repeatEnd": ("repeatEnd", None),
    "repeatEndStart": ("repeatEnd", "repeatStart"),
}


def _has_notes(measure: mxl.XMLMeasure) -> bool:
    return len(measure.get_children_of_type(mxl.XMLNote)) > 0


def build_or_get_barline(measure: mxl.XMLMeasure, location: str) -> mxl.XMLBarline:
    children = measure.get_children_of_type(mxl.XMLBarline)
    for child in children:
        if child.location == location:
            return child

    barline = mxl.XMLBarline(location=location)
    measure.add_child(barline)
    return barline


def build_key(model_key: EncodedSymbol, attributes: mxl.XMLAttributes) -> None:
    key = mxl.XMLKey()
    circle_of_fifth = model_key.rhythm.split("_")[1]
    fifth = mxl.XMLFifths(value_=int(circle_of_fifth))
    attributes.add_child(key)
    key.add_child(fifth)


def get_staff(symbol: EncodedSymbol) -> int:
    return 2 if is_lower_position(symbol.position) else 1


def get_xml_voice(staff_num: int, rhythmic_layer: int) -> int:
    """Build a stable MusicXML voice number per staff and rhythmic layer.

    Voice numbers are part-global in MusicXML, so using only the staff number can merge
    independent layers on the same staff. Reserve 4 voices per staff:
    staff 1 -> voices 1-4, staff 2 -> voices 5-8.
    """
    return (staff_num - 1) * 4 + rhythmic_layer + 1


@dataclass
class TimedNoteEvent:
    staff_num: int
    start: int
    end: int
    notes: list[mxl.XMLNote]


def rebalance_measure_voices(measure: mxl.XMLMeasure) -> None:
    """Assign stable non-overlapping voices per staff for a whole measure."""
    timed_events: list[TimedNoteEvent] = []
    current_time = 0
    last_note_start = 0
    for child in measure.get_children():
        if isinstance(child, mxl.XMLBackup):
            durations = child.get_children_of_type(mxl.XMLDuration)
            if len(durations) > 0:
                current_time -= int(durations[0].value_)
            continue
        if child.__class__.__name__ == "XMLForward":
            durations = child.get_children_of_type(mxl.XMLDuration)
            if len(durations) > 0:
                current_time += int(durations[0].value_)
            continue
        if not isinstance(child, mxl.XMLNote):
            continue

        duration_nodes = child.get_children_of_type(mxl.XMLDuration)
        duration = int(duration_nodes[0].value_) if len(duration_nodes) > 0 else 0
        staff_nodes = child.get_children_of_type(mxl.XMLStaff)
        staff_num = int(staff_nodes[0].value_) if len(staff_nodes) > 0 else 1
        is_chord_tone = len(child.get_children_of_type(mxl.XMLChord)) > 0
        start = last_note_start if is_chord_tone else current_time
        end = start + duration
        if is_chord_tone and (
            len(timed_events) > 0
            and timed_events[-1].staff_num == staff_num
            and timed_events[-1].start == start
            and timed_events[-1].end == end
        ):
            timed_events[-1].notes.append(child)
        elif is_chord_tone:
            timed_events.append(TimedNoteEvent(staff_num, start, end, [child]))
        else:
            last_note_start = start
            current_time += duration
            timed_events.append(TimedNoteEvent(staff_num, start, end, [child]))

    by_staff: dict[int, list[TimedNoteEvent]] = defaultdict(list)
    for event in timed_events:
        by_staff[event.staff_num].append(event)

    for staff_num, events in by_staff.items():
        sorted_events = sorted(events, key=lambda e: (e.start, e.end))
        active: list[tuple[int, int]] = []  # (end, local voice number 1..n)
        for event in sorted_events:
            active = [
                (active_end, voice_no)
                for active_end, voice_no in active
                if active_end > event.start
            ]
            used_voices = {voice_no for _, voice_no in active}
            voice_no = 1
            while voice_no in used_voices:
                voice_no += 1
            active.append((event.end, voice_no))
            xml_voice = str(get_xml_voice(staff_num, voice_no - 1))
            for note in event.notes:
                voice_nodes = note.get_children_of_type(mxl.XMLVoice)
                if len(voice_nodes) > 0:
                    voice_nodes[0].value_ = xml_voice


def build_clef(
    model_clef: EncodedSymbol,
    attributes: mxl.XMLAttributes,
    state: "ConversionState | None" = None,
) -> None:
    # "clef_G2" o, desde el modelo 617, tambien "clef_G2_8vb" (clave con octava)
    sign_and_line = model_clef.rhythm.split("_")[1]
    sign = sign_and_line[0]
    line = sign_and_line[1]
    staff = get_staff(model_clef)
    clef = mxl.XMLClef(number=staff)
    attributes.add_child(clef)
    clef.add_child(mxl.XMLSign(value_=sign))
    if line.isdigit():
        clef.add_child(mxl.XMLLine(value_=int(line)))
    octaves = octaves_of_clef(model_clef.rhythm)
    if octaves != 0:
        clef.add_child(mxl.XMLClefOctaveChange(value_=octaves))
    if state is not None:
        state.clef_octaves[staff] = octaves


def build_time_signature(
    model_time_signature: EncodedSymbol, attributes: mxl.XMLAttributes, state: ConversionState
) -> None:
    time = mxl.XMLTime()

    denominator = model_time_signature.rhythm.split("/")[1]
    attributes.add_child(time)
    beats = max(int(state.nominator * int(denominator)), 1)
    time.add_child(mxl.XMLBeats(value_=str(beats)))
    time.add_child(mxl.XMLBeatType(value_=denominator))
    state.beats = beats


def build_barline_style(barline: EncodedSymbol, xml: mxl.XMLBarline) -> None:
    style_value = "heavy-heavy" if barline.rhythm == "bolddoublebarline" else "light-light"
    style = mxl.XMLBarStyle(value_=style_value)
    xml.add_child(style)


def build_barline_ending(volta: EncodedSymbol, xml: mxl.XMLBarline, volta_number: int) -> None:
    if volta.rhythm.startswith("voltaStart"):
        ending = mxl.XMLEnding(type="start", number=str(volta_number))
    elif volta.rhythm.startswith("voltaStop"):
        ending = mxl.XMLEnding(type="stop", number=str(volta_number))
    elif volta.rhythm.startswith("voltaDiscontinue"):
        ending = mxl.XMLEnding(type="discontinue", number=str(volta_number))
    else:
        raise ValueError("Unknown ending " + str(volta))
    xml.add_child(ending)


def build_repeat(barline: EncodedSymbol, xml: mxl.XMLBarline) -> None:
    if len(xml.get_children_of_type(mxl.XMLRepeat)) > 0:
        eprint("barline already has a repeat")
        return

    repeat = mxl.XMLRepeat()
    direction = "forward" if barline.rhythm == "repeatStart" else "backward"
    repeat._set_attributes({"direction": direction})
    xml.add_child(repeat)


LIFT_TO_ALTER = {
    "N": 0,
    "#": 1,
    "##": 2,
    "b": -1,
    "bb": -2,
}

DURATION_NAMES = {
    0: "breve",
    1: "whole",
    2: "half",
    4: "quarter",
    8: "eighth",
    16: "16th",
    32: "32nd",
    64: "64th",
    128: "128th",
}


def build_articulations(
    note: mxl.XMLNote, articualations: str, tuplet_mark: str, state: ConversionState
) -> None:
    notation = mxl.XMLNotations()
    note.add_child(notation)

    xml_articulations = []
    xml_ornaments = []

    for articulation in articualations.split("_"):
        if articulation == "":
            continue
        elif articulation == nonote:
            eprint("WARNING note without valid articulation", articualations)
        elif articulation == "fermata":
            notation.add_child(mxl.XMLFermata())
        elif articulation == "arpeggiate":
            notation.add_child(mxl.XMLArpeggiate())
        elif articulation == "accent":
            xml_articulations.append(mxl.XMLAccent())
        elif articulation == "accentStrong":
            xml_articulations.append(mxl.XMLStrongAccent())
        elif articulation == "mordent":
            xml_ornaments.append(mxl.XMLMordent())
        elif articulation == "arpeggiate":
            notation.add_child(mxl.XMLArpeggiate())
        elif articulation == "fermata":
            xml_articulations.append(mxl.XMLFermata())
        elif articulation == "staccato":
            xml_articulations.append(mxl.XMLStaccato())
        elif articulation == "staccatissimo":
            xml_articulations.append(mxl.XMLStaccatissimo())
        elif articulation == "tenuto":
            xml_articulations.append(mxl.XMLTenuto())
        elif articulation == "tremolo":
            xml_ornaments.append(mxl.XMLTremolo(value_=3, type=state.toggle_tremolo_state()))
        elif articulation == "trill":
            xml_ornaments.append(mxl.XMLTrillMark())
        elif articulation == "breathMark":
            xml_articulations.append(mxl.XMLBreathMark())
        elif articulation == "turn":
            xml_ornaments.append(mxl.XMLInvertedTurn())
        elif articulation == "caesura":
            xml_articulations.append(mxl.XMLCaesura())
        elif articulation == "doit":
            xml_articulations.append(mxl.XMLDoit())
        elif articulation == "slurStart":
            notation.add_child(mxl.XMLSlur(type="start"))
        elif articulation == "slurStop":
            notation.add_child(mxl.XMLSlur(type="stop"))
        elif articulation == "tieStart":
            notation.add_child(mxl.XMLTied(type="start"))
        elif articulation == "tieStop":
            notation.add_child(mxl.XMLTied(type="stop"))
        elif articulation.startswith("dynamic") or articulation in _DYNAMIC_MODIFIERS:
            # Modificadores de dinamica del 617 (dolce, poco, ...): no se escriben
            continue
        else:
            # El 617 conoce mas articulaciones que este generador (mordent,
            # spiccato, ...). Una desconocida se omite en vez de abortar TODA la
            # partitura.
            eprint("Unsupported articulation", articulation)

    if tuplet_mark != "":
        tuplet_xml = mxl.XMLTuplet(type=tuplet_mark)
        notation.add_child(tuplet_xml)

    if len(xml_articulations) > 0:
        parent = mxl.XMLArticulations()
        for child in xml_articulations:
            parent.add_child(child)
        notation.add_child(parent)

    if len(xml_ornaments) > 0:
        parent = mxl.XMLOrnaments()
        for child in xml_ornaments:
            parent.add_child(child)
        notation.add_child(parent)


def build_slurs(note: mxl.XMLNote, slurs: str, slur_number: int) -> None:
    # Desde el modelo 617 la rama de ligaduras trae tambien el estado de la
    # barra de union (p. ej. "beamStart_slurStop"). Las barras no se escriben:
    # MuseScore las deduce solo y el reproductor no las usa.
    slurs, _beam = split_slur_and_beam(slurs)
    notations = note.get_children_of_type(mxl.XMLNotations)
    if notations:
        notation = notations[0]
    else:
        notation = mxl.XMLNotations()
        note.add_child(notation)

    if slurs in {"_", ""}:
        pass
    elif slurs == nonote:
        eprint("WARNING note without valid articulation", slurs)
    elif slurs == "slurStart":
        notation.add_child(mxl.XMLSlur(type="start", number=slur_number))
    elif slurs == "slurStop":
        notation.add_child(mxl.XMLSlur(type="stop", number=slur_number))
    elif slurs == "slurStart_slurStop":
        # It is important to first add the stop and than the start
        # otherwise the slur starts and directly stops
        notation.add_child(mxl.XMLSlur(type="stop", number=slur_number))
        notation.add_child(mxl.XMLSlur(type="start", number=slur_number))
    else:
        raise ValueError("Unsupported slur " + slurs)


def build_note_or_rest(
    model_note: EncodedSymbol,
    rhythmic_layer: int,
    is_chord: bool,
    state: ConversionState,
    tuplet_mark: str,
) -> mxl.XMLNote:
    note = mxl.XMLNote()
    if is_chord:
        note.add_child(mxl.XMLChord())
    model_pitch = model_note.pitch
    model_duration = model_note.get_duration()
    if model_pitch == empty:
        if model_duration.fraction.numerator == 0:
            note.add_child(mxl.XMLRest(measure="yes"))
        else:
            note.add_child(mxl.XMLRest())
    elif model_pitch == nonote:
        eprint("WARNING note without pitch", model_note)
        note.add_child(mxl.XMLRest())
    else:
        # Altura que SUENA: la escrita corrida por clave con octava y/o 8va
        model_pitch = transpose_octaves(model_pitch, state.octaves_for(get_staff(model_note)))
        pitch = mxl.XMLPitch()
        pitch.add_child(mxl.XMLStep(value_=model_pitch[0]))
        pitch.add_child(mxl.XMLOctave(value_=int(model_pitch[1])))
        if model_note.lift == nonote:
            eprint("WARNING note with invalid lift", model_note)
        elif model_note.lift != empty:
            pitch.add_child(mxl.XMLAlter(value_=LIFT_TO_ALTER[model_note.lift]))
        note.add_child(pitch)

    if "G" in model_note.rhythm:
        note.add_child(mxl.XMLGrace())
        base_duration = model_duration.kern
        duration_name = DURATION_NAMES[base_duration]
        note.add_child(mxl.XMLType(value_=duration_name))
    elif model_duration.fraction.numerator > 0:
        base_duration = 1 if model_duration.kern == 0 else model_duration.kern
        duration_name = DURATION_NAMES[base_duration]
        note.add_child(mxl.XMLType(value_=duration_name))
        # Nunca 0: una figura muy corta con una division chica redondeaba a 0 y
        # MusicXML exige duraciones positivas (igual que homr upstream).
        note.add_child(
            mxl.XMLDuration(value_=max(1, int(model_duration.fraction * state.division)))
        )
    else:
        duration_name = DURATION_NAMES[0]
        note.add_child(mxl.XMLType(value_=duration_name))
        note.add_child(mxl.XMLDuration(value_=state.beats))

    staff_num = get_staff(model_note)
    slur_number = staff_num
    note.add_child(mxl.XMLStaff(value_=staff_num))
    note.add_child(mxl.XMLVoice(value_=str(get_xml_voice(staff_num, rhythmic_layer))))
    for _ in range(model_duration.dots):
        note.add_child(mxl.XMLDot())
    if model_duration.actual_notes != model_duration.normal_notes:
        time_modification = mxl.XMLTimeModification()
        time_modification.add_child(mxl.XMLActualNotes(value_=model_duration.actual_notes))
        time_modification.add_child(mxl.XMLNormalNotes(value_=model_duration.normal_notes))
        note.add_child(time_modification)
        build_articulations(note, model_note.articulation, tuplet_mark, state)
        build_slurs(note, model_note.slur, slur_number)
    else:
        build_articulations(note, model_note.articulation, "", state)
        build_slurs(note, model_note.slur, slur_number)

    return note


_DYNAMIC_MODIFIERS = {
    "piu", "dolce", "poco", "espress", "subito", "atempo", "leggiero", "pocopiu", "sempre",
}


def _octave_shift_direction(staff: int, shift_type: str) -> mxl.XMLDirection:
    direction = mxl.XMLDirection(placement="above" if shift_type != "up" else "below")
    direction_type = mxl.XMLDirectionType()
    direction_type.add_child(mxl.XMLOctaveShift(type=shift_type, size=8))
    direction.add_child(direction_type)
    direction.add_child(mxl.XMLStaff(value_=staff))
    return direction


def build_octave_shift(
    symbol: EncodedSymbol, measure: mxl.XMLMeasure, state: ConversionState
) -> None:
    """
    Linea de 8va/8vb (modelo 617). En MusicXML el tipo nombra hacia donde se
    DIBUJAN las notas: un 8va es "down". Las alturas siguientes de ese
    pentagrama se corren a la que suena (ver build_note_or_rest).
    """
    staff = get_staff(symbol)
    if state.shift_octaves.get(staff, 0) != 0:
        measure.add_child(_octave_shift_direction(staff, "stop"))
        state.shift_octaves[staff] = 0
    if symbol.rhythm == OCTAVE_SHIFT_STOP:
        return
    octaves = octaves_of_shift(symbol.rhythm)
    if octaves == 0:
        eprint("Unknown octave shift", symbol)
        return
    measure.add_child(_octave_shift_direction(staff, "down" if octaves > 0 else "up"))
    state.shift_octaves[staff] = octaves


def stop_octave_shifts(measure: mxl.XMLMeasure, state: ConversionState) -> None:
    for staff, octaves in list(state.shift_octaves.items()):
        if octaves != 0:
            measure.add_child(_octave_shift_direction(staff, "stop"))
    state.shift_octaves = {}


def build_multi_measure_rest(
    symbol: EncodedSymbol, attributes: mxl.XMLAttributes
) -> mxl.XMLMeasureStyle:
    other_styles = attributes.get_children_of_type(mxl.XMLMeasureStyle)
    if len(other_styles) > 0:
        eprint("Measure already has a multi rest")
        return
    duration = int(symbol.rhythm.split("_")[1].replace("m", ""))
    style = mxl.XMLMeasureStyle()
    rest = mxl.XMLMultipleRest(value_=duration)
    style.add_child(rest)
    attributes.add_child(style)


_PASOS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def _midi_escrito(symbol: EncodedSymbol) -> int | None:
    """Altura ESCRITA de una nota como numero MIDI, o None si no es una nota."""
    pitch = symbol.pitch
    if not symbol.rhythm.startswith("note") or "G" in symbol.rhythm:
        return None
    if pitch in (empty, nonote) or len(pitch) < 2 or pitch[0] not in _PASOS:  # noqa: PLR2004
        return None
    try:
        octava = int(pitch[1:])
    except ValueError:
        return None
    return (octava + 1) * 12 + _PASOS[pitch[0]] + LIFT_TO_ALTER.get(symbol.lift, 0)


def _fin_de_8va_implicito(melodia: int, staff: int, state: ConversionState) -> bool:
    """
    True si una linea de 8va/8vb TERMINO justo antes de esta nota aunque el
    modelo no lo haya marcado.

    Al terminar una linea de 8va, las notas siguientes se ESCRIBEN una octava
    mas arriba para que la melodia que suena siga continua. Si el modelo no
    emite octaveShiftStop en ese punto (caso real: Para Elisa, Mutopia, la
    escala cromatica Sib-La-Sol#-Sol | Fa#-Fa-Mi...), el 8va se seguiria
    aplicando y esas notas sonarian una octava de mas.

    Se corta solo en el caso claro: la melodia venia por grados conjuntos
    (pasos de hasta 2 semitonos) y la nota nueva, con el 8va, saltaria casi
    una octava, mientras que sin el 8va sigue por grado conjunto. Un salto de
    octava real en medio de una linea por grados es muy raro; uno que salta
    despues de un arpegio o de otro salto no entra en esta regla.
    """
    octavas = state.shift_octaves.get(staff, 0)
    historia = state.melodia.get(staff, [])
    if octavas == 0 or len(historia) < 2:  # noqa: PLR2004
        return False
    anterior = historia[-1]
    venia_por_grados = abs(historia[-1] - historia[-2]) <= 2  # noqa: PLR2004
    clave = 12 * state.clef_octaves.get(staff, 0)
    con_8va = melodia + clave + 12 * octavas
    sin_8va = melodia + clave
    return venia_por_grados and abs(con_8va - anterior) >= 9 and abs(sin_8va - anterior) <= 2  # noqa: PLR2004


def build_note_chord(
    note_chord: SymbolChord, state: ConversionState, chord_duration: Fraction
) -> list[mxl.XMLElement]:
    by_duration = _group_notes(note_chord.symbols)
    result: list[mxl.XMLElement] = []

    # Melodia de este acorde: su nota mas aguda (escrita)
    escritas = [m for m in (_midi_escrito(x) for x in note_chord.symbols) if m is not None]
    staff_acorde = get_staff(note_chord.symbols[0]) if note_chord.symbols else 1
    melodia = max(escritas) if escritas else None
    if melodia is not None and _fin_de_8va_implicito(melodia, staff_acorde, state):
        result.append(_octave_shift_direction(staff_acorde, "stop"))
        state.shift_octaves[staff_acorde] = 0
    if melodia is not None:
        suena = melodia + 12 * state.octaves_for(staff_acorde)
        state.melodia[staff_acorde] = (state.melodia.get(staff_acorde, []) + [suena])[-2:]

    final_duration = Fraction(0)
    sorted_durations = sorted(by_duration)
    for i, group_duration in enumerate(sorted_durations):
        is_first = True
        for note_loop in by_duration[group_duration]:
            note = note_loop
            result.append(build_note_or_rest(note, i, not is_first, state, note_chord.tuplet_mark))
            is_first = False
        if i != len(sorted_durations) - 1 and int(group_duration * state.division) > 0:
            backup = mxl.XMLBackup()
            backup.add_child(mxl.XMLDuration(value_=int(group_duration * state.division)))
            result.append(backup)

        final_duration = group_duration

    # Reset the position to match the chord position
    if int((final_duration - chord_duration) * state.division) > 0:
        backup = mxl.XMLBackup()
        backup.add_child(
            mxl.XMLDuration(value_=int((final_duration - chord_duration) * state.division))
        )
        result.append(backup)
    return result


def _group_notes(notes: list[EncodedSymbol]) -> dict[Fraction, list[EncodedSymbol]]:
    groups_by_duration = defaultdict(list)
    max_duration = max([n.get_duration().fraction for n in notes])
    for note in notes:
        duration = note.get_duration()
        is_grace = "G" in note.rhythm
        if is_grace:
            fraction = Fraction(0)
        elif duration.fraction.numerator == 0:
            # Whole measure rest
            fraction = max_duration
        else:
            fraction = duration.fraction
        groups_by_duration[fraction].append(note)
    return groups_by_duration


def build_add_time_direction(args: XmlGeneratorArguments) -> mxl.XMLDirection | None:
    if not args.metronome:
        return None
    direction = mxl.XMLDirection()
    direction_type = mxl.XMLDirectionType()
    direction.add_child(direction_type)
    metronome = mxl.XMLMetronome()
    direction_type.add_child(metronome)
    beat_unit = mxl.XMLBeatUnit(value_="quarter")
    metronome.add_child(beat_unit)
    per_minute = mxl.XMLPerMinute(value_=str(args.metronome))
    metronome.add_child(per_minute)
    if args.tempo:
        direction.add_child(mxl.XMLSound(tempo=args.tempo))
    else:
        direction.add_child(mxl.XMLSound(tempo=args.metronome))
    return direction


def find_common_division(durations: list[Fraction]) -> int:
    """
    Find the smallest division (denominator) so that all durations
    can be expressed as integer multiples.
    """

    def lcm(a: int, b: int) -> int:
        return abs(a * b) // math.gcd(a, b)

    denominators = [d.denominator for d in durations if d > 0]
    if not denominators:
        return 1
    common = denominators[0]
    for d in denominators[1:]:
        common = lcm(common, d)
    return common


def find_division_and_time_signature_nominator(voice: list[SymbolChord]) -> tuple[int, Fraction]:
    durations = [Fraction(1, 4)]
    duration_in_measure = Fraction(0)
    measure_duration = []
    for chord in voice:
        if chord.is_barline() and duration_in_measure > Fraction(0):
            measure_duration.append(duration_in_measure)
            duration_in_measure = Fraction(0)
        else:
            duration = chord.get_duration()
            if duration > Fraction(0):
                durations.append(duration)
                duration_in_measure += duration

    if duration_in_measure > Fraction(0):
        measure_duration.append(duration_in_measure)
        duration_in_measure = Fraction(0)

    if len(measure_duration) == 0:
        return find_common_division(durations), Fraction(1)

    nominator: Fraction = np.median(measure_duration)  # type: ignore

    return find_common_division(durations), nominator


def group_into_chords(voice: list[EncodedSymbol]) -> list[SymbolChord]:
    """
    Agrupa los simbolos simultaneos (acordes). El modelo 617 a veces encadena
    en el MISMO acorde una nota con algo que no es nota (8va, dinamica, clave):
    esos se separan y van ANTES, cada uno en su grupo, para que se procesen por
    su lado. Si quedaban adentro se escribian como notas: silencios falsos o
    duraciones 0 (que ademas hacian fallar toda la partitura).
    """
    grupos: list[SymbolChord] = []
    for simbolos in sort_token_chords(voice):
        notas = [x for x in simbolos if x.rhythm.startswith(("note", "rest"))]
        otros = [x for x in simbolos if not x.rhythm.startswith(("note", "rest"))]
        if notas and otros:
            grupos.extend(SymbolChord([x]) for x in otros)
            grupos.append(SymbolChord(notas))
        else:
            grupos.append(SymbolChord(simbolos))
    return grupos


class TupletParser:
    @staticmethod
    def parse(groups: list[SymbolChord]) -> list[SymbolChord]:
        # First split staff into measures/bars.This is because
        # if tuplet in some measure cannot be completed
        # (e.g. the tuplet ends early or a different tuplet appears),
        # we can skip that measure and continue with the next one.
        for measure_groups in TupletParser.split_into_measures(groups):
            saved_marks = [group.tuplet_mark for group in measure_groups]
            if TupletParser.add_tuplets(measure_groups):
                continue
            # tuplet parsing failed for this measure, restore the original marks
            for group, mark in zip(measure_groups, saved_marks, strict=True):
                group.tuplet_mark = mark
        return groups

    @staticmethod
    def get_tuplet_duration(group: SymbolChord) -> SymbolDuration | None:
        for symbol in group.symbols:
            if symbol.rhythm.startswith(("note", "rest")):
                duration = symbol.get_duration()
                if duration.normal_notes != duration.actual_notes:
                    return duration
        return None

    @staticmethod
    def split_into_measures(groups: list[SymbolChord]) -> list[list[SymbolChord]]:
        measures: list[list[SymbolChord]] = []
        current_measure: list[SymbolChord] = []
        for group in groups:
            current_measure.append(group)
            if group.is_barline():
                measures.append(current_measure)
                current_measure = []
        if current_measure:
            measures.append(current_measure)
        return measures

    @staticmethod
    def add_tuplets(groups: list[SymbolChord]) -> bool:
        cursor = 0
        while cursor < len(groups):
            duration = TupletParser.get_tuplet_duration(groups[cursor])

            # tuplet not found, skip
            if duration is None:
                cursor += 1
                continue

            start = cursor
            tuplet_format = (duration.actual_notes, duration.normal_notes)
            tuplet_size = duration.actual_notes

            # this loop tries to find a complete tuplet
            while cursor - start < tuplet_size:
                # first comes 3 sanity checks
                if cursor >= len(groups):
                    return False
                current_duration = TupletParser.get_tuplet_duration(groups[cursor])
                if current_duration is None:
                    return False
                current_format = (current_duration.actual_notes, current_duration.normal_notes)
                if current_format != tuplet_format:
                    return False
                # then we are confident the note is within tuplet
                cursor += 1

            groups[start].tuplet_mark = "start"
            groups[cursor - 1].tuplet_mark = "stop"

        return True


def add_tuplet_start_stop(groups: list[SymbolChord]) -> list[SymbolChord]:
    return TupletParser.parse(groups)


def build_divisions(division: int) -> mxl.XMLDivisions:
    # The divisions element indicates how many divisions per quarter(!) note are
    # used to indicate a note's duration
    # https://usermanuals.musicxml.com/MusicXML/Content/EL-MusicXML-divisions.htm
    return mxl.XMLDivisions(value_=division // 4)


if __name__ == "__main__":
    import sys

    from training.transformer.training_vocabulary import read_tokens

    file = "tabi_measure.tokens"
    if len(sys.argv) > 1:
        file = sys.argv[1]
    tokens = read_tokens(file)
    xml = generate_xml(XmlGeneratorArguments(True), [tokens], "")
    xml.write(file.replace(".tokens", ".musicxml"))