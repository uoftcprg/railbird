"""Check coverage between the first and last matched posts on the final day."""

import json
import re
import tomllib
from collections import defaultdict
from pathlib import Path

import checked as p


def live():
    events = defaultdict(list)
    for path in sorted((p.source / 'hands').glob('WSOP 2024 *.phhs')):
        num = re.search(r'Event #(\d+)', path.stem)
        event = (
            f'event-{num[1]}-'
            if num
            else r'(?:event-\d+-\d+-wsop-)?main-event/'
        )
        (day,) = [d for d in p.days if re.search(f'/2024-wsop/{event}', d)]
        events[day].append(path)
    return events


def kept(day, paths):
    allhands = []
    deals = defaultdict(list)
    for path in paths:
        for h in tomllib.loads(path.read_text()).values():
            if (path.stem, h['_time']) in p.replays:
                continue
            allhands.append(h)
            board = [
                act[5:] for act in h['actions'] if act.startswith('d db ')
            ]
            if not board or len(board[0]) != 6 or '?' in board[0]:
                continue
            key = (day, tuple(sorted(re.findall(r'..', board[0]))))
            h.update(board=board)
            deals[key].append(h)
    return allhands, deals


def cases(day, paths):
    hh, v = kept(day, paths)
    posts = [json.loads(x) for x in Path(day).read_text().splitlines()]
    assert all(a['time'] <= b['time'] for a, b in zip(posts, posts[1:]))
    iid = {po['id']: i for i, po in enumerate(posts)}
    n = p.reports([day])
    pairs = p.match(v, n)
    ar = [iid[x[1]] for x in pairs.values()]
    assert len(set(ar)) >= 2
    lo, hi = min(ar), max(ar)
    for key, val in n.items():
        for pid, text, i in val:
            j = iid[pid]
            candidates = v.get(key, [])
            if lo < j < hi and len(val) == 1:
                yield bool(candidates)


def main():
    tournaments = flops = found = 0
    for day, paths in live().items():
        if any(h['variant'] != 'NT' for h in kept(day, paths)[0]):
            continue
        tournaments += 1
        interior = list(cases(day, paths))
        flops += len(interior)
        found += sum(interior)
    print('Tournaments', tournaments, 'flops recovered', found, '/', flops)


if __name__ == '__main__':
    main()
