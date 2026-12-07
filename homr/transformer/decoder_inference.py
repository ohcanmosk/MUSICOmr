from typing import Any

import numpy as np
import onnxruntime as ort

from homr.simple_logging import eprint
from homr.transformer.configs import Config
from homr.transformer.vocabulary import EncodedSymbol
from homr.type_definitions import NDArray


class ScoreDecoder:
    def __init__(
        self,
        transformer: ort.InferenceSession,
        fp16: bool,
        use_gpu: bool,
        config: Config,
        ignore_index: int = -100,
    ):
        super().__init__()
        self.ignore_index = ignore_index
        self.config = config
        self.net = transformer
        self.io_binding = self.net.io_binding()
        self.max_seq_len = config.max_seq_len
        self.eos_token = config.eos_token

        self.inv_rhythm_vocab = {v: k for k, v in config.rhythm_vocab.items()}
        self.inv_pitch_vocab = {v: k for k, v in config.pitch_vocab.items()}
        self.inv_lift_vocab = {v: k for k, v in config.lift_vocab.items()}
        self.inv_articulation_vocab = {v: k for k, v in config.articulation_vocab.items()}
        self.inv_slur_vocab = {v: k for k, v in config.slur_vocab.items()}
        self.inv_position_vocab = {v: k for k, v in config.position_vocab.items()}

        self.fp16 = fp16
        self.use_gpu = use_gpu
        self.device_id = 0
        self.output_names = [
            "out_rhythms",
            "out_pitchs",
            "out_lifts",
            "out_positions",
            "out_articulations",
            "out_slurs",
        ]

        # Hay DOS variantes del decoder dando vueltas y hay que soportar las dos:
        #
        #  - la de LOGITS (decoder_617_logits, y antes decoder_414_logits)
        #    devuelve los logits crudos (out_rhythms con forma [1, 1, vocab],
        #    float): el argmax queda del lado de Python. El 617 ademas devuelve
        #    una salida "attention" que aca no se usa: como las salidas se
        #    enlazan por nombre (output_names + cache), queda afuera sola.
        #  - la de Andromr (decoder_414_int8.onnx), que se baja como respaldo si
        #    la anterior no esta disponible (ver homr/main.py:_MODEL_SOURCES),
        #    trae el argmax HORNEADO en el grafo y devuelve directamente el token
        #    elegido (out_rhythms con forma [1], int64).
        #
        # Con la segunda no se puede saber que otras opciones barajo el modelo en
        # cada paso, y sin eso no hay forma de reintentar por la segunda mejor
        # opcion cuando la decodificacion se desvia (ver generate()). Se detecta
        # aca, una sola vez, mirando el rango de la salida.
        try:
            primera_salida = self.net.get_outputs()[0]
            self.has_logits = len(primera_salida.shape) == 3  # noqa: PLR2004
        except Exception:
            self.has_logits = False

    def generate(
        self,
        ctx: NDArray,
        second_best_at: int | None = None,
    ) -> tuple[list[EncodedSymbol], list[float]]:
        """
        Decodifica la imagen de un pentagrama.

        Devuelve (simbolos, margenes). `margenes[i]` es la diferencia entre el
        logit del token de ritmo elegido y el del segundo candidato en el paso
        i: cuanto mas chico, menos seguro estuvo el modelo ahi. Queda vacio si
        el grafo no expone logits (ver self.has_logits).

        `second_best_at`: si se indica un paso, en ESE paso se elige el SEGUNDO
        token de ritmo mas probable en vez del primero, y se sigue en modo
        greedy normal a partir de ahi.

        Por que hace falta: la decodificacion es greedy y cada token predicho se
        realimenta como entrada del paso siguiente, asi que un solo paso en
        falso queda "adentro" del contexto y arruina todo lo que viene despues
        en esa misma imagen (exposure bias). Reintentar tal cual da exactamente
        el mismo resultado porque no hay ninguna aleatoriedad. Forzar la segunda
        opcion en el punto mas dudoso es la unica forma de explorar otra rama
        sin re-entrenar el modelo.
        """
        start_tokens = np.array([[1]], dtype=np.int64)
        nonote_tokens = np.array([[0]], dtype=np.int64)
        num_dims = len(start_tokens.shape)

        if num_dims == 1:
            start_tokens = start_tokens[None, :]

        b, t = start_tokens.shape

        out_rhythm = start_tokens.copy()
        out_pitch = nonote_tokens.copy()
        out_lift = nonote_tokens.copy()
        out_articulations = nonote_tokens.copy()
        out_slurs = nonote_tokens.copy()
        cache, kv_input_names, kv_output_names = self.init_cache()
        output_names = self.output_names + kv_output_names
        context = ctx
        context_reduced = ctx[:, :1]

        symbols: list[EncodedSymbol] = []
        margins: list[float] = []

        for step in range(self.max_seq_len):
            x_lift = out_lift[:, -1:]  # for all: shape=(1,1)
            x_pitch = out_pitch[:, -1:]
            x_rhythm = out_rhythm[:, -1:]
            x_articulations = out_articulations[:, -1:]
            x_slurs = out_slurs[:, -1:]

            # after the first step we don't pass the full context into the decoder
            # x_transformers uses [:, :0] to split the context
            # which caused a Reshape error when loading the onnx model
            context = context if step == 0 else context_reduced

            # Bind Inputs
            self.io_binding.bind_cpu_input("rhythms", x_rhythm)
            self.io_binding.bind_cpu_input("pitchs", x_pitch)
            self.io_binding.bind_cpu_input("lifts", x_lift)
            self.io_binding.bind_cpu_input("articulations", x_articulations)
            self.io_binding.bind_cpu_input("slurs", x_slurs)
            self.io_binding.bind_cpu_input("context", context)
            self.io_binding.bind_cpu_input("cache_len", np.array([step], dtype=np.int64))
            for name, cache_val in zip(kv_input_names, cache, strict=True):
                self.io_binding.bind_ortvalue_input(name, cache_val)

            # Bind Outputs
            for name in output_names:
                self.io_binding.bind_output(name, "cuda" if self.use_gpu else "cpu", self.device_id)

            # Run inference
            self.net.run_with_iobinding(iobinding=self.io_binding)

            # Get outputs
            outputs = self.io_binding.get_outputs()
            cache = outputs[6:]

            # Greedy decoding: pick the highest logit directly for each output
            rhythmsp = outputs[0].numpy()
            pitchsp = outputs[1].numpy()
            liftsp = outputs[2].numpy()
            positionsp = outputs[3].numpy()
            articulationsp = outputs[4].numpy()
            slursp = outputs[5].numpy()

            if self.has_logits:
                # El grafo devolvio los logits: el argmax se hace aca, y de paso
                # queda a mano el segundo candidato (que es lo que permite el
                # reintento).
                rhythm_logits = rhythmsp.reshape(-1)
                orden = np.argsort(rhythm_logits)[::-1]
                mejor = int(orden[0])
                if len(orden) > 1:
                    margins.append(float(rhythm_logits[mejor] - rhythm_logits[int(orden[1])]))
                else:
                    margins.append(float("inf"))

                if second_best_at is not None and step == second_best_at and len(orden) > 1:
                    mejor = int(orden[1])

                rhythmsp = np.array([mejor], dtype=np.int64)
                pitchsp = np.array([int(np.argmax(pitchsp.reshape(-1)))], dtype=np.int64)
                liftsp = np.array([int(np.argmax(liftsp.reshape(-1)))], dtype=np.int64)
                positionsp = np.array([int(np.argmax(positionsp.reshape(-1)))], dtype=np.int64)
                articulationsp = np.array(
                    [int(np.argmax(articulationsp.reshape(-1)))], dtype=np.int64
                )
                slursp = np.array([int(np.argmax(slursp.reshape(-1)))], dtype=np.int64)

            lift_token = detokenize(liftsp, self.inv_lift_vocab)
            pitch_token = detokenize(pitchsp, self.inv_pitch_vocab)
            rhythm_token = detokenize(rhythmsp, self.inv_rhythm_vocab)
            articulation_token = detokenize(articulationsp, self.inv_articulation_vocab)
            slur_token = detokenize(slursp, self.inv_slur_vocab)
            position_token = detokenize(positionsp, self.inv_position_vocab)

            if rhythmsp.item() == self.eos_token:
                break

            symbol = EncodedSymbol(
                rhythm=rhythm_token[0],
                pitch=pitch_token[0],
                lift=lift_token[0],
                articulation=articulation_token[0],
                slur=slur_token[0],
                position=position_token[0],
            )
            symbols.append(symbol)

            out_lift[0, 0] = liftsp.item()
            out_pitch[0, 0] = pitchsp.item()
            out_rhythm[0, 0] = rhythmsp.item()
            out_articulations[0, 0] = articulationsp.item()
            out_slurs[0, 0] = slursp.item()
        return symbols, margins

    def init_cache(self, cache_len: int = 0) -> tuple[list[NDArray], list[str], list[str]]:
        cache = []
        input_names = []
        output_names = []
        heads = self.config.decoder_heads
        head_dim = self.config.decoder_dim // heads
        for i in range(self.config.decoder_depth * 4):
            if self.fp16:  # the cache needs to be fp16 as well
                cache.append(
                    ort.OrtValue.ortvalue_from_numpy(
                        np.zeros((1, heads, cache_len, head_dim), dtype=np.float16),
                        "cuda" if self.use_gpu else "cpu",
                        self.device_id,
                    )
                )
            else:
                cache.append(
                    ort.OrtValue.ortvalue_from_numpy(
                        np.zeros((1, heads, cache_len, head_dim), dtype=np.float32),
                        "cuda" if self.use_gpu else "cpu",
                        self.device_id,
                    )
                )
            input_names.append(f"cache_in{i}")
            output_names.append(f"cache_out{i}")
        return cache, input_names, output_names


def detokenize(tokens: NDArray, vocab: dict[int, str]) -> list[str]:
    toks = [vocab[tok.item()] for tok in tokens]
    toks = [t for t in toks if t not in ("[BOS]", "[EOS]", "[PAD]")]
    return toks


def get_decoder(config: Config) -> ScoreDecoder:
    """
    Returns Tromr's Decoder
    """
    use_gpu = False
    onnx_transformer = ort.InferenceSession(config.filepaths.decoder_path)
    fp16 = False

    return ScoreDecoder(onnx_transformer, fp16, use_gpu, config=config)
