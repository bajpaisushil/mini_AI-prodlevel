# Evaluation

Code: [`src/lab/evaluation`](../src/lab/evaluation). Data: [`datasets`](../datasets). Settings:
[`judge.yaml`](../config/judge.yaml), [`gate.yaml`](../config/gate.yaml)

## The problem

Somebody changes one sentence of the prompt, tries three questions, and it looks better. Did it get better? Without
measuring, nobody knows. Language models make this harder than usual: answers are free text, there are many correct
ways to say something, and a wrong answer sounds as good as a right one.

This module is the centre of the project. It asks the same questions after every change, grades the answers, and says
how sure it is.

## How it works

```mermaid
flowchart LR
    golden[Golden dataset<br/>100 questions] --> runner
    pipe[Any pipeline] --> runner[Runner]
    runner --> rules[Rules<br/>decide pass or fail]
    runner --> ret[Search metrics]
    runner -. optional .-> judge[Judge model<br/>adds opinions]
    labels[Labelled answers] --> calib[Calibration] --> judge
    rules --> report[Report] --> compare[Comparison] --> gate[Gate: pass, worse<br/>or cannot tell]
    ret --> report
    judge --> report
```

### The golden dataset

[`golden.jsonl`](../datasets/golden.jsonl) holds 100 questions about the documents of an invented company. Each belongs
to one of ten categories: simple facts, other wording, tables, error codes, contradicting versions of a policy,
reasoning, several steps, several facts, questions without an answer, and questions that only some users may have
answered.

```json
{"id": "opened-refund", "category": "multi_step", "split": "dev",
 "question": "A customer paid 400 euros for a sensor, opened it and returns it ten days after delivery. ...",
 "reference": "340 euros. For an opened product 15 percent is deducted, which is 60 euros.",
 "facts": [[{"document": "refund-policy.txt", "quote": "a restocking fee of 15 percent is deducted"}]],
 "must_include": [["340"]]}
```

- **Evidence is stored as a quote and not as the number of a passage.** Quotes stay valid when the chunk size changes.
  If a quote is not in its document, the run stops before it starts.
- **`dev` and `test` are separate.** Prompts and rules may be tuned on `dev`. `test` only stays honest as long as nobody
  adjusts anything after looking at it.
- **The version is a hash of the content.** Two runs with different versions cannot be compared by accident.
- **Accepted phrases are ones that only a right answer contains.** "Employees take the train" is in the current and in
  the outdated travel policy, so it proves nothing. A bare "no" counts only as the verdict of the answer.
- Drafts from `lab dataset draft` are written by a model, checked mechanically and marked as unreviewed.

### Two kinds of metrics

**The search** is measured without any language model, in seconds:

| Metric | Question it answers |
|---|---|
| Recall@5 | Which share of the needed facts is among the first five passages? The model cannot use what is missing |
| Precision@5 | How many of the five were useful? With one needed fact it cannot exceed 0.2, so only compare it |
| Hit rate@5 | Was there at least one useful passage? |
| MRR | How far up is the first useful passage? 1 for first place, 0.5 for second |
| NDCG@5 | How good is the whole order, compared with the best possible one? |

They are plain Python in [`retrieval_metrics.py`](../src/lab/evaluation/retrieval_metrics.py), and the tests use small
examples whose results can be checked on paper. Overlapping passages show the same fact twice, so each fact counts
once. Otherwise more overlap would look like a better search.

**The answers** are graded by rules first ([`answer_metrics.py`](../src/lab/evaluation/answer_metrics.py)). Does the
answer contain the key phrases? Does it start with "no" where "yes" is right? Did it refuse when the documents do not
contain the answer? Rules are free, repeatable and easy to explain, so only they decide whether a case passes.

A failed case is assigned to **the first stage that went wrong**: the passage was not found, it was found but did not
fit into the prompt, the model refused although it had the answer, or the answer is wrong. If the search failed, a
better prompt would be wasted effort. There is one exception: an answer with a phrase that must not appear always counts
as wrong, whatever the search found.

### The judge

Rules cannot see everything. "You may not fly business class, because your trip is exactly eight hours long" contains
the right conclusion and an invented reason. For this there is a second language model that grades answers
([`judge.py`](../src/lab/evaluation/judge.py)):

- **Correctness**: does it agree with the reference answer?
- **Completeness**: does it contain everything the reference says?
- **Relevancy**: does it give the kind of information that was asked for?
- **Faithfulness**: is everything it says supported by the sources? An answer that is not faithful is a hallucination,
  even if it happens to be true. The judge compares each sentence with the sources that the sentence names. So a
  citation that points to the wrong source is noticed too.

A judge is a measuring instrument, and nobody should trust an untested one. So there are rules for it:

1. **Yes or no, with both answers defined.** In a first test with eight easy answers, "grade from 1 to 5" gave three of
   four correct answers the lowest grade. With defined yes-or-no questions all eight were right.
2. **The reason comes first, then the verdict.** A model writes from left to right. A verdict that comes first cannot
   be based on the reason.
