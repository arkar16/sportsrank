"""CollegeFootballData-only, checksummed evidence consumed by the public watch guides."""

from dataclasses import dataclass
from functools import cached_property, lru_cache
from hashlib import sha256
import json
from itertools import accumulate
from pathlib import Path

from .sparse_excitement import MarginPool

DATA = Path(__file__).with_name("cfbd_excitement")


def period_ends(home, away, final):
    """Verify per-period points against the official final and each overtime boundary."""
    if (not isinstance(home, list) or not isinstance(away, list) or len(home) != len(away)
            or len(home) < 4 or any(type(v) is not int or v < 0 for v in home + away)
            or (sum(home), sum(away)) != tuple(final)):
        return ()
    ends = tuple(zip(accumulate(home), accumulate(away)))
    return ends if all(h == a for h, a in ends[3:-1]) else ()


def quarter_features(final, ends):
    home, away = final
    sign = 1 if home > away else -1
    return [abs(home - away), home + away, *[sign * (h - a) for h, a in ends[:3]]]


class QuarterReference:
    """The qualified 50-neighbor estimator used in the reserved-season evaluation."""

    def __init__(self, train):
        import numpy as np

        self.pools = {}
        for ot in (False, True):
            group = [r for r in train if r[3] == ot]
            if not group:
                raise ValueError("insufficient qualified football training games")
            matrix = np.asarray([r[1] for r in group], dtype=float)
            width = np.maximum(1, np.percentile(matrix, 75, axis=0) - np.percentile(matrix, 25, axis=0))
            self.pools[ot] = matrix, width, np.asarray([r[2] for r in group]), {r[0]: i for i, r in enumerate(group)}

    def estimate(self, gid, final, ends):
        import numpy as np

        matrix, width, targets, indices = self.pools[len(ends) > 4]
        distances = np.sum(((matrix - quarter_features(final, ends)) / width) ** 2, axis=1)
        if gid in indices:
            distances[indices[gid]] = np.inf
        k = min(50, len(distances) - int(gid in indices)) - 1
        cutoff = np.partition(distances, k)[k]
        selected = targets[distances <= cutoff]
        return float(selected.mean()), len(selected)


def fingerprint(year, key, final):
    return sha256(
        json.dumps([year, *key[:4], *final], ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass
class FootballEvidence:
    policy: dict
    root: Path

    @cached_property
    def quarters(self):
        extra = json.loads((self.root / "quarter-features-v1.json").read_bytes())
        train = [(gid, [margin, *features], drama, ot) for (gid, margin, drama, ot), features
                 in zip(self.policy["margin_reference"], extra, strict=True)]
        if sha256(json.dumps(train, separators=(",", ":")).encode()).hexdigest() != self.policy["frozen_sha256"]:
            raise ValueError("football quarter features differ from the reserved-season reference")
        return QuarterReference(train)

    @cached_property
    def final_pools(self):
        training = self.policy["margin_reference"]
        return {
            ot: MarginPool(
                (gid, margin, drama + 2 * known)
                for gid, margin, drama, known in training
                if ot is None or known == ot
            )
            for ot in (None, False, True)
        }

    @cached_property
    def tie_pool(self):
        return MarginPool(self.policy["regulation_ties"])

    def season(self, year):
        digest = self.policy["seasons"].get(str(year))
        if digest is None:
            return {}
        blob = (self.root / f"{year}.json").read_bytes()
        if sha256(blob).hexdigest() != digest:
            raise ValueError(f"CollegeFootballData evidence changed for {year}")
        return json.loads(blob)

    @property
    def tiers(self):
        return ("final", "quarter") if self.policy["quarter_qualified"] else ("final",)


@lru_cache(maxsize=1)
def load():
    data = json.loads((DATA / "policy.json").read_bytes())
    if (
        data.get("provider") != "CollegeFootballData"
        or data.get("training") != [2024, 2026]
        or data.get("reserved") != 2025
    ):
        raise ValueError("incompatible football excitement reference")
    cohort = json.loads((DATA / "reference-members-v1.json").read_bytes())
    if (data["frozen_sha256"] != cohort["sha256"] or
            {r[0] for r in data["margin_reference"]} != set(cohort["members"])):
        raise ValueError("football reference differs from the confirmed cohort")
    metrics = data["quarter"]
    if data["quarter_qualified"] != (
        metrics["mae"] <= 5 and abs(metrics["bias"]) <= 2 and metrics["spearman"] >= 0.90
    ):
        raise ValueError("football quarter validation disagrees with release criteria")
    return FootballEvidence(data, DATA)
