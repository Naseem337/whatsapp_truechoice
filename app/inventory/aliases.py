"""Model-name matching that copes with how customers actually type car names.

"Swift", "maruti swift", "wagonr", "Wagon-R", "XUV 7OO", "crysta" all need to land on the
right cars. Names are compared in a compact form (lower-case letters and digits only),
and business_rules.yaml `model_aliases` maps extra spellings onto a canonical name.
Used by inventory search now and by the alert matcher (step 10).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

_NON_ALNUM = re.compile(r"[^a-z0-9]")


def compact(name: str) -> str:
    """'Wagon-R ' -> 'wagonr', 'XUV 700' -> 'xuv700'."""
    return _NON_ALNUM.sub("", name.lower())


def _distance(a: str, b: str, cap: int) -> int:
    """Edit distance (insert, delete, replace), stopping early once it is over `cap`."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
        if min(row) > cap:
            return cap + 1
    return row[-1]


def closest_model(word: str, names: Iterable[str]) -> str | None:
    """The stock model a misspelled word means: 'endevour' / 'endeavor' -> 'Endeavour', 'fortunar' ->
    'Fortuner' (live 2026-12-24: one wrong letter found no car, so the bot said it wasn't in stock).

    Kept tight so ordinary words never turn into cars: the word has 6+ letters, the same first two letters
    as the model word, at most 1 letter off (2 for 8+ letters), and only one model word is that close.
    `names` are stock model names; each word of 6+ letters in them is a candidate.
    """
    key = compact(word)
    if len(key) < 6 or not key.isalpha():
        return None
    cap = 2 if len(key) >= 8 else 1
    best: dict[str, int] = {}
    for name in names:
        for part in name.split():
            cand = compact(part)
            if len(cand) < 6 or cand[:2] != key[:2]:
                continue
            if cand == key:
                return part
            dist = _distance(key, cand, cap)
            if dist <= cap and dist <= best.get(part.lower(), cap + 1):
                best[part.lower()] = dist
    if not best:
        return None
    low = min(best.values())
    winners = [p for p, d in best.items() if d == low]
    if len(winners) != 1:
        return None
    return next(part for name in names for part in name.split() if part.lower() == winners[0])


class ModelAliases:
    """canonical name -> spellings, e.g. {"innova crysta": ["crysta", "innova"]}.

    A spelling may belong to several canonicals ("swift dzire" is listed under both
    swift and dzire); a query using it then matches either model.
    """

    def __init__(self, aliases: Mapping[str, list[str]] | None = None) -> None:
        self._lookup: dict[str, set[str]] = {}
        for canonical, spellings in (aliases or {}).items():
            target = compact(canonical)
            for spelling in [canonical, *spellings]:
                self._lookup.setdefault(compact(spelling), set()).add(target)

    def resolve(self, name: str) -> set[str]:
        """Compact forms a name may refer to: itself plus any canonical names."""
        key = compact(name)
        return {key, *self._lookup.get(key, ())} if key else set()

    def car_matches(self, make: str, model: str, variant: str, wanted: str) -> bool:
        """Does the customer's `wanted` name refer to this car?

        True if the names resolve to a common canonical model, or if any resolved form
        appears inside "make model variant" (so "maruti" or "swift vxi" also match).
        """
        names = self.resolve(wanted)
        if not names:
            return True
        if names & self.resolve(model):
            return True
        full = compact(f"{make} {model} {variant}")
        return any(n in full for n in names)
