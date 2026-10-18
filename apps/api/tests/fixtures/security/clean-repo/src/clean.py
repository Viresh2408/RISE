"""Fixture twin of vuln-repo/src/app.py minus every vulnerability the
scanners under test target. Used by the clean-repor negative-test path. No
tokens, no eval, no pickle, no shell=True, no SQL string building.
"""


def add(a: int, b: int) -> int:
    return a + b


def render(name: str) -> str:
    return f"hello, {name}"
