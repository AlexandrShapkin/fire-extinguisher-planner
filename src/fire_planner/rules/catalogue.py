from dataclasses import dataclass
import re
from fire_planner.cad.diagnostics import CadFailure


@dataclass(frozen=True)
class Rank:
    number: int
    letters: frozenset[str]
    def __str__(self): return f"{self.number}{''.join(sorted(self.letters))}"


@dataclass(frozen=True)
class ExtinguisherModel:
    model_id: str
    certified: bool
    ranks: tuple[str, ...]
    agents: tuple[str, ...] = ()
    fire_classes: frozenset[str] = frozenset()
    source_ref: str | None = None


def parse_rank(text: str) -> Rank:
    match = re.fullmatch(r"(\d+)([A-F]+)", text)
    if not match:
        raise CadFailure("CATALOGUE_RANK_INVALID", "Malformed extinguisher rank")
    return Rank(int(match.group(1)), frozenset(match.group(2)))


def rank_satisfies(required: str | Rank, offered: str | Rank) -> bool:
    req, got = (parse_rank(required) if isinstance(required, str) else required,
                parse_rank(offered) if isinstance(offered, str) else offered)
    return req.letters <= got.letters and all(got.number >= req.number for _ in req.letters)


def compatible_models(models, required_rank, required_classes=None):
    """Match models covering all required classes.

    A legacy single-class string is treated as ``frozenset({class})``.
    """
    if required_classes is None:
        raise CadFailure("CATALOGUE_CLASSES_REQUIRED", "Required fire classes are required")
    if isinstance(required_classes, str):
        required_classes = frozenset({required_classes})
    required_classes = frozenset(required_classes)
    if not required_classes:
        raise CadFailure("CATALOGUE_CLASSES_REQUIRED", "Required fire classes are required")
    result = []
    for model in models:
        if (model.certified and model.source_ref and required_classes <= model.fire_classes
                and any(rank_satisfies(required_rank, rank) for rank in model.ranks)):
            result.append(model)
    return tuple(sorted(result, key=lambda m: m.model_id))
