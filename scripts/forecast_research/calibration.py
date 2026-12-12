"""Six registered alternatives to the public win-chance conversion (#312)."""
import hashlib

import numpy as np
import pandas as pd

from . import metrics, panel

MODELS = ("RMSE scale", "Temperature", "Logistic", "Empirical", "Isotonic", "Adaptive")
FAMILY = len(MODELS) * len(panel.SPORT)


def isotonic(wins, counts):
    """Weighted pool-adjacent-violators algorithm for ordered bin rates."""
    stack = []
    for total, n in zip(wins, counts, strict=True):
        stack.append((total, n, 1))
        while len(stack) > 1:
            a, b = stack[-2:]
            if a[0] / a[1] <= b[0] / b[1]:
                break
            stack[-2:] = [(a[0] + b[0], a[1] + b[1], a[2] + b[2])]
    return np.concatenate([np.full(width, total / n) for total, n, width in stack])


def _bins(p):
    return np.minimum((np.abs(p - .5) * 20).astype(int), 9)


def _features(g, sd):
    return metrics.logit(g.p.to_numpy())[:, None] * np.column_stack((
        np.ones(len(g)), 4 / (4 + g.prior) - .5, np.minimum(abs(g.margin) / sd, 3) - 1,
    ))


def predict(train, test, sport):
    if train.empty or test.empty or train.year.max() >= test.year.min():
        raise ValueError("Fit only on earlier complete seasons")
    sd = panel.SD[sport]
    y = train.win.to_numpy()
    m = test.margin.to_numpy()
    residual = (train.actual - train.margin).to_numpy()
    scale = np.sqrt(np.mean(residual**2))
    x = _features(train, sd)
    z = _features(test, sd)
    temperature = metrics.logistic(x[:, :1], y)[0]
    beta = metrics.logistic(train[["margin"]].to_numpy() / sd, y)[0]
    adaptive = metrics.logistic(x, y, penalty=25, center=[1, 0, 0])
    if min(scale, temperature, beta) <= 0:
        raise ValueError("Nonpositive fitted scale")

    # Symmetric residual CDF with midrank ties and Jeffreys half-count smoothing.
    # Match ties in archived hundredths. In binary floats 1 - .9 < .1.
    noise = np.sort(np.rint(100 * np.concatenate((residual, -residual))).astype("<i8"))
    line = np.rint(100 * m).astype("<i8")
    mid = (np.searchsorted(noise, line) + np.searchsorted(noise, line, side="right")) / 2
    empirical = (mid + .5) / (len(noise) + 1)

    pick = train.margin.to_numpy() != 0
    bands = _bins(train.p.to_numpy()[pick])
    success = (train.margin.to_numpy()[pick] > 0) == y[pick]
    centers = .525 + .05 * np.arange(10)
    rates = isotonic(np.bincount(bands, weights=success, minlength=10) + 100 * centers,
                     np.bincount(bands, minlength=10) + 100).clip(.5, 1)
    favorite = rates[_bins(test.p.to_numpy())]
    multiplier = np.divide(z @ adaptive, z[:, 0], out=np.ones(len(z)), where=z[:, 0] != 0)
    predictions = {
        "RMSE scale": panel.chances(m * sd / scale, sport),
        "Temperature": metrics.expit(temperature * z[:, 0]),
        "Logistic": metrics.expit(beta * m / sd),
        "Empirical": empirical,
        "Isotonic": .5 + np.sign(m) * (favorite - .5),
        "Adaptive": metrics.expit(z[:, 0] * multiplier.clip(.35, 2)),
    }
    for name, p in predictions.items():
        if (p.shape != m.shape or not ((0 < p) & (p < 1)).all() or (p[m == 0] != .5).any()
                or ((p - .5) * m < 0).any()):
            raise ValueError(f"Invalid {name} prediction")
    params = dict(n=len(train), scale=scale, temperature=temperature, logistic=beta,
                  adaptive=adaptive.tolist(), rates=rates.tolist(),
                  residuals=hashlib.sha256(noise.tobytes()).hexdigest())
    return predictions, params


def walk(games, sport):
    if (games.empty or not games.year.between(panel.FIRST, panel.LAST[sport]).all()
            or games.year.max() < panel.VALIDATION or games.game_id.duplicated().any()):
        raise ValueError("Invalid study period or duplicate game")
    folds, fits = [], {}
    for year in range(panel.VALIDATION, int(games.year.max()) + 1):
        test = games[games.year == year]
        predictions, fits[year] = predict(games[games.year < year], test, sport)
        folds.append(test.assign(**predictions))
    scored = pd.concat(folds, ignore_index=True)
    expected = games.loc[games.year >= panel.VALIDATION, "game_id"]
    if not np.array_equal(scored.game_id, expected) or scored.game_id.duplicated().any():
        raise ValueError("Unpaired forecast")
    return scored, fits


def advances(loss, brier_change):
    return (loss["mean"] <= -.0005 and brier_change < 0 and loss["wins"] * 3 >= 2 * loss["years"]
            and loss["simultaneous"][1] < 0)
