# Model routing

Code: [`src/lab/routing`](../src/lab/routing), [`src/lab/evaluation/routing.py`](../src/lab/evaluation/routing.py).
Settings: [`config/routing`](../config/routing), [`config/models.yaml`](../config/models.yaml)

## The problem

A large model answers better, a small one faster. On a laptop the difference is seconds, in a data centre it is money.
Many questions are easy, so why not send those to the small model?

Because somebody has to recognise the easy ones, before anything has been answered. That is the hard part, and this
module treats it as a claim that must be proven and not as a feature.

## How it works

The decision is made **after** the search, because the search results say more about the difficulty than the question
does. The rules see these signals:

| Signal | Idea |
|---|---|
| Number of words | Long questions often contain several |
| Similarity of the best match | A clear match means that the answer is probably written in one place |
| Number of different documents | Facts from several documents have to be combined |
| Words such as *and*, *why*, *difference* | They hint at comparisons, conditions and explanations |
| Numbers in the question | Something has to be calculated. In names such as SEV1 or E-2003 there is nothing to calculate, so they do not count |
| Versions of a document | If "Travel Policy 2025" and "Travel Policy 2026" are both among the sources, one has to notice which is valid |

A policy is a YAML file with rules. The first one that applies decides, otherwise the pipeline's own model answers.
There are two policies, and they stand for two ways of thinking:

```yaml
# config/routing/simple_first.yaml: the usual advice, "send simple questions to the small model"
rules:
  - name: short question with a clear match
    model: qwen3.5:2b-q4_K_M
    max_words: 14
    min_top_score: 0.75
    max_documents: 3
    none_of: [and, or, if, why, both, each, all, compare, difference, ...]
```

```yaml
# config/routing/by_weakness.yaml: everything except what this model is known to get wrong
rules:
  - name: nothing to calculate and no outdated version
    model: qwen3.5:2b-q4_K_M
    max_numbers: 0
    max_versions: 1
```

A rule can also demand a minimum of saved time. It is estimated from the length of the prompt and the speeds in
`models.yaml`, which `lab bench` measures.

**A decision must be possible to carry out.** The router checks whether the model is installed and fits into memory. If
a model fails before its first word, another one takes over, and the failing one is left alone for a minute. After the
first word there is no second attempt, because half an answer has already been shown.

Every decision is stored in the trace with its reason, for example: *nothing to calculate and no outdated version (0
numbers, 1 version of each document, starts about 4 s earlier)*.

## Is it any good?

`lab route evaluate` answers this without running a model. If both models have answered all golden questions, it is
known for each question who is right and how long it takes. A policy only picks one of two known results, so any policy
can be scored in a fraction of a second.

An average alone proves little. "92 of 100 correct" sounds fine until you see that a coin reaches 91. So four reference
points stand beside every policy: always the large model, always the small one, a coin that picks the small one equally
often, and the best choice that somebody who knows all results could make.

| Strategy | Correct | Mean time | Sent to the small model |
|---|---|---|---|
| Always the large model | 95 of 100 | 7.5 s | 0 % |
| Always the small model | 85 of 100 | 1.9 s | 100 % |
| `simple_first` | 92 of 100 | 5.7 s | 38 % |
| A coin with the same share | 91 of 100 | 5.4 s | 38 % |
| **`by_weakness`** | **94 of 100** | **4.8 s** | 55 % |
| A coin with the same share | 90 of 100 | 4.4 s | 55 % |
| The best possible choice | 96 of 100 | 2.7 s | 89 % |

**The usual advice is hardly better than a coin.** It confuses short with easy. "What is the daily meal allowance
abroad?" has seven words and a clear match, but in two policies, and the small model quotes the outdated one.

**Rules from observed mistakes do better, at least in time.** The small model answered 8 of 50 development questions
wrongly. Six of them contain a number that it had to work with, and for the other two it chose the outdated policy. Two
conditions cover both. Over all questions the result is one wrong answer more than with the large model alone, and a
third less waiting.

