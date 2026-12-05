"""Fixed, deterministic logistic baseline for offline evaluation."""

from collections.abc import Sequence
from math import exp, fsum, isfinite
from statistics import mean, pstdev

from solana_quant.screening.config import NUMERIC_FIELDS, is_number

from .bridge import ENTRY_FEATURES
from .types import Decision, DecisionRequest

FEATURES = tuple(sorted(ENTRY_FEATURES & (NUMERIC_FIELDS | {"price_usd"})))


def _values(request: DecisionRequest) -> tuple[float | None, ...]:
    features = request.state["features"]
    values = []
    for field in FEATURES:
        observation = features.get(field, {})
        value = observation.get("value")
        try:
            numeric = float(value) if is_number(value) and observation.get("reason") is None else None
        except OverflowError:
            numeric = None
        values.append(numeric if numeric is not None and isfinite(numeric) else None)
    return tuple(values)


def _sigmoid(score: float) -> float:
    if score >= 0:
        return 1 / (1 + exp(-score))
    odds = exp(score)
    return odds / (1 + odds)


class LogisticBackend:
    """Fit population standardization and L2-regularized weights on eligible train rows."""

    features = FEATURES

    def __init__(self, train: Sequence[tuple[DecisionRequest, int]]) -> None:
        rows = [(_values(request), label) for request, label in train]
        columns = zip(*(values for values, _ in rows), strict=True) if rows else [()] * len(FEATURES)
        observed = [[value for value in column if value is not None] for column in columns]
        self.means = tuple(mean(column) if column else 0.0 for column in observed)
        self.scales = tuple((pstdev(column) or 1.0) if column else 1.0 for column in observed)
        design = [(self._vector(values), label) for values, label in rows]
        # Zero initialization makes the full-batch algorithm independent of RNG state.
        weights = [0.0] * (1 + 2 * len(FEATURES))
        if design:
            for _ in range(500):
                errors = [_sigmoid(fsum(w * x for w, x in zip(weights, row, strict=True))) - label
                          for row, label in design]
                for i, weight in enumerate(weights):
                    gradient = fsum(error * row[i] for error, (row, _) in zip(errors, design, strict=True))
                    # Mean log loss plus 0.5 * lambda * squared weights, excluding the intercept.
                    weights[i] -= 0.1 * (gradient / len(design) + (weight if i else 0))
        self.weights = tuple(weights)

    def _vector(self, values: tuple[float | None, ...]) -> tuple[float, ...]:
        standardized = (
            (value - center) / scale if value is not None else 0.0
            for value, center, scale in zip(values, self.means, self.scales, strict=True)
        )
        return (1.0, *standardized, *(float(value is None) for value in values))

    def decide(self, request: DecisionRequest) -> Decision:
        score = fsum(w * x for w, x in zip(self.weights, self._vector(_values(request)), strict=True))
        p = _sigmoid(score)
        return Decision(
            "enter" if p >= 0.5 else "skip", {"enter": p, "skip": 1 - p},
            "logistic", "logistic-v1", "ok", 1, 0.0, 0, 0.0, None,
        )
