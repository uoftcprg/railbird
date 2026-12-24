"""Access Anthropic only when submitting or retrieving a batch."""

from functools import cache
from os import environ
from pathlib import Path


@cache
def batches():
    from anthropic import Anthropic

    key = environ.get('ANTHROPIC_API_KEY')
    if not key and Path('.env').is_file():
        for line in Path('.env').read_text().splitlines():
            name, _, value = line.partition('=')
            if name.strip() == 'ANTHROPIC_API_KEY':
                key = value.strip().strip('"\'')
                break

    if not key:
        raise SystemExit('Set ANTHROPIC_API_KEY to run the model steps.')

    return Anthropic(api_key=key).messages.batches
