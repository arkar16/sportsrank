---
status: accepted
---

# Split football ratings into inherited and earned points

Old Money (`/cfb/old-money`) shows how much of a football CORS rating is left from
the preseason. It has no role in ratings, spreads, uncertainties or game impacts.
[ADR-0029](0029-adopt-kalman-two-scale-football-cors-v1.md) still defines the model.

`replay_seasons(..., track_sources=True)` fills `SeasonReplay.rating_sources`.
The default is off, and every other output is identical either way.

A weekly fit is linear in the state once its robust weights and credited margins
are fixed: `posterior mean = G @ prior mean + K @ margins`, where
`G = cov_after @ inv(cov_before)`. Inherited points start as the centered
preseason ratings, including the FCS and other-opponent means, and pass through
each week's `G`. Earned points are the rest. Both are measured from the FBS
average, so they add up to the unrounded rating. In a week with a capped FCS
blowout ([ADR-0032](0032-limit-football-credit-for-fcs-blowouts.md)), the shared
FCS mean takes its split from the uncapped fit, as its value does. Own prior
weight is a team's diagonal entry in the same centered map.

The split keeps the weights and ceilings CORS used, and those depend on the
preseason ratings. Earned points are not a rating from a model with no prior.

The optional v3 archive table `rating_sources` holds both values in
ten-thousandths. Football updates write the active season. Past seasons need one
`python -m web.archive backfill-cfb-sources --db PATH` on a staged archive. The
backfill stops if any stored rating differs from its replay. The
[serving export](0033-serve-dynamic-html-from-sqlite.md) copies the table when
it exists. Navigation and the sitemap list the page only when it has rows.

## Basketball is a follow-up

Basketball has no split yet, for three reasons:

- Since CORS v1.1.0, D-I games mix margin and winner evidence
  ([ADR-0031](0031-weight-basketball-outcomes-by-pregame-spread.md)). The winner
  term enters as a score around the expected margin, so it can be written as a
  fixed margin or as a fixed step. The two give different inherited points for
  the same rating. The site would have to choose one and explain it.
- The league home edge is part of the state, so its preseason value needs a
  third column.
- Corrected seasons keep some rankings as issued. A replay does not reproduce
  those rows, so rating minus inherited would not be exact there.
