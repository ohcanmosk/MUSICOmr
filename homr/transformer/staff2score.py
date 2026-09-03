import os
from time import perf_counter

import numpy as np
from kivy.utils import platform

from homr.simple_logging import eprint
from homr.transformer.configs import Config
from homr.transformer.vocabulary import EncodedSymbol
from homr.type_definitions import NDArray

from homr.transformer.tromr import get_tromr


class Staff2Score:
    """
    Inference class for Tromr. Use predict() for prediction
    """

    def __init__(self, config: Config) -> None:
        self.config = config
        self.model = get_tromr(config=config)

        if not os.path.exists(self.config.filepaths.rhythmtokenizer):
            raise RuntimeError(
                "Failed to find tokenizer config" + self.config.filepaths.rhythmtokenizer
            )  # noqa: E501

    def supports_second_best(self) -> bool:
        """Si el backend puede reintentar por la segunda mejor opcion."""
        return bool(getattr(self.model, "supports_second_best", lambda: False)())

    @property
    def last_margins(self) -> list[float]:
        """Confianza por paso de la ultima inferencia (ver ScoreDecoder.generate)."""
        return list(getattr(self.model, "last_margins", []))

    def predict(self, image: NDArray, second_best_at: int | None = None) -> list[EncodedSymbol]:
        """
        Inference an image (NDArray) using Tromr.

        `second_best_at` fuerza, en ese paso de la decodificacion, el segundo
        token de ritmo mas probable en vez del primero (ver
        ScoreDecoder.generate). Solo tiene efecto si supports_second_best().
        """
        x = _transform(image=image)

        t0 = perf_counter()
        out = self.model.run(x, second_best_at=second_best_at)
        eprint(f"Inference Time Tromr: {perf_counter() - t0}")

        return out


class ConvertToArray:
    def __init__(self) -> None:
        self.mean = np.array([0.7931]).reshape(1, 1, 1)
        self.std = np.array([0.1738]).reshape(1, 1, 1)

    def normalize(self, array: NDArray) -> NDArray:
        return (array - self.mean) / self.std

    def __call__(self, image: NDArray) -> NDArray:
        arr = np.array(image) / 255
        arr = arr[np.newaxis, np.newaxis, :, :]
        return self.normalize(arr).astype(np.float32)


_transform = ConvertToArray()


def test_transformer_on_image(path_to_img: str) -> None:
    """
    Tests the transformer on an image and prints the results.
    Args:
        path_to_img(str): Path to the image to test
    """
    from PIL import Image  # noqa: PLC0415

    model = Staff2Score(Config())
    image = Image.open(path_to_img)
    out = model.predict(np.array(image))
    eprint(out)


if __name__ == "__main__":
    import sys

    test_transformer_on_image(sys.argv[1])
