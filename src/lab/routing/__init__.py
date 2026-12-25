"""Choosing a language model for each question.

Nobody can tell reliably from a question alone how hard it is, and asking a small model to judge that only moves the
problem. The rules here use facts that are known before generating: how the question is built, how well the search
matched, how long the prompt is and what this machine can run. Whether that is good enough is an empirical question,
so `lab route evaluate` compares every decision with what both models really answered.
"""
