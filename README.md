# Diachronicon Agent

This is a small multi-step agent that drafts a Diachronicon entry for one
Russian phraseologised construction from the Russian National Corpus. It
talks to the corpus through the [`rnc_mcp`](https://github.com/Futyn-Maker/rnc_mcp)
server, splits the work across several short LLM calls with deterministic
Python between them, and writes a Russian-language Markdown report next
to the full audit trail of everything the model saw and produced.

The agent is part of our broader effort to automate diachronic markup of
Russian idiomatic constructions; see the
[experiments repository](https://github.com/diachronicon/diachronicon-experiments)
for the monolithic-prompt baselines this pipeline replaces.

## Pipeline

The pipeline runs six logical passes. Three of them call the model;
the other three are pure Python.

**Step 1 — query planning** (LLM). Takes the construction's surface
form, an optional formula hint and free-form notes from the
annotator, and returns a `QueryPlan` of up to three semantic queries
plus a homonymy note. The planner is told to consider anchor
replacements, function-word extensions and other variations
explicitly, so it covers more than the canonical surface form.

**Step 2 — bulk retrieval** (Python). Fans each query out across
every configured corpus, deduplicates the merged result by a content
hash that is stable across corpora and across re-bolded snippets,
runs a balanced stratified down-sample, and assigns short sequential
`example_id`s. Output: an `ExampleList` and a `Stats` object
(per-decade histogram, anchor-component frequency, chronological
gaps).

**Step 3 — stage analysis** (LLM). Reads the merged sample as a
compact markdown table, drafts a list of stages (one change per
stage), names a homonymy criterion, points at the supporting example
ids, and pins a first and a last attestation for each stage. May
also propose a small number of targeted follow-up queries when the
sample is incomplete.

**Step 4 — targeted retrieval** (Python, conditional). Runs the
follow-up queries with the same machinery as Step 2 and threads the
new attestations into the pool. Examples that already existed under
a Step 2 id keep that id; genuinely new ones get fresh ids. The step
returns the merged pool, updated stats, and the full list of
passages its queries surfaced.

**Step 5 — consolidation** (LLM). Takes the Step 3 draft together
with the projection of all examples that any stage actually
references (plus the Step 4 follow-up examples), and applies a fixed
set of review rules: split sem+synt drafts, enforce the threshold
for "occasional", route wordplay and bare-«не» negations to special
cases, validate the typology triple, rewrite formulas that merely
restate the canonical anchor, and re-pick first/last attestations
when the model finds an earlier or later genuine candidate inside
the projection. The chronological monotonicity invariant
(`first(B) ≥ first(A)` when B follows A) is checked here.

**Step 6 — render** (Python). Renders the final Russian Markdown
report from the final stages, special cases and homonymy note, plus
a summary table. A separate `diachronicon render <run_dir>` command
re-renders the same report from saved JSON without re-calling the
model.

## Setup

Python 3.11 or newer. We use `uv`; `pip` works just as well.

```bash
git clone https://github.com/diachronicon/diachronicon-agent
cd diachronicon-agent
uv venv && source .venv/bin/activate
uv pip install -e .
```

Copy `.env.example` to `.env` and fill in:

- `MCP_URL` — the URL of a running `rnc_mcp` server.
- `RNC_API_TOKEN` — your RNC token from
  [ruscorpora.ru/accounts/profile/for-devs](https://ruscorpora.ru/accounts/profile/for-devs).
- API keys for whichever model providers you plan to use.

Copy `configs/models.toml.example` to `configs/models.toml` and
declare at least one model alias. Each alias names a provider
(`anthropic`, `google`, `openai` — the OpenAI client also covers
DeepSeek, OpenRouter and other OpenAI-compatible endpoints through
`base_url`), the model id, the env var that holds its API key, and
an optional `extra` table whose entries are passed through to
Pydantic AI's `ModelSettings`. That is where you put
`anthropic_thinking`, `google_thinking_config`,
`openai_reasoning_effort`, `extra_body`, `temperature`, and so on.

The `[assignments]` block at the bottom of the file maps each step
to an alias. A `default` entry covers any step that is not listed
explicitly; per-step overrides let you point heavier work at a
stronger model and the cheaper steps at a smaller one.

`configs/pipeline.toml` holds the run-wide knobs that we do not
expect to vary often: which corpora to query, per-query and total
example caps, the sampler seed, whether follow-ups are enabled, the
minimum-examples threshold for a stage, and the chronological-gap
threshold that motivates a follow-up query.

## Running

The CLI ships under the `diachronicon` entry point.

```bash
diachronicon analyse "до лампочки"
diachronicon analyse "суд да дело" --formula-hint "VP пока суд да дело"
diachronicon analyse "конь не валялся" --notes "проверить отрицание как стадию"
```

`--quiet` suppresses the live event stream and only prints the
summary table at the end.

Two helpers operate on a completed run directory:

```bash
diachronicon render runs/do-lampochki/2026-05-19T12-00-00
diachronicon trace  runs/do-lampochki/2026-05-19T12-00-00
```

`render` re-runs Step 6 on the saved JSON — useful when the template
changes and you want to refresh the report without re-calling the
model. `trace` pretty-prints `events.jsonl` to the terminal.

## Output

Every run lands in `runs/<construction-slug>/<UTC-timestamp>/`. The
most interesting file is `report.md`. The rest of the directory is
the audit trail.

The full event stream — every system and user prompt, every model
chunk (text and thinking, including redacted thinking signatures
where the provider returns them), every MCP tool call with its
arguments and result counts, every token-usage block — is recorded
verbatim in `events.jsonl`. `trace` is the friendliest way to read
it; `jq` works fine if you prefer.

Per-step structured outputs are saved alongside as plain JSON:
`construction.json`, `query_plan.json`, `examples.json` (the merged
deduped sample handed to the model), `examples_raw.json` (the
pre-dedupe retrieval pool — useful for verifying that dedupe is
collapsing what it should), `stats.json`, `candidate_stages.json`,
`followup_queries.json`, and, if follow-ups ran,
`examples_raw_step4.json`, `followup_examples.json` and the updated
`examples.json` / `stats.json`. The final consolidation lands in
`final_stages.json`. `config.json` is a redacted snapshot of the
configuration the run used.
