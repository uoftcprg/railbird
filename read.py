"""Transcribe the TV graphics of every frame with Claude (Message Batches API).

Usage: python read.py data/frames/*

Each frame is read as three crops (the player boxes, the top strip and the
lower-right corner), each with its own short prompt: small, focused requests
read cards far more reliably than one request for the whole frame. Writes
data/reads/<video>/<chunk>.jsonl. Re-run to resume.
"""

from base64 import b64encode
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from io import BytesIO
from pathlib import Path
from sys import argv
from time import sleep
import json

from PIL import Image

from batch import batches

MODEL = 'claude-haiku-5-5'
BATCH_SIZE = 1000  # frames per batch (a batch must be under 256 MB)
CROPS = {  # name: (box as fractions of the frame, every n-th frame, prompt)
    'players': (
        (0, .17, .36, .95),  # wide enough for five hole cards (Big O)
        1,
        'This is the lower-left corner of a frame of a poker TV broadcast. '
        'Transcribe each player box, top to bottom, one per line as "NAME | '
        'CARDS | ACTION | STACK": CARDS like "Ah Td" (ranks AKQJT98765432, '
        'suits s h d c read from the symbol shape; ?? for a face-down card; '
        '"TOP ROW / BOTTOM ROW" if the box has two rows of cards), ACTION is '
        'the action text verbatim (e.g. "RAISE TO 2.7M"), STACK is the chip '
        'count in the box if any; leave a field empty if absent. Reply with '
        'only these lines, or NONE if there are no player boxes.',
    ),
    'table': (
        (0, .03, 1, .17),
        3,
        'This is the top strip of a frame of a poker TV broadcast. Transcribe '
        'the blinds/limits/antes line as "HEADER: ..." (e.g. "HEADER: BLINDS '
        '500K/1M | BB ANTE 1M") and then each player, left to right, one per '
        'line as "NAME STACK", adding D, SB or BB if that marker is next to '
        'the player. Reply with only these lines, or NONE if there is no such '
        'strip.',
    ),
    'corner': (
        (.7, .7, 1, .95),
        1,
        'This is the lower-right corner of a frame of a poker TV broadcast. '
        'Transcribe its graphics as "BOARD: ..." (community cards like "6s 7s '
        '5d Js", ranks AKQJT98765432, suits s h d c read from the symbol '
        'shape; two boards: "BOARD 1 / BOARD 2"), "POT: ..." and "OTHER: ..." '
        '(any other text, e.g. the event or game name), skipping absent '
        'items. Reply with only these lines, or NONE if there are no '
        'graphics.',
    ),
}


def requests(path):  # one request per crop to read in this frame
    frame = Image.open(path)
    width, height = frame.size
    scale = 1080 / height

    for name, ((x0, y0, x1, y1), every, prompt) in CROPS.items():
        if (int(path.stem) - 1) % every:
            continue

        crop = frame.crop((x0 * width, y0 * height, x1 * width, y1 * height))
        crop = crop.resize(
            (round(crop.width * scale), round(crop.height * scale)),
        )
        buffer = BytesIO()

        crop.save(buffer, 'JPEG', quality=80)

        image = {
            'type': 'base64',
            'media_type': 'image/jpeg',
            'data': b64encode(buffer.getvalue()).decode(),
        }

        yield {
            'custom_id': f'{path.stem}-{name}',
            'params': {
                'model': MODEL,
                'max_tokens': 1000,
                'thinking': {'type': 'disabled'},
                'output_config': {'effort': 'low'},
                'messages': [
                    {
                        'role': 'user',
                        'content': [
                            {'type': 'image', 'source': image},
                            {'type': 'text', 'text': prompt},
                        ],
                    },
                ],
            },
        }


def run(frames, chunk):  # submit or collect one batch; return True when done
    reads = Path('data/reads') / frames.name / f'{chunk:03d}.jsonl'
    batch = reads.with_suffix('.batch')
    rows = defaultdict(dict)

    if reads.exists():
        return True

    if not batch.exists():
        paths = sorted(frames.glob('*.jpg'))[chunk * BATCH_SIZE:]
        batch_requests = [
            request
            for path in paths[:BATCH_SIZE]
            for request in requests(path)
        ]
        id_ = batches().create(requests=batch_requests).id

        batch.parent.mkdir(parents=True, exist_ok=True)
        batch.write_text(id_)

        return False

    id_ = batch.read_text()

    if batches().retrieve(id_).processing_status != 'ended':
        return False

    for result in batches().results(id_):
        frame, name = result.custom_id.split('-')

        if result.result.type == 'succeeded':
            content = result.result.message.content
            text = next(b.text for b in content if b.type == 'text')
            rows[int(frame)][name] = text.strip()

    with open(reads, 'w') as file:
        for frame, row in sorted(rows.items()):
            file.write(json.dumps({'frame': frame, **row}) + '\n')

    batch.unlink()

    return True


def try_run(task):
    try:
        return run(*task)
    except Exception as error:  # e.g. too many batches queued; retry later
        print(task, repr(error))

        return False


def main():
    tasks = [
        (frames, chunk)
        for frames in map(Path, argv[1:])
        if not frames.name.endswith('.temp')  # still being extracted
        for chunk in range(-(-len(list(frames.glob('*.jpg'))) // BATCH_SIZE))
    ]

    while tasks:
        with ProcessPoolExecutor(4) as executor:
            done = list(executor.map(try_run, tasks))

        tasks = [task for task, done in zip(tasks, done) if not done]
        print(len(tasks), 'batches to go')

        if tasks:
            sleep(60)


if __name__ == '__main__':
    main()