**How much of that is real?** The rules were written with the development half, so only the other half can tell:

| The 50 questions of `test` | Correct | Mean time |
|---|---|---|
| Always the large model | 49 | 7.6 s |
| `simple_first` | 48 | 5.7 s |
| `by_weakness` | 48 | 4.7 s |

There, both policies are right equally often, and `by_weakness` saves more time. That it also gives better answers is
not shown. So few questions cannot show it: only 12 of the 100 decide anything, because for all others both models are
right or both are wrong. `by_weakness` sent 10 of them to the right model (55 to 95 %), and `simple_first` 8 (39 to
86 %). It was no perfectly blind test either, because all answers had been read before, to check the grader.

**Does the calculation hold in reality?** Yes. A real run of the pipeline `routed` also gave 94 correct answers, in 4.8
seconds on average, exactly as calculated from the recorded ones. The median fell from 6.8 to 2.5 seconds. Both models
fit into 16 GB together, so only two of the 100 requests had to wait for a model to load.

## Try it

```bash
uv run lab route explain "How long is parental leave?"      # which model, and why. Nothing is generated
uv run lab eval run --pipeline baseline --pipeline small    # both models answer everything
uv run lab route evaluate                                   # how good are the decisions of each policy?
uv run lab ask "How long is parental leave?" --pipeline routed
```

## Decisions and alternatives

| Decision | Alternatives | Reason |
|---|---|---|
| Rules | A trained classifier; asking a small model how hard the question is | Rules can be explained, cost nothing and are the baseline that anything smarter has to beat. A small model does not know what it does not know |
| Rules from observed mistakes | Rules from what looks difficult | Difficulty for people and for a model are different things |
| Decide after the search | Decide from the question alone | The best signals come from the search |
| Score with recorded answers | Try it live | Repeatable, immediate, and every policy sees the same answers |
| Fall back only before the first word | Start again at any time | Nobody wants to watch an answer change its mind |

## What can go wrong

- **The model has to be loaded first.** If the memory only holds one of the two, every switch costs seconds. That can
  be more than routing saves.
- **The policy fits the test questions.** Tune on `--split dev` and look at `test` once.
- **A threshold stops working without an error.** Similarities have another scale in every embedding model. When this
  project changed its model, the best match of every development question that has an answer was suddenly above the old
  limit of 0.70, so the rule would have let nearly everything pass.
- **The small model fails quietly.** It gives a fluent wrong answer and no error. Only evaluation shows that.
- **Both models are equally good.** Then the right policy is to use the small one for everything.

## Finding the cause of a wrong decision

1. `lab route explain "<question>"` shows every signal and the rule that applied. If no rule applies, the pipeline's own
   model answers.
2. If the trace names another model than the rule, the intended one was not installed, did not fit into memory or had
   just failed. The reason says which.
3. `lab route evaluate` names the questions that went to the small model although only the large one gets them right.
   Read those answers and look for what they have in common. A rule for a single question helps nobody.

## Limitations

- Two models on one computer. There are no prices, queues or limits to consider.
- The rules describe the weaknesses of one small model. Another one has others, so its mistakes have to be read again.
- Documents count as versions of each other if their titles differ only in numbers. "Travel policy (old)" is not
  noticed.
- The evaluation assumes that both models are already in memory.

## Questions an interviewer may ask

**How would you decide which model answers?** First check whether it is worth it: compare always small, always large and
the best possible choice. If there is little between them, no router can help.

**Why not let a language model decide?** It costs a request, and small models are bad at judging difficulty. If you want
to try, its accuracy has to be measured the same way.

**What is a cascade?** The small model answers first, and a check decides whether the large one has to take over. That
needs a reliable check, and it makes the hard questions slower.

**How do you notice that a policy has become wrong?** Send a small share of the questions to both models and compare.
The right rules change with every new model.
