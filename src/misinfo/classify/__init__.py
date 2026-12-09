"""Sentence classification: the interface, the classifiers, and the step
that runs them over a run's sentences (see run.py)."""
from __future__ import annotations

from misinfo.classify.base import Classifier


def get_classifier(name: str) -> Classifier:
    if name == "demo":
        from misinfo.classify.demo import DemoClassifier
        return DemoClassifier()
    raise ValueError(f"unknown classifier {name!r}")
