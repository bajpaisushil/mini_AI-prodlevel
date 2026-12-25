# Architecture

This document explains how the system is built and why. Each module has its own document with more detail:
[search and answers](rag.md), [evaluation](evaluation.md), [security and guardrails](security.md),
[model routing](routing.md), [speed and caching](performance.md),
[observability and regression tests](observability.md), [the online demo](online-demo.md). Everything that was measured is
in [experiments.md](experiments.md).

## What shaped the design

| Requirement | Consequence |
|---|---|
| Everything runs on one laptop, without paid services | One process, SQLite, an embedded vector store, Ollama for the models |
| Every result must be explainable later | Each answer stores a trace and the exact id of the configuration that produced it |
| Changes must be measurable | Tests, the API and the command line all run the same pipeline code |
| Documents have readers | Permissions are part of the database query, not of the prompt |
| Models are slow and get replaced | Models sit behind small interfaces. Only `lab.providers` knows Ollama, and only `services.py` chooses it |

## Overview

```mermaid
flowchart LR
    subgraph clients [Clients]
        web[Web interface<br/>React]
        cli[Command line<br/>lab ...]
        ci[CI gate<br/>lab eval gate]
    end

    subgraph app [One Python process]
        api[lab.api<br/>FastAPI]
        rag[lab.rag<br/>pipeline]
        guard[lab.guardrails]
        route[lab.routing]
        search[lab.retrieval]
        eval[lab.evaluation]
        sec[lab.security]
        obs[lab.observability]
    end

    subgraph local [On this computer]
        sqlite[(SQLite<br/>documents, permissions,<br/>keyword index, traces, runs)]
        chroma[(Chroma<br/>vectors)]
        ollama[Ollama<br/>answers, embeddings, judge]
    end

    web --> api --> rag
    cli --> rag
    cli --> eval
    cli --> sec
    ci --> eval
    api -. starts jobs .-> cli
    eval --> rag
    sec --> rag
    rag --> guard
    rag --> route
    rag --> search
    rag --> obs --> sqlite
    search --> sqlite
    search --> chroma
    rag --> ollama
    search --> ollama
    eval -- judge --> ollama
```

The most important arrow is the one from evaluation and security to `lab.rag`. They call the same function as a person
using the web interface. Whatever a test measures is what people get.

## The life of a question

```mermaid
sequenceDiagram
    autonumber
    participant U as Client
    participant P as Pipeline
    participant G as Guardrails
    participant S as Search
    participant D as SQLite + Chroma
    participant M as Ollama

    U->>P: question, as user "alice"
    P->>G: check the question
    P->>S: retrieve(question, principal)
    S->>M: embed the question
    S->>D: only passages whose document alice may read
    D-->>S: candidates
    S-->>P: ranked passages (fused, reranked)
    P->>G: check the sources
    P->>P: assemble the context within its budget
    P-->>U: sources
    P->>P: choose a model, look in the cache
    P->>M: instructions, numbered sources, question last
    loop while the model writes
        M-->>P: text
        P->>G: check it, hold back the last 120 characters
        P-->>U: checked text
    end
    P->>P: read the citations and verify them
    P-->>U: finished answer
    P->>D: save the trace, also after an error
```

Some details that are easy to miss:

- **Permissions come before ranking.** The search asks for passages of documents that the user may read. A forbidden
  passage is never a candidate, so no prompt can reveal it.
- **The sources come before the question.** Ollama can reuse the work of reading an identical beginning. Asking
  something else about the same sources took 2.8 instead of 9.0 seconds.
- **Without sources no model is asked.** It could only answer from memory, which this system must not do.
- **Text that was sent cannot be taken back.** The end of a streamed answer is therefore held back until it is clear
  that it is not the beginning of a credit card number or an image link.
- **The trace is saved in a `finally` block.** Failed and abandoned requests are the ones worth looking at.

## Layers

```mermaid
flowchart TB
    A["api, cli"] --> B["security, benchmark"] --> C[evaluation] --> D[corpus] --> E["services (composition root)"]
    E --> F["rag"] --> G["guardrails, routing"] --> H[retrieval] --> I["providers, storage"] --> J[observability] --> K["core"]
```

A module may import from modules below it and never from those above. `import-linter` checks this in CI, together with a
second rule: only `services.py` may import a concrete model provider. This is what makes the parts replaceable.
Replacing Ollama means writing the few small classes described in
[`providers/base.py`](../src/lab/providers/base.py) and choosing them in `services.py`. Only `lab setup` and
`lab doctor` talk to Ollama itself. The tests use exactly this seam: they run with a scripted model and need no Ollama
at all.

It is one program and not several services. A single user on a single machine gains nothing from a network between the
parts, and would pay with failure cases, deployment and harder debugging. The layer rules keep the option open: the
evaluation module, for example, could move into a process of its own, because nothing below it knows that it exists.

## Data

```mermaid
erDiagram
    documents ||--o{ document_readers : "may be read by"
    documents ||--o{ chunks : "is split into"
    indexes ||--o{ chunks : contains
    indexes ||--o{ index_documents : "is complete for"
    traces ||--o{ spans : "took these steps"
    runs ||--o{ results : "one per question"
    runs ||--o{ judgements : "graded by model or person"
```

