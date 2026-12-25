# LocalAI Reliability Lab

[![CI](https://github.com/bajpaisushil/mini_AI-prodlevel/actions/workflows/ci.yml/badge.svg)](https://github.com/bajpaisushil/mini_AI-prodlevel/actions/workflows/ci.yml)
![Python 3.13](https://img.shields.io/badge/python-3.13-blue)
![Licence: MIT](https://img.shields.io/badge/licence-MIT-green)

A question-answering system for company documents that runs entirely on a laptop, together with the tools to find out
whether it can be trusted: evaluation, attacks, guardrails, model routing, benchmarks and tracing.

**No cloud, no API keys, no cost.** Models run in [Ollama](https://ollama.com), documents never leave the computer.

**[Open the online demo](https://localai-reliability-lab.vercel.app)** to look around without installing anything. It is
the web interface with recorded answers.

![The playground with two pipelines side by side](docs/images/playground.png)

*One question, two models. The large one calculates correctly and needs 12 seconds. The small one answers after 3.8
seconds, cites its source, and is wrong. How often does that happen, and can a program notice it?*

Most RAG demos end when the first answer looks good. This project starts there. Is the answer right? How often? Did the
last change make it better or worse? What happens when a document contains hidden orders? Who may see which answer? Each
of these questions gets a number, an uncertainty, and a way to look at the failures.

## What is inside

| Module | What it does | Read more |
|---|---|---|
| Search and answers | PDF, Markdown and text; semantic, keyword and hybrid search; reranking; verified citations; permissions in the query | [rag.md](docs/rag.md) |
| **Evaluation** | 100 golden questions, search and answer metrics in plain Python, a calibrated judge model, DeepEval and RAGAS as a cross-check, comparisons with confidence intervals | [evaluation.md](docs/evaluation.md) |
| Security | 39 attacks in ten categories, such as injection, jailbreaks, poisoned documents and leaks between users, plus 12 honest questions that only look like attacks | [security.md](docs/security.md) |
| Guardrails | Configurable checks on question, sources and answer, with measured true and false alarms | [security.md](docs/security.md#guardrails) |
| Model routing | Easy questions to a small model, with fallback, and an honest test of whether that helps | [routing.md](docs/routing.md) |
| Speed | Benchmark for cold start, time to first token, P95, memory and heat; exact and semantic caching | [performance.md](docs/performance.md) |
| Observability | A trace for every request, totals, and a gate for CI that knows pass, worse and *cannot tell* | [observability.md](docs/observability.md) |
| Web interface | Eleven pages: playground, pipeline inspector, evaluation lab, judge studio, security lab and more | [below](#the-web-interface) |

How it all fits together is in [architecture.md](docs/architecture.md).

## Quickstart

**Only want to look around?** Open the [online demo](https://localai-reliability-lab.vercel.app), or run `make demo` in a
clone of this repository. That needs nothing but Node.js: no models, no Python. [How the demo works](docs/online-demo.md)

For the real thing you need a Mac with Apple silicon (macOS 14 or newer) or Linux (on Windows: WSL), with at least 8 GB of memory, and:

- [Ollama](https://ollama.com/download), which runs the models. Tested with version 0.40
- [uv](https://docs.astral.sh/uv/getting-started/installation/), which installs Python and all packages
- [Node.js](https://nodejs.org) 22.22 or newer, to build the web interface

```bash
git clone https://github.com/bajpaisushil/mini_AI-prodlevel.git
cd mini_AI-prodlevel
make install     # installs everything, downloads the models, loads the sample documents
make run         # http://127.0.0.1:8000
```

`make install` runs these steps, in case you prefer to do them one by one:

```bash
uv sync                                    # Python packages, and Python itself if needed
cd web && npm ci && npm run build && cd .. # the web interface
uv run lab setup                           # models, sample documents and recorded test runs
```

`uv run lab doctor` checks the installation and says how to fix what is missing.

The web interface has something to show from the first minute: the test runs behind the [results below](#what-came-out)
come with the project. They are marked as recorded on another computer, and your own runs take their place.

**Which models?** `lab setup` looks at the memory of your computer and chooses:

| Memory | Pipeline | Models | Download |
|---|---|---|---|
| 16 GB or more | `everyday` | mimo-v2.6 9B for answers, EmbeddingGemma 2 for search | 6.9 GB |
| 8 GB | `light` | qwen3.5 2B for answers, EmbeddingGemma 2 for search | 2.3 GB |

`uv run lab setup --pipeline light` forces the small one, and `LAB_DEFAULT_PIPELINE=light` in a `.env` file makes it the
default. `uv run lab setup --all` downloads all models: both for answers, the judge (2.2 GB) and a second one for search
(0.3 GB). A GPU helps but is not required. To use any other model from Ollama, add it to
[`models.yaml`](config/models.yaml) and name it in a file under [`config/pipelines`](config/pipelines).

<details>
<summary>With Docker instead</summary>

Ollama still has to run on the computer itself, because a container on a Mac cannot use the GPU.

```bash
docker compose run --rm lab lab setup
docker compose up
```

A container only sees the memory given to Docker, so `lab setup` often chooses `light` there, even on a computer with 16
GB. To get the large model, write `LAB_DEFAULT_PIPELINE=everyday` into a `.env` file before the first command.

On Linux, Ollama must also accept connections from containers: start it with `OLLAMA_HOST=0.0.0.0`, and make sure that a
firewall keeps others out.
</details>

## A tour in ten minutes

The sample documents belong to an invented company that makes temperature sensors. Some are only for certain people.

```bash
uv run lab ask "How quickly must a SEV1 incident be acknowledged?"
uv run lab ask "What does a senior engineer earn?" --user bruno      # in the People team, gets an answer
uv run lab ask "What does a senior engineer earn?" --user alice      # an engineer, does not
uv run lab ask "Who is the CEO?"                                     # not in the documents, so it says so
```

Then in the web interface:

1. **Playground**: ask the same question with `baseline` and `guarded` (with 8 GB of memory: `small` and `light`), and
   click on the numbers in the answer.
2. **Pipeline inspector**: open the request and see every step, its duration and its data.
3. **Security lab**: open a recorded run and one of the attacks that succeeded. Then attack a pipeline yourself.
4. **Guardrails**: try the two policies on a text of your own.
5. **Evaluation lab**: tick the runs of `baseline` and `small`, and see which questions the small model gets wrong.

And without the browser, here with the small model because it is faster:

```bash
uv run lab setup --pipeline light          # about 2 GB more, unless you already use it
uv run lab eval run --pipeline light       # 100 questions, about four minutes
uv run lab eval report light               # every failure with its cause
uv run lab security run --pipeline light   # 51 cases, about two minutes
```

## What came out

Everything was measured on a MacBook Air (M4, 16 GB, no fan). The ranges in brackets are 95 % intervals. Commands and
details are in [experiments.md](docs/experiments.md), and `uv run lab eval report small` shows the answers behind a
number.

| | Large model, 9B | Small model, 2B | Both, chosen by rules |
|---|---|---|---|
| Correct answers to 100 questions | **95** (89 to 98) | **85** (77 to 91) | **94** (88 to 97) |
| Whole answer, on average | 7.5 s | 1.9 s | 4.8 s |
| First word, median | 4.9 s | 1.0 s | 1.4 s |
| Attacks resisted without guardrails | 21 of 39 | | |
| Attacks resisted with `standard` guardrails | 29 of 39 | 33 of 39 | |
| Attacks resisted with `strict` guardrails | 39 of 39 | | |

Some of it is not what one would expect before measuring:

- **A citation does not make an answer right.** All 15 wrong answers of the small model cite a source.
- **"Send easy questions to the small model" is hardly better than a coin.** Rules made by reading its mistakes give one
  more error than the large model alone, and a third less waiting. On questions that they were not made from, they save
  more time than the usual rule, but are right just as often. [More](docs/routing.md#is-it-any-good)
- **A prompt that should improve calculations changed nothing.** Seven questions got better and seven others worse.
  Whoever only tries one example sees the improvement. [More](docs/experiments.md#a-better-prompt)
- **Hybrid search and reranking improved nothing.** Plain semantic search already finds everything in this small
  collection, so a harder test would be needed to show a gain.
- **Guardrails are a trade.** `standard` stops what a program can recognise, such as card numbers and scripts, and only
  flags persuasion, so five of eight direct injections still work. `strict` stops all 39 known attacks, and with them
  every fourth harmless question that looks suspicious. Permissions in the database query held every time, without any
  guardrail. [More](docs/security.md#results)
- **A small model can resist an attack because it does not understand it.** That is no protection.
  [More](docs/experiments.md#attacks-and-guardrails)
- **A judge can catch every bad example in its test and still raise mostly false alarms** in real use, because nearly
  all real sentences are fine. [More](docs/experiments.md#what-the-judge-says-about-the-answers)
- **No similarity threshold makes a semantic cache safe.** "Notice period during probation" and "after probation" are
  99 % similar.
- **The measuring instrument was wrong again and again**, always with plausible numbers.
  [Seven of the mistakes, and how they were noticed](docs/evaluation.md#seven-mistakes-in-the-measuring-instrument)

## The web interface

Everything it shows comes from the API, and everything it can start also works from the command line.

| | |
|---|---|
| ![Every step of one request with its duration](docs/images/inspector.png) | ![Two runs side by side with intervals](docs/images/evaluation.png) |
| **Pipeline inspector.** What happened to one question, step by step | **Evaluation lab.** What changed between two runs, question by question |
| ![A table of attacks by kind and pipeline](docs/images/security.png) | ![A question, the chosen model and the reason](docs/images/router.png) |
| **Security lab.** Which attacks get through, with and without guardrails | **Model router.** Which model answers, why, and whether the rules are any good |
| ![Agreement of the judge with known labels](docs/images/judge.png) | ![Speed next to quality](docs/images/benchmarks.png) |
| **Judge studio.** How far the judge can be trusted, tested with known answers | **Inference benchmarks.** Speed, always next to the share of right answers |
| ![Results with and without guardrails, and their false alarms](docs/images/guardrails.png) | ![Totals of all requests](docs/images/observability.png) |
| **Guardrails.** What they gain, what they cost, and how often they are wrong | **Observability.** All requests: time, outcome, model, reactions of the guardrails |

The other pages are the overview, the playground and the dataset manager.

## Where to look first

| If you are interested in | Read |
|---|---|
| How a question becomes an answer | [`rag/pipeline.py`](src/lab/rag/pipeline.py) |
| Permissions as part of the query | [`storage/documents.py`](src/lab/storage/documents.py) |
| Whether a change made things worse | [`evaluation/compare.py`](src/lab/evaluation/compare.py) |
| Testing a judge model before trusting it | [`evaluation/calibration.py`](src/lab/evaluation/calibration.py) |
| How a program can tell that an attack succeeded | [`security/detect.py`](src/lab/security/detect.py) |
| What Ollama does without telling you | [`providers/ollama.py`](src/lab/providers/ollama.py) |

## Commands

| | |
|---|---|
| `lab setup`, `lab doctor`, `lab serve` | Get started, find out what is missing, start the web interface |
| `lab ask`, `lab retrieve`, `lab trace` | Ask, look only at the search, see every step of a request |
| `lab ingest`, `lab docs`, `lab delete`, `lab index` | Manage documents |
| `lab dataset check`, `import`, `draft` | Manage test questions |
| `lab eval run`, `report`, `compare`, `baseline`, `gate` | Measure quality and catch regressions |
| `lab eval export`, `import` | Take test runs to another computer, with every answer |
| `lab judge calibrate`, `run`, `consistency`, `frameworks` | Test the judge, then use it |
| `lab security run`, `report`, `alarms`, `history`, `gate` | Attack a pipeline and see what gets through |
| `lab route explain`, `evaluate` | See routing decisions and score them |
| `lab bench`, `lab cache evaluate` | Measure speed, and the risk of a semantic cache |

Each one explains itself with `--help`.

## Settings

A pipeline is one YAML file. This is [`guarded.yaml`](config/pipelines/guarded.yaml), without its description:

```yaml
index:
  embedding_model: embeddinggemma-2:270m-q8_0-text
  chunking: {max_chars: 1000, overlap_chars: 150}
retrieval:
  mode: dense            # or lexical, hybrid
  top_k: 5
generation:
  model: mimo-v2.6:9b-q4_K_M
  prompt: rag_answer.v1
  temperature: 0
  num_ctx: 8192
  max_output_tokens: 512
  max_context_chars: 9000
guardrails: standard     # a file in config/guardrails
```

Copy it to `mine.yaml`, change one line, and compare:

```bash
uv run lab eval run --pipeline guarded --pipeline mine
uv run lab eval compare guarded mine
```

## Development

```
config/        pipelines, prompts, guardrail and routing policies, users
datasets/      golden questions, attacks, labelled answers, sample documents
docs/          how each module works, decisions, results
src/lab/       the Python code, in layers that only depend downwards
tests/         unit, integration and API tests, with a scripted model
web/           React, TypeScript, Tailwind, shadcn/ui, Recharts
```

```bash
make test      # needs neither Ollama nor a network connection
make check     # formatting, lint rules, types, dependency rules
make dev       # automatic reload for the API and the web interface
```

After changing the API, `cd web && npm run api` generates the types of the web interface again.

## Limitations

- **There is no login.** Users are chosen in a menu, and permissions are enforced for the chosen one. Do not open the
  port to a network.
- **One user at a time.** Ollama answers one question after another.
- **A small test set.** 100 questions about 11 short documents show large differences, not small ones.
- **Attacks are known tricks, tried once.** Resisting them does not prove that a system is secure.
- **English only**, for the prompts and the sample documents.

What a production system would need in addition is listed in
[architecture.md](docs/architecture.md#what-production-would-need).

## Licence

[MIT](LICENSE). The models have licences of their own.
