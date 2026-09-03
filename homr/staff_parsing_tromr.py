from homr.model import Staff
from homr.transformer.configs import Config
from homr.transformer.staff2score import Staff2Score
from homr.transformer.vocabulary import EncodedSymbol
from homr.type_definitions import NDArray


def parse_staff_tromr(
    staff: Staff, staff_image: NDArray, config: Config, second_best_at: int | None = None
) -> tuple[list[EncodedSymbol], list[float], bool]:
    """
    Devuelve (simbolos, margenes_de_confianza, soporta_reintento).

    Los margenes y el flag salen hacia staff_parsing.py, que es quien decide si
    la decodificacion parece haberse desviado y donde conviene reintentar.
    """
    return predict_best(staff_image, staff=staff, config=config, second_best_at=second_best_at)


def predict_best(
    org_image: NDArray, staff: Staff, config: Config, second_best_at: int | None = None
) -> tuple[list[EncodedSymbol], list[float], bool]:
    inference = Staff2Score(config)

    result = inference.predict(org_image, second_best_at=second_best_at)
    if not staff.is_grandstaff:
        result = [r for r in result if r.position != "lower"]
    return result, inference.last_margins, inference.supports_second_best()
