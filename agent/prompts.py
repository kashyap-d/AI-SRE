"""Versioned prompts: each step's system prompt is a Markdown file; its short hash is recorded with every model
call (in traces and events), so a change in behaviour can be traced to a prompt change."""

import hashlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).parent / "prompts"


@dataclass(frozen=True)
class Prompt:
    name: str
    text: str
    version: str  # first 10 hex chars of the file's SHA-256


@lru_cache
def load(name: str) -> Prompt:
    text = (PROMPTS_DIR / f"{name}.md").read_text()
    return Prompt(name, text, hashlib.sha256(text.encode()).hexdigest()[:10])
