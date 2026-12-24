"""Big blind decisions and the suited versus offsuit comparison."""

import csv
import itertools
import re
import tomllib
import warnings
from collections import Counter, namedtuple
from pathlib import Path

from pokerkit import HandHistory

root = Path(__file__).resolve().parent / 'data'
with (root / 'duplicates.csv').open() as f:
    duplicates = {
        (r['video'], r['time'])
        for r in csv.DictReader(f)
        if r['folder'] == 'hands'
    }
Obs = namedtuple('Obs', 'ranks group action source time seats')
matched = []
removed = []
sizes = Counter()
checked = Counter()
for path in sorted((root / 'hands').glob('WSOP 2024*.phhs')):
    for hand in tomllib.loads(path.read_text()).values():
        event = path.stem
        key = event, hand['_time']
        if key in duplicates:
            removed.append(key)
            continue
        if hand['variant'] != 'NT':
            continue
        n = len(hand['players'])
        if n < 3:
            continue
        posted = hand['blinds_or_straddles']
        if not (0 < posted[0] < posted[1] and not any(posted[2:])):
            continue
        bb = posted[1]
        pre = []
        for a in hand['actions']:
            if a.startswith('d dh '):
                continue
            if a.startswith('d db '):
                break
            pre.append(a.split())
        # p1 is the small blind, p2 is the big blind in these 3+ player hands.
        if len(pre) < n or [p[0] for p in pre[:n]] != [
            'p' + str(k) for k in (*range(3, n + 1), 1, 2)
        ]:
            continue
        nonfolds = [p for p in pre[: n - 1] if p[1] != 'f']
        if len(nonfolds) != 1 or nonfolds[0][1:] != ['cbr', str(2 * bb)]:
            continue
        opener = int(nonfolds[0][0][1:]) - 1
        behind = [
            s - a for s, a in zip(hand['starting_stacks'], hand['antes'])
        ]
        if min(behind[opener], behind[1]) <= 2 * bb:
            continue
        # Verify the decision independently with PokerKit.
        with warnings.catch_warnings():
            warnings.simplefilter('error')
            hh = HandHistory(
                **{k: v for k, v in hand.items() if not k.startswith('_')}
            )
            reached = False
            for state, act in hh.state_actions:
                if state.actor_index == opener:
                    assert state.street_index == 0
                    assert (
                        state.min_completion_betting_or_raising_to_amount
                        == 2 * bb
                    )
                    assert max(state.bets) == bb and state.bets[1] == bb
                    assert (
                        state.stacks[opener] + state.bets[opener]
                        == behind[opener]
                    )
                if state.actor_index == 1:
                    assert state.street_index == 0 and state.bets[1] == bb
                    assert state.stacks[1] + state.bets[1] == behind[1]
                    assert state.stacks[1] > bb and state.stacks[opener] > 0
                    assert state.checking_or_calling_amount == bb
                    assert state.bets[opener] == 2 * bb and {
                        i for i, t in enumerate(state.statuses) if t
                    } == {1, opener}
                    reached = True
                    break
            assert reached
        (cards,) = [
            a.split()[3] for a in hand['actions'] if a.startswith('d dh p2 ')
        ]
        assert len(cards) == 4
        action = pre[n - 1][1]
        assert action in ['f', 'cc', 'cbr']
        group = (
            'unknown'
            if '?' in cards
            else 'pair'
            if cards[0] == cards[2]
            else 'suited'
            if cards[1] == cards[3]
            else 'offsuit'
        )
        if group != 'unknown':
            assert re.fullmatch(r'([2-9TJQKA][cdhs]){2}', cards)
        matched.append(
            Obs(''.join(sorted(cards[::2])), group, action, *key, n)
        )
        checked[tuple('0' if a == 0 else 'ante' for a in hand['antes'])] += 1
        sizes[n] += 1
assert len(set(removed)) == len(removed) == len(duplicates) == 12
assert len(set((o.source, o.time) for o in matched)) == len(matched)
print('Replays removed before selecting', len(removed))
print(
    'Recorded decisions with qualifying conditions',
    len(matched),
    'in',
    len(set(o.source for o in matched)),
    'broadcasts',
)
print('Seat counts', sizes)
print('Antes per position', checked)
print('Action distribution', Counter((o.group, o.action) for o in matched))
print('Known BB cards', sum(o.group != 'unknown' for o in matched))
by_suit = {
    s: [o for o in matched if o.group == s] for s in ['suited', 'offsuit']
}
pairs = [
    (a, b)
    for a, b in itertools.product(*by_suit.values())
    if a.ranks == b.ranks
]
print(
    'Pairs',
    len(pairs),
    'ranks',
    len({a.ranks for a, b in pairs}),
    'unique contributing hands',
    len(set(itertools.chain.from_iterable(pairs))),
)
tab = Counter((a.action == 'f', b.action == 'f') for a, b in pairs)
print('Decision counts keyed by (suited folded,offsuit folded)', tab)
print(
    'Only offsuit folded',
    tab[False, True],
    'of',
    tab[False, True] + tab[True, False],
)