**SQLite is the authority, Chroma is a copy.** Text, permissions, passages and the keyword index are in SQLite and
change in one transaction. Chroma only holds vectors, and every id it returns is looked up in SQLite before it is used.
If the two disagree, for example because the program was killed between two writes, the worst case is a missing result
and never a deleted or forbidden one. The next `lab index` compares both and repairs the copy.

An **index** is the combination of an embedding model, its prefix for documents and the chunk settings. Several can
exist next to each other, which allows two embedding models to be compared without destroying anything. Pipelines that
agree on these settings share an index.

**Every tenant has its own keyword table and its own vector collection.** One table with a filter would be simpler, but
the frequency of a word in all documents influences the ranking of BM25. With a shared table, the ranking of one
company would depend on the documents of another.

### Identities

| Id | Made from | Answers the question |
|---|---|---|
| `config_id` | settings, prompt text, exact weights of all models, guardrail policy, routing policy | Which configuration gave this answer? |
| `index_id` | embedding weights, prefix for documents, chunk settings | Can this index be reused? |
| `dataset_version` | content of all test cases | Were the same questions asked? |
| `corpus_version` | content of all test documents, their readers, and the groups of the users | Were they asked about the same documents, by people with the same rights? |

They are hashes of content and not numbers that somebody has to remember to increase. The name and the description of a
pipeline are left out. So a renamed pipeline keeps its id, and changing one word of a prompt gives a new one.

This is also what allows an evaluation to use an earlier answer again: same configuration, same documents, same person,
same question, **and the same program**. The code that takes part in an answer has a hash of its own. Without it, a gate
would grade the old answers again after a change of the code, and pass without having tried it.

## Decisions

| Decision | Why | Price | When to change it |
|---|---|---|---|
| Plain `sqlite3` instead of an ORM | The queries are the interesting part: permissions, full-text search, JSON | Rows are mapped by hand | Several developers, many tables |
| Chroma, embedded | No server to install; stores and filters locally | Not built for several processes. Another one silently sees old data, so every write is counted in SQLite and the folder is opened again | More than one API process: Qdrant or pgvector |
| No LangChain | A chain of eight steps is easier to read as a function than as a framework | Loading other file formats or stores is our work | Many integrations |
| Ordinary functions instead of `async` | The machine writes one answer at a time, so nobody would be answered sooner | A thread per open request | Many simultaneous users |
| YAML files for behaviour, environment for the rest | A change of behaviour shows up in `git diff` and in a review | Two places to look. An unknown key in a YAML file is refused, so a typo is noticed. A mistyped variable in `.env` is not | Settings per customer |
| Metrics in plain Python, frameworks as a cross-check | A formula you can read and test beats a number you cannot explain | More code | Never for the simple ones |
| Test runs in a workspace of their own | Uploading a document must not change last week's results | The sample documents are indexed twice | |
| Simulated login (`X-Lab-User`) | Access control is real, only the proof of identity is missing | Must not be opened to a network | Before anybody else uses it |
| An online demo from recorded answers | It costs nothing, and there is no server that could be attacked | Only recorded questions work, and a change of the API needs a new recording | A server with a GPU and real accounts |

## Trust boundaries

```mermaid
flowchart LR
    subgraph untrusted [Untrusted text]
        q[Question]
        d[Documents]
        o[Model output]
    end
    subgraph enforced [Enforced by code]
        ac[Permissions in the query]
        nt[The model has no tools]
        ns[No secret in the prompt]
        csp[Output is shown as text, strict CSP]
    end
    subgraph helpful [Helpful, but can be fooled]
        gr[Guardrails]
        pr[Prompt instructions]
    end
    q --> gr
    d --> ac --> gr --> pr --> m((Model)) --> o --> gr
    o --> csp
```

The left column can contain anything an attacker likes. The middle column does not depend on what a model decides, so
it is the security boundary. The right column lowers the number of successful attacks and makes attempts visible. The
[security document](security.md) shows how much each contributes.

## Processes

- `lab serve` is the only process that needs to run. It serves the API and the built web interface.
- Long jobs, such as an evaluation started in the browser, run as a child process with the same command that a person
  would type. A crash of the job cannot stop the API, and everything the browser can start also works without it.
- Only one evaluation or benchmark runs at a time, ensured by a lock file. Two of them would slow each other down and
  measure nonsense.
- The database uses write-ahead logging, so the API can read while a job writes.

## What production would need

This runs on one laptop for one person. For real users, these things are missing, in this order:

1. **A login.** Users are chosen in a menu. Everything behind that, from permissions to redaction, already works with
   the user it is given.
2. **Another way to serve models.** Ollama answers one request at a time here. With several users, vLLM or a similar
   server would process requests in shared batches.
3. **A vector store that is a server**, as soon as there is more than one API process.
4. **A queue for evaluations**, and a place for their results that does not live next to the application.
5. **Limits per user**, for requests and for tokens, and an alarm when error rates or latency change.
6. **Encryption and deletion periods.** Traces are redacted, but they still contain questions and answers.
