# Observability and regression tests

Code: [`src/lab/observability`](../src/lab/observability), [`storage/traces.py`](../src/lab/storage/traces.py),
[`evaluation/compare.py`](../src/lab/evaluation/compare.py). Settings: [`config/gate.yaml`](../config/gate.yaml)

## The problem

"The assistant gave me a strange answer yesterday." Which documents did it see? Which model answered, with which
prompt? Did a guardrail remove something? Without records, nobody can say, and asking again may give another answer.

There are two sides to this. **Observability** explains a single request after it happened. **Regression tests** notice
that a change makes many requests worse, before anybody sees them.

## Traces

Every request writes a trace: a list of steps, each with a start, a duration and a few facts.

```
$ uv run lab trace trc_d02aff572292edfd
Who is the CEO of Ferrowick Instruments?
I could not find this in the provided documents.

ok, pipeline baseline, config c27a0f76b31b
       0 ms  retrieve  197 ms  mode=dense, index_id=f95ddd053b4a, candidates=20, dropped_by_permission_check=0
       1 ms    embed_question  82 ms  model=embeddinggemma-2:270m-q8_0-text
      83 ms    search_dense  113 ms  found=20
     197 ms  assemble_context  0 ms  used=5, dropped=0, characters=2362
     198 ms  generate  3717 ms  model=mimo-v2.6:9b-q4_K_M, prompt=rag_answer.v1, finish_reason=stop, prompt_tokens=676, ...
    3915 ms  check_answer  0 ms  cited=[], invalid=[], findings=[]
```

The trace also has the user, the model and why it was chosen, the sources, the reactions of the guardrails, the answer,
errors, and the `config_id`. This last one is a hash of all settings, the prompt and the models. So it shows at once
whether two answers came from exactly the same configuration.

Four rules:

- **Traces are always saved**, also when the request failed or the user closed the window.
- **They are redacted first.** Card numbers, bank accounts, keys, e-mail addresses and telephone numbers with a country
  code are replaced before anything is written. Names and national telephone numbers are not recognised.
- **Deleted means deleted.** When a document is deleted, answers that were written with it disappear from the traces.
- **Everybody sees only their own traces.** Totals are visible for operators and contain no questions and no names.

The model of steps is the same as in OpenTelemetry. The project has its own implementation, because that takes about 60
lines and shows how tracing works. Exporting to an OpenTelemetry collector would be the first thing to add for a real
system.

### Explaining one strange answer

The id of the trace stands below every answer, and `lab trace` lists the latest requests. Then go from top to bottom:

| Step | What to look for |
|---|---|
| `check_question` | Did a guardrail change or stop the question? |
| `retrieve` | Is the right passage among the sources at all? If not, it is a matter of the search or of permissions. The inspector lists their ids and scores, `lab trace` does not |
| `check_sources` | Did a guardrail remove a passage? |
| `assemble_context` | If `dropped` is above 0, not everything fitted into the prompt |
| `route` | Which model was chosen, and why? |
| `look_in_cache` | Is it an old answer? |
| `generate` | If `finish_reason` is `length`, the answer was cut off |
| `check_answer` | Does it cite sources that do not exist? What did the guardrails change? |

Does the same question give another answer today? Compare the two `config_id`s. If they differ, somebody changed a
setting, a prompt or a model in between.

## Totals

The dashboard shows volume, median and P95 of the duration, use of the models, refusals, reactions of the guardrails,
errors, and what came out of the evaluations. The last one comes from the saved test runs. Everything else is calculated
from the traces when the page is opened, so there is no second set of counters that could disagree with them.

Note what is missing: "quality of the answers in real use". Nobody knows the right answer to a real question. What can
be watched are signals such as refusals, answers without citations, numbers that are in no source, and the results of
regular test runs.

## Regression tests

```mermaid
flowchart LR
    change[Change a prompt, a model<br/>or a setting] --> run[Ask all golden questions]
    run --> compare[Compare with the baseline,<br/>question by question]
    compare --> pass[0: pass]
    compare --> worse[3: worse]
    compare --> unclear[4: cannot tell]
    base[(evaluation/baselines/*.json<br/>in version control)] --> compare
```

```bash
uv run lab eval gate                                      # quality of the default pipeline
uv run lab eval gate --retrieval-only                     # only the search, takes seconds
uv run lab security gate                                  # the attacks
```

The numbers are exit codes. Errors end with 1 and mistyped options with 2, so a job can tell a worse system from a gate
that did not run.

The baseline is a file in version control. Improving something on purpose means committing a new baseline, so the review
shows the change and its effect together.

The report names what matters: the settings that changed, every metric with its interval, and each question that broke
or got fixed. One metric decides per kind, set in `gate.yaml`. If ten metrics could each stop a release, one of them
would do so by luck almost every week.

For a CI system without a GPU, the search is the best candidate. It needs only the embedding model of 300 MB, and it
notices when the right passages are no longer found. It does not notice everything. With passages of 500 or 2,000
characters instead of 1,000, the gate passes too, because the search is just as good. And a filter that shows too much
does not lower the recall, so permissions need tests of their own.
[The CI of this project](../.github/workflows/ci.yml) runs the gate for every pull request and every push to `main`, and
shows the comparison in its summary. Its processor is not the one that measured the baseline, so it
[tolerates a little more](evaluation.md#seven-mistakes-in-the-measuring-instrument).

## Try it

```bash
uv run lab ask "What does E-2003 mean?"
uv run lab trace                          # the latest requests, each with its id
uv run lab trace <id>                     # one of them, step by step
uv run lab eval compare baseline hybrid   # the latest runs of two pipelines, or any two by their ids
```

Then change `top_k` to 1 in a copy of `config/pipelines/baseline.yaml` and run the gate for retrieval with it.

## Decisions and alternatives

| Decision | Alternatives | Reason |
|---|---|---|
| Own traces in SQLite | Langfuse, Phoenix, OpenTelemetry with Jaeger | They are good, and each is another service to run. This is a laptop |
| Calculate totals from traces | Prometheus counters | One source of truth. It would not scale to millions of requests |
| Compare question by question | Compare averages | Much more sensitive with few questions |
| "Cannot tell" is a result of its own | Pass or fail | With few questions, an honest gate must be able to say that |

## What can go wrong

- **Logs become a data leak.** They often contain more than the database and are protected less.
- **A baseline from another computer.** Times are not comparable, and the gate therefore ignores them.
- **Only averages are watched.** If a tenth of the users wait 30 seconds, the average still looks acceptable.
- **The test set gets old.** Failures from real use should become new test cases.

## Limitations

- Traces stay until somebody deletes them. A real system needs a deletion period.
- There are no alarms.
- Judgements of the judge model exist only for test runs, not for live requests.

## Questions an interviewer may ask

**What do you record for a request to a language model?** Everything needed to repeat it: configuration, sources, model
and settings. Then the times of each step, tokens, reactions of guardrails, and the result.

**How do you test a system whose answers vary?** Fix what can be fixed: temperature 0, a seed, exact model weights. Then
judge many answers by their properties, and treat the result as a measurement with an uncertainty.

**What would you alert on?** Error rate, P95 of the time to first token, refusals, and guardrail reactions, each
compared with the usual value. Then a daily test run for quality.
