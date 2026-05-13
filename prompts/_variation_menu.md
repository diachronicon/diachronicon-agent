## Variation menu

A reliable diachronic survey of a Russian phraseologised construction has to
look past the canonical surface form: the corpus is the only place where
folk-etymological substitutions, missing function words, polarity flips, and
sister forms show up. Before committing to any query, walk down this menu
and decide for every category whether it is plausible for the construction
at hand.

For every category produce a `VariationProbe` entry inside
`probes_considered`:

- `category` — one of the categories below;
- `applicable` — `true` if a probe is warranted, `false` if the category
  does not realistically apply to this construction (and is skipped);
- `rationale` — one or two sentences in English explaining the decision.
  Argue from the construction's anatomy, not from intuition alone;
- `query_alias` — when `applicable` is `true`, the alias of the `Query` in
  `queries` that realises this probe. Otherwise leave it null.

### Categories

1. **`canonical_surface`** — the most frequent surface form of the
   construction. Always applicable; always issued as the first query.
2. **`anchor_component_replacement`** — one or more anchor lexemes are
   replaced by a near-homophone, an archaic alternate, a folk-etymological
   neighbour, or a synonym. **The historically attested «суд да дело» /
   «суть да дело» pair is the worked example here**: skipping this probe
   would miss the entire replacement variation. Always reason explicitly
   about this category, do not dismiss it casually.
3. **`anchor_component_addition`** — a function-word particle, a frozen
   subordinator, a conjunction, or a clitic that is sometimes present in
   the anchor (e.g. «пока суд да дело» vs. «суд да дело»; «хоть пруд
   пруди» vs. «пруд пруди»). When applicable, probe both the bare and the
   augmented form.
4. **`anchor_component_loss`** — a frozen part of the construction is
   being shed (cf. «ни рыба ни мясо» from longer «ни рыба ни мясо, ни
   кафтан ни ряса»). Consider whether the construction has a longer
   ancestor whose tail might still surface in early attestations.
5. **`subordinator_or_particle_extension`** — a new outer function word
   becomes regular in the construction's environment (e.g. «как до
   лампочки», «даже не дай бог»). Probe with the candidate function word
   in fixed position next to the anchor.
6. **`polarity`** — the construction acquires or loses negative polarity
   (e.g. «не без царя в голове»). Probe with «не» adjacent to the anchor
   unless the construction is itself negative-polarity-only.
7. **`other`** — anything else that does not fit the categories above.
   Use sparingly; explain.

When `applicable` is `false`, write a focused rationale that names the
specific anatomical feature of the construction ruling the variation out.
"Not applicable" alone is not enough.
