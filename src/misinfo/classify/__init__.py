"""Sentence classification: the interface, the classifiers, and the step
that runs them over a run's sentences (see run.py)."""
from __future__ import annotations

from misinfo.classify.base import Classifier


def get_classifier(name: str) -> Classifier:
    if name == "demo":
        from misinfo.classify.demo import DemoClassifier
        return DemoClassifier()
    if name == "jev":
        from misinfo.classify.jev import JevClassifier
        from misinfo.config import typesafe_api_key
        return JevClassifier(typesafe_api_key())
    raise ValueError(f"unknown classifier {name!r}")