3. **Another model family.** Models tend to prefer their own style, so a Granite model judges the answers of the
   MiMo and Qwen models.
4. **It is tested itself.** `lab judge calibrate` compares it with [labelled answers](../datasets/judge_labels.jsonl):
   how many bad answers does it catch, and how many good ones does it leave alone? `lab judge consistency` asks
   repeatedly and swaps the order of two answers.
5. **It never decides alone.** Its scores are marked as opinions, with a link to its calibration, and do not influence
   pass, fail or the gate.

People can label answers in the web interface as well. *Judge studio* then compares judge and people.

### How sure are we?

100 questions are a small sample. So every share comes with a 95 % interval, and two runs are compared question by
question. That is much more sensitive than comparing two averages, because hard questions are hard for both.

The **gate** turns this into a decision, for people and for CI:

```bash
uv run lab eval baseline everyday      # save the current state as evaluation/baselines/quality.json
uv run lab eval gate                   # exit code 0: pass, 3: worse, 4: cannot tell
```

Codes 1 and 2 mean that the gate itself did not run, for example because Ollama was not started. A job must not mistake
that for a result.

"No significant difference" would be a bad rule for passing. With few questions almost nothing is significant, so
real damage would slip through. The gate passes only if a drop larger than tolerated can be ruled out. If the data
cannot say, the honest result is "inconclusive". The number of questions sets the limit: even if not a single result
changes, 100 questions only rule out a drop of more than 2.7 points, and 39 attacks one of more than 6.8.

