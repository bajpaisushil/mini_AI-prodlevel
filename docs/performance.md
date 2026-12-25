# Speed and caching

Code: [`benchmark.py`](../src/lab/benchmark.py), [`storage/cache.py`](../src/lab/storage/cache.py),
[`evaluation/caching.py`](../src/lab/evaluation/caching.py). Settings: [`config/pipelines`](../config/pipelines)

## The problem

A local model writes ten to twenty words per second and first has to read several pages. Waiting ten seconds feels
broken, and waiting two feels normal. So where do the seconds go, and which optimisation saves them without making the
answers worse?

## Where the time goes

A request has three parts, and Ollama reports each of them:

1. **Loading the model.** Only after a pause, but then it takes seconds.
2. **Reading the prompt (prefill).** Its time grows with the length of the prompt. Until it is done, the user sees
   nothing. In a RAG system this is most of the waiting.
3. **Writing the answer.** Its time grows with the length of the answer. The user can already read along.

This is why the *time to first token* (TTFT) matters more for people than the total time, and why answers are streamed.

## Measuring

`lab bench` measures both models on this computer. Speed is easy to measure wrongly, so the benchmark avoids four
common mistakes:

| Mistake | What happens instead |
|---|---|
| Repeating one prompt. Ollama remembers it, and the second time is far too fast | Every prompt starts with a different line, and the number of reused tokens is shown |
| Mixing the first request into the average | A cold start is measured on its own |
| Ignoring heat. A laptop without a fan becomes slower | The first and the last request are compared |
| Reporting speed alone | The share of correct answers from the latest evaluation stands next to it |

On the laptop used here, the large model reads 133 tokens per second and writes 18. The small one reads 566 and writes
56. With five passages in the prompt, the first word comes after 5 to 13 seconds from the large model, and after 1 to 3
seconds from the small one. The whole table is in [experiments.md](experiments.md#speed).

## What makes it faster

### Reusing the beginning of a prompt

If two prompts begin with the same text, the model does not have to read that part again. So the order of a prompt is
an optimisation: instructions first, then the sources, and the question last. Asking something else about the same
sources took 2.8 instead of 9.0 seconds, without any loss of quality.

### Quantisation

The models use about five bits per weight on average instead of sixteen. The 9B model is a file of 6.6 GB, of which 0.9
GB are for reading images and not used here. With sixteen bits its weights would need about 18 GB, more than the whole
memory of this laptop. Fewer bits cost some quality. How much, the [evaluation](evaluation.md) shows for any model you
add to `models.yaml`.

### A smaller model

The small model needs a quarter of the time, and it gives three times as many wrong answers. For a mixture of both, see
[model routing](routing.md).

### Shorter prompts

Five passages of at most 1,000 characters, and never more than 9,000 characters in total. Twice the context means twice
the waiting.

### Caching

**Exact cache.** The key is a hash of the complete prompt, including the passages. If a document changes or somebody
loses access to it, the prompt is a different one and the old entry is never found again. The usual problem of caches,
noticing that an entry is out of date, does not exist here. In return the search still runs every time, for a few dozen
milliseconds.

**Semantic cache.** It also answers a similar question with the stored answer. That sounds clever and is dangerous. The
experiment uses 40 pairs of questions: half ask the same in other words, half differ in one detail that changes the
answer.

| Similarity required | Same question, answer reused | Other question, **wrong** answer given |
|---|---|---|
| 0.80 | 20 of 20 | 20 of 20 |
| 0.90 | 13 of 20 | 16 of 20 |
| 0.95 | 7 of 20 | 4 of 20 |
| 0.97 | 6 of 20 | 2 of 20 |
| 0.99 | 1 of 20 | 1 of 20 |

"What is the notice period during probation?" and "... after probation?" have a similarity of 0.993, more than most
pairs that mean the same. No threshold separates the two groups, so the semantic cache exists for experiments and is
**switched off**.

### Several requests at once

Ollama handles one request at a time by default. Two simultaneous questions wait for each other, and starting both does
not finish earlier. `OLLAMA_NUM_PARALLEL` changes that and needs more memory. Embeddings are sent in batches of many
texts, which brings only a little here: 24 instead of 20 texts per second.

## What makes it slower

Guardrails check the answer while it is written and hold back its last 120 characters. The whole answer takes just as
long, but its first words become visible after 6.5 seconds instead of 4.9 (median).

## Try it

```bash
uv run lab bench                              # about five minutes for both models. Close other programs first
uv run lab ask "How long is parental leave?"  # shows when the first words appeared, and tokens per second
uv run lab ask "How long is parental leave?"  # the second time from the cache
uv run lab cache evaluate                     # the experiment above
```

## Decisions and alternatives

| Decision | Alternatives | Reason |
|---|---|---|
| Ollama | vLLM, llama.cpp directly, MLX | Runs on Mac, Linux and Windows and manages models. vLLM is better for many users on a GPU server |
| Cache the answer after the search | Cache by question alone | Safe for permissions and always up to date |
| Semantic cache off | On with a high threshold | It would save little and be wrong sometimes |
| A context of 8,192 tokens | The maximum of the model | Memory grows with the context, and this is enough for every prompt here |

## What can go wrong

- **A benchmark measures the cache.** Look at the reused tokens.
- **The context is too small**, and the prompt is cut without a word. See
  [Search and answers](rag.md#what-can-go-wrong).
- **Two models take turns.** If the memory only holds one of them, each switch costs a cold start.
- **A faster setting gives worse answers.** Never look at speed alone.
- **JSON is cut off** when the limit for the answer is too low. The judge therefore asks again with more room.

## Finding the cause of a slow answer

Open the trace. `generate` shows how long loading, reading and writing took, and how many tokens were reused. Much
loading: the model was unloaded in the meantime. Much reading: the prompt is long, or nothing could be reused. Much
writing: the answer is long.

## Limitations

- All numbers come from one laptop. Yours will differ, so run `lab bench` yourself.
- Only the `q4_K_M` version of each model was measured. Others can be added in `models.yaml`.
- Speculative decoding and shared batches are not used. On a single laptop with one user they matter less.

## Questions an interviewer may ask

**What is the difference between TTFT and throughput?** TTFT is how long one user waits for the first word. Throughput
is how many tokens the system writes per second for everybody. Batching improves the second, sometimes at the cost of
the first.

**Why is prefill slow here and fast on a server?** Reading a prompt can be parallelised almost completely. A server GPU
has many times the computing power of a laptop.

**Why P95 and not only the average?** One in twenty people waits longer than that. An average hides them.

**Would you use a semantic cache?** Only where questions really repeat and a wrong answer does little harm, and only
after measuring how often it is wrong.
