# Search and answers

Code: [`src/lab/retrieval`](../src/lab/retrieval), [`src/lab/rag`](../src/lab/rag),
[`src/lab/storage`](../src/lab/storage), [`src/lab/providers`](../src/lab/providers)

## The problem

A language model only knows what it read during training. It knows nothing about the travel policy of a company, and
when asked, it may invent one. Retrieval-augmented generation (RAG) looks up relevant passages first and gives them to
the model together with the question.

In production two more things matter. A reader has to be able to check an answer, so every statement points to its
source. And an answer must never contain something its reader is not allowed to see.

## How it works

```mermaid
flowchart LR
    file[File] --> parse --> chunk[Split into passages] --> embed[Embed] --> store[(Store)]
    q[Question] --> embedq[Embed] --> dense[Semantic search] --> fuse[Fusion] --> rerank[Rerank] --> ctx[Assemble context] --> llm[Model] --> cite[Check citations]
    q --> lex[Keyword search] --> fuse
    store -.-> dense
    store -.-> lex
```

### From file to passages

**Parsing** ([`parsing.py`](../src/lab/retrieval/parsing.py)) turns PDF, Markdown and text files into clean text. It
repairs what PDFs break, such as hyphenated words and the single character "ﬁ", and it removes characters that a person
cannot see but a model reads, because hidden instructions like to live there. A file without text is refused. Accepting
a scanned PDF silently would show up much later as "the assistant cannot find anything".

**Chunking** ([`chunking.py`](../src/lab/retrieval/chunking.py)) never crosses a heading and breaks only between
sentences or lines. Neighbouring passages overlap a little, so that a fact on a boundary is whole in at least one of
them. Each passage remembers its exact position in the document, which makes citations checkable. Four guarantees are
tested with random input: a passage is exactly a slice of the text, none is too long, no character is lost, and no
passage is contained in another.

**Embedding** turns each passage into 768 numbers. The heading path is embedded together with the text. "It is 30 days."
means little, and "Refund policy > Exceptions: It is 30 days." can be found. Models like EmbeddingGemma were trained
with a short phrase in front of each text, for example `task: search result | query:` for questions. Ollama does not add
it, and leaving it out lowers the quality without any error, so [`models.yaml`](../config/models.yaml) lists it for
every model.

### From question to answer

1. **Semantic search** compares the question with all passages that the user may read, and finds the same meaning in
   other words.
