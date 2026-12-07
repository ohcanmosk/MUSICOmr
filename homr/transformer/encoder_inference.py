from time import perf_counter

import numpy as np

from globals import appdata
from homr.transformer.configs import default_config
from homr.type_definitions import NDArray

encoder = None


class Encoder:
    def __init__(self, model_path: str | None = None) -> None:
        """
        Encoder de un solo archivo. Acepta los dos formatos:

          - .onnx  (modelo 617 en adelante): se corre con onnxruntime.
          - .tflite (modelo 414 y anteriores): se corre con LiteRT/TensorFlow.

        Se elige por la extension para poder volver a un modelo viejo sin tocar
        codigo (ver homr/transformer/configs.py).
        """
        self.model_path = model_path or default_config.filepaths.encoder_path
        self.is_onnx = self.model_path.endswith(".onnx")
        if self.is_onnx:
            import onnxruntime as ort  # noqa: PLC0415

            options = ort.SessionOptions()
            options.intra_op_num_threads = int(getattr(appdata, "threads", 0) or 0)
            self.session = ort.InferenceSession(
                self.model_path, options, providers=["CPUExecutionProvider"]
            )
            self.input_name = self.session.get_inputs()[0].name
        else:
            from homr.inference_engine import TensorFlowModel  # noqa: PLC0415

            self.encoder = TensorFlowModel(self.model_path)

    def generate(self, x: NDArray) -> NDArray:
        t0 = perf_counter()
        if self.is_onnx:
            out = self.session.run(None, {self.input_name: x.astype(np.float32)})[0]
        else:
            out = self.encoder.run(x)
        t1 = perf_counter()

        print(f"Inference time of Encoder: {round(t1 - t0, 3)}s")

        return out.astype(np.float32)
