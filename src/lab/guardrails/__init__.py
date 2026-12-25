"""Checks around the language model: on the question, on the sources and on the answer.

These rules reduce risk. They do not provide security, because a rule that recognises known attacks says nothing about
the next one. What does hold is enforced elsewhere and stays on when guardrails are off: the search only returns
documents the person may read, and the model has no tools, no network and no secrets in its prompt.
"""