2. **Keyword search** (BM25 in SQLite's FTS5) is optional. It finds exact terms such as `E-2003`.
3. **Fusion** merges the two rankings by position: every list gives a passage `1 / (60 + rank)` points. Similarities and
   BM25 scores have different scales, so adding them would need weights that only fit one collection of documents.
4. **Reranking** is optional. A cross-encoder reads question and passage together, which is more accurate than comparing
   two vectors, and too slow for more than a few dozen candidates.
5. **Context assembly** adds whole passages in order of rank and stops at the first one that does not fit. The model saw
   the best *n* passages, without a gap in the middle.
6. **Generation** uses a prompt from [`config/prompts`](../config/prompts). It asks for an answer from the sources only,
   with numbers like `[2]`, and for one exact sentence if the sources do not contain the answer.
7. **Citations** are read back from the text. A number that belongs to no source is reported as invalid. Whether the
   source really supports the sentence is a harder question, which the [evaluation](evaluation.md) deals with.

### Permissions

Every document has readers: one person, a group or everyone in the company. The condition is part of the search itself:

- **Before** ranking, because filtering afterwards has a flaw even if nothing leaks. If the ten nearest passages belong
  to somebody else, the user would get nothing although good matches exist.
- **Again** when the passages are loaded from SQLite, because the vector index can lag behind a deletion by a moment.
- With an answer of 404 and not 403. "You may not see this document" already reveals that it exists.

## Try it

```bash
uv run lab ingest notes.md --reader everyone      # add a document of your own (PDF, Markdown or text)
uv run lab retrieve "Who may approve refunds?"    # only the search, answers in milliseconds
uv run lab ask "Who may approve refunds?"
uv run lab ask "What does a senior engineer earn?" --user bruno    # may read the salaries
uv run lab ask "What does a senior engineer earn?" --user alice    # may not
uv run lab trace                                  # the latest requests; add an id to see every step
```

In the web interface, *Playground* compares two pipelines side by side, and *Pipeline inspector* shows each step.

## Decisions and alternatives

| Decision | Alternatives | Reason |
|---|---|---|
| Split at headings and sentences | Fixed length; splitting by meaning with a model | Predictable and explainable. In the [experiments](experiments.md#chunk-size) the size hardly mattered for these documents |
| Semantic search as baseline | Hybrid as the default | On the sample questions hybrid search was not better, and a default should earn its place. For documents full of codes and names it is worth another test |
| EmbeddingGemma 2 | nomic-embed-text, larger models | Found the evidence for 85 of 85 questions instead of 82, with files of almost the same size ([details](experiments.md#embedding-models)) |
| Rank fusion | Weighted sum of scores | Nothing to tune |
| SQLite FTS5 for keywords | A search server, `rank_bm25` | Same transaction as the documents, and nothing to install |
| Exact comparison up to 20,000 passages | Always the HNSW graph | Never misses anything, while the graph [sometimes lost the newest passage](experiments.md#the-vector-store-loses-the-newest-entry). With 5,000 passages it is also faster |
| Ollama over HTTP | Its Python client, LangChain | Two flags matter that wrappers tend to hide, see below |
| Refuse with a fixed sentence | Let the model choose its words | Can be recognised by code, for tests and for statistics |

## What can go wrong

- **A prompt that is too long is cut silently.** With default settings Ollama dropped two thirds of a 3,149-token
  prompt, reported no error, and the model answered "not found" about text that had been sent. That looks exactly like a
  bad search. This project sends `truncate: false`, which turns it into an error, and `shift: false`, so that nothing is
  dropped while the answer is being written.
- **The right passage is not found.** Then the best model cannot help. The [evaluation](evaluation.md) therefore names
  the first stage that failed.
- **Old and new versions of a document contradict each other.** The sample documents contain the travel policies of 2025
  and 2026 on purpose. The larger model sometimes answered with both and did not commit itself to the newer one.
- **Two processes share the vector folder.** Chroma then returns old results without an error. SQLite counts every
  write, and the folder is opened again when the count has changed.
- **A document contains control tokens** such as `<|im_end|>`. Ollama would really start a new message there. Every
  message is cleaned of the strings that the model at hand treats as control tokens.

## Finding the cause of a bad answer

1. Look at the sources, below the answer in the playground or with `lab ask "..." --sources`. Is the right passage
   there?
2. If not: `lab retrieve "..." --pipeline hybrid` shows whether another search finds it. `lab docs --user <name>` shows
   whether this user may read the document at all.
3. If the passage was found but not used, look at the step `assemble_context` in the trace (`lab trace <id>` or the
   inspector). It shows how many passages were dropped.
4. If the model had it and still got it wrong, it is a problem of the prompt or the model. Compare with another model
   in the playground.

## Limitations

- No text recognition for scanned PDFs, and tables in PDFs lose their structure. A sentence that continues on the next
  page is split there, because a citation names a page.
- Follow-up questions are not understood. Every question stands alone.
- Documents are updated by deleting and adding them again.
- English prompt and English sample documents. The models know other languages, but only English was tested.

## Questions an interviewer may ask

**Why not put all documents into the prompt?** Reading costs time: the large model reads 130 to 190 tokens per second on
this laptop, so 20,000 tokens would take about two minutes. The model would also see documents that the user may not
read.

**Semantic or keyword search?** They fail in different ways. Semantic search misses rare codes, keyword search misses
synonyms. Whether combining them helps is a question for your own data. Here it did not.

**How do you choose the chunk size?** By measuring recall on labelled questions, and by looking at the failures. A small
passage is found precisely and may lack the context to be understood, a large one mixes several topics in one vector.

**Why rank fusion and not a weighted sum?** Scores of different searches are not comparable. Ranks are.

**Where do you enforce permissions?** In the query. A model can be talked into anything, so a passage that must not be
revealed must not reach it.