The saved baselines were measured on a MacBook Air with an M4. On another computer, save your own first, or accept a
little more with `--tolerated-drop`. [One of the mistakes below](#seven-mistakes-in-the-measuring-instrument) shows why.

## Seven mistakes in the measuring instrument

The first was found by reading all 166 answers of two models, and the next three by testing the judge. None of these four
was visible in an average.

**The grader was wrong in both directions.** Ten correct answers had failed. Nine of them were proper refusals in other
words than the prompt asks for ("The provided documents do not contain information about dental treatment"). And one
wrong answer had passed for both models: "No, because no readings were lost" contains the required word "lost", while
the right answer is "Yes, the oldest are lost". The scores moved from 77 and 71 of 83 to 79 and 77. The difference
between the two models had almost completely been an error of the grader.

**The judge copied its instructions.** The first version let the judge list all claims of an answer and check each one,
as RAGAS and DeepEval do. The instructions contained the example "Ada is 36 years old". The small judge then
reported that answers about sensors claimed that Ada is 36, and called them unfaithful. It caught 38 % of the bad
answers, and agreement with the labels was hardly better than chance (kappa 0.11). Now a rule splits the answer into
sentences, which cannot invent anything.

**The labels were too easy.** After this repair the judge seemed excellent. It caught all 16 bad answers in the
development set and accepted 24 of 26 good ones. But most of those answers were one sentence with one short source.
Given real answers with several sentences and five sources, it caught 3 of 6. So 22 such answers were added to the
labels, and each sentence is now compared only with the sources it names. That catches 5 of the 6 and accepts all good
ones. In the half that nobody had tuned anything on, all ten verdicts were right. Twenty-two answers still prove little,
and in [real use](experiments.md#what-the-judge-says-about-the-answers) three of its four alarms were false. So the
verdict on a long answer is a reason to look closer, and not a result.

**The judge was not told its choices.** To find out whether the order of two answers matters, the judge has to pick the
better one. It called all 44 pairs equal. Its reasons said something else: "answer_b is incorrect because it contains
inaccurate cost information", and then: equal. A JSON schema allowed the words `A`, `B` and `equal`. Ollama enforces such
a schema but does not show it to the model, and the question only named one of the three words. Now it names all of them,
and the judge picks the better answer for 43 of 44 pairs, in both orders. [A test](../tests/integration/test_judge.py)
checks that every question to the judge names its choices.

**Read the failures, and also some of the passes.** All of these results could have been put into a table without anybody
noticing.

The other three were in the gate. Two of them were found by asking what it would take to fool it, and the last one when
it raised an alarm for no reason.

**Cases that crashed disappeared.** A question that ends in an error has no score, and the comparison only used
questions with a score on both sides. So a search in which every second question crashed was judged by the other half,
and the gate said "pass". Now lost cases are counted and named, and the result is "cannot tell".

**No change was taken for certainty.** The interval of a difference came from the bootstrap, which draws new samples
from the measured differences. If all of them are 0, so is every sample, and five unchanged questions seemed to prove
that nothing got worse. In a simulation with 39 cases and rare failures, the "95 %" interval contained the truth in only
55 % of the runs. It is now calculated as if one more case had got better and one worse, which keeps its promise in
[every simulated case](../tests/unit/test_stats.py).

**The same search was worse on another computer.** The search gate passed on GitHub, and after the next commit it could
not tell, although nothing in the search had changed. The embedding model is compressed, and every kind of processor
calculates with it a little differently. Even on one laptop, similarities move by up to 0.003 when the model runs on the
processor instead of the graphics chip. That only matters at the edge. For three of the 85 questions the evidence is in
fifth place, and the sixth passage is just 0.0005, 0.0007 and 0.0027 less similar. When one of them drops out, a loss of
five points can no longer be ruled out. So a baseline is only exact on the computer where it was measured. The job on
GitHub now [tolerates the loss of these three](../.github/workflows/ci.yml), and everywhere else the limit is as strict
as before.

## Try it

```bash
uv run lab eval run --pipeline baseline --pipeline small    # two models, 100 questions each
uv run lab eval compare baseline small                      # what changed, question by question
uv run lab eval run --pipeline hybrid --retrieval-only      # only the search, takes seconds
uv run lab eval report small                                # every failure with its reason
uv run lab judge calibrate                                  # is the judge any good?
uv run lab judge run small --sample 25                      # let it grade a finished run, 15 to 20 seconds per answer
uv run lab judge frameworks small                           # with DeepEval and RAGAS, after: uv sync --all-extras
uv run lab dataset check                                    # is every quote in its document? Needs Ollama for the index
uv run lab eval export results.json.xz                      # the latest runs with every answer, for another computer
```

To test your own documents, put them into a folder with a `manifest.yaml` like
[`datasets/corpus`](../datasets/corpus/manifest.yaml), write questions in the same format, and name both:

```bash
uv run lab dataset check --path mine.jsonl --corpus my_documents
uv run lab eval run --dataset mine.jsonl --corpus my_documents
```

The *Dataset manager* in the web interface edits the questions about the sample documents, and refuses quotes that do
not exist.

## Decisions and alternatives

| Decision | Alternatives | Reason |
|---|---|---|
| Own metrics decide, DeepEval and RAGAS as a cross-check | Only a framework | A number that can block a release has to be explainable. Metrics with the same name also measure different things in the two libraries |
| Rules decide, the judge comments | The judge decides | Rules give the same result every time. A small local judge makes mistakes, and its error rate is known |
| Tests run in a workspace of their own | The normal database | Yesterday's upload must not change today's score |
| Answers are reused if nothing changed | Always generate again | Grading 100 stored answers takes 3 seconds and not 13 minutes, so mistakes in a grader can be fixed quickly. After a change of settings, documents, rights, models or the program itself, everything is asked again |
| Wilson interval for shares | p ± 1.96·√(p(1−p)/n), bootstrap | Both claim perfect certainty after 12 of 12 |
| Bonett-Price interval for differences | Bootstrap | See above. It is a little too wide for metrics such as MRR, which is the safe side for a gate |

## What can go wrong

- **The test set is too easy.** If two models both pass 95 %, it says little about which is better.
- **Tuning on the test set**, on purpose or by looking at it too often.
- **A lucky guess passes.** The *Evaluation lab* marks answers that were correct although the evidence was not in the
  prompt, if you let it show all cases.
- **Metrics with the same name.** Faithfulness in RAGAS counts claims that follow from the sources. DeepEval by default
  only subtracts those that contradict them.
- **Results of two computers are mixed.** The answers may be the same, but the times are not. Runs from a file are
  marked, a new run never uses their answers, and nothing compares their speed.
- **A laptop falls asleep during a run**, and one answer seems to take 40 minutes. The runner notices and asks again.

## Finding the cause of a bad result

1. `lab eval compare <before> <after>` lists the questions that changed. Start there and not with the average.
2. Look at the name of the failure. `retrieval_miss` is a matter of search, `wrong_answer` of the model or the prompt.
3. Read the answer. If it is right, the label or the grader is wrong. That happens more often than expected.
4. If the judge disagrees with you, check its calibration for that criterion first.

## Limitations

- 100 questions about 11 short documents. A drop of less than about 14 points can easily go unnoticed.
- The documents and questions were written for this project. Real questions are messier.
- Rules look for key phrases. A correct conclusion with a wrong reason passes, unless the judge or a person notices.
- Refusals are recognised by their wording. Every new model finds another way to say it, so read the failures of the
  category `unanswerable` first.
- Most of the labelled answers for the judge are short and contain clear mistakes. Subtle ones are harder, so it is
  probably worse in reality.

## Questions an interviewer may ask

**How do you evaluate a RAG system?** Search and answer separately, on fixed questions with known evidence. The search
sets the upper limit for the answers.

**Why can't you trust an LLM judge?** It has its own error rate, favours positions and styles, and can be talked into
things by the text it grades. So measure its agreement with known labels, for good and for bad answers separately.

**Why kappa and not accuracy?** If 90 % of the answers are good, a judge that always says "good" is 90 % accurate and
useless. Its kappa is 0.

**How many test cases are enough?** It depends on the smallest change you want to notice. To find a drop in four of five
tries, it has to be about 23 points with 50 cases, 14 with 100 and 9 with 200. This assumes that 6 in 100 answers also
change in the other direction by chance.

**When is a regression real?** When the interval of the paired difference excludes the drop you are willing to accept.
