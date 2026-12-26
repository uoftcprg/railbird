"""Compare kept hands with the 83 annotations of WSOP 2023 Event 43."""

import argparse
import collections
import re
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

from corrections import corrected

STUD = {'F7S', 'F7S/8', 'FR'}
DRAW = {'N2L1D', 'F2L3D', 'FB'}
FORCED = (
    'antes',
    'blinds_or_straddles',
    'bring_in',
    'small_bet',
    'big_bet',
    'min_bet',
)


def cards(text):
    return re.findall(r'[2-9TJQKA?][shdc?]', text)


def surname(name):
    return name.split()[-1].upper()


def parse(hand):
    """Reduce a PHH table to what the comparison needs."""
    n = len(hand['starting_stacks'])
    hole = collections.defaultdict(list)  # player -> every card dealt to them
    discards = collections.defaultdict(list)
    board = []
    betting = []

    for action in hand['actions']:
        action = action.split('#')[0].strip()
        parts = action.split()

        if parts[:2] == ['d', 'dh']:
            hole[int(parts[2][1:])] += cards(parts[3])
        elif parts[:2] == ['d', 'db']:
            board.append(tuple(sorted(cards(parts[2]))))
        elif parts[1] == 'sd':
            player = int(parts[0][1:])
            thrown = cards(parts[2]) if len(parts) > 2 else []
            discards[player].append(len(thrown))
            betting.append(f'{parts[0]} sd {len(thrown)}')
        elif parts[1] == 'sm':
            continue
        elif parts[1] == 'pb':
            betting.append(f'{parts[0]} pb')
        else:
            betting.append(' '.join(parts[:3]))

    forced = {}

    for key in FORCED:
        value = hand.get(key)

        if isinstance(value, list):
            value = [int(v) for v in value]
            value = value if any(value) else None
        elif value is not None:
            value = int(value) or None

        forced[key] = value

    if hand['variant'] in STUD | {'FT', 'FO/8', 'F2L3D', 'FB'}:
        forced['min_bet'] = None  # limit games have no min_bet

    return {
        'variant': hand['variant'],
        'players': [surname(p) for p in hand['players']],
        'stacks': [int(s) for s in hand['starting_stacks']],
        'forced': forced,
        'hole': {i: hole.get(i, []) for i in range(1, n + 1)},
        'board': board,
        'betting': betting,
        'finish': [int(s) for s in hand.get('finishing_stacks', [])],
        'time': hand.get('_time'),
    }


def known(hand):
    seen = {c for cs in hand['hole'].values() for c in cs if '?' not in c}

    return seen | {c for street in hand['board'] for c in street}


def diff(gt, ours):
    """Return the set of fields in which ours differs from gt."""
    wrong = set()

    if ours['variant'] != gt['variant']:
        wrong.add('variant')

    if ours['players'] != gt['players']:
        wrong.add('players')

    if ours['stacks'] != gt['stacks']:
        wrong.add('stacks')

    if ours['forced'] != gt['forced']:
        wrong.add('forced')

    if ours['board'] != gt['board']:
        wrong.add('board')

    if ours['betting'] != gt['betting']:
        wrong.add('actions')

    if ours['finish'] != gt['finish']:
        wrong.add('finish')

    if len(ours['hole']) == len(gt['hole']):
        for i, truth in gt['hole'].items():
            mine = ours['hole'][i]
            unknown_truth = '?' in ''.join(truth) or not truth
            read = [c for c in mine if '?' not in c]

            if unknown_truth:  # the annotator did not record these cards
                continue

            if set(read) - set(truth):
                wrong.add('hole')
            elif (
                gt['variant'] not in DRAW
                and gt['variant'] not in STUD
                and (sorted(mine) != sorted(truth))
            ):
                wrong.add('hole-unknown')
            elif len(read) != len(truth):
                wrong.add('hole-unknown')
    else:
        wrong.add('hole')

    return wrong


def sorted_by_street(held, gt):
    if gt['variant'] in STUD:
        return held[:2] and sorted(held[:2]) + held[2:]  # down cards unordered

    return sorted(held)


def seconds(time):
    h, m, s = map(int, time.split(':'))

    return 3600 * h + 60 * m + s


def pair(gts, ours, window=None):
    """Greedy one-to-one pairing by shared known cards (and time, if given)."""
    scores = []

    for i, g in enumerate(gts):
        for j, o in enumerate(ours):
            shared = len(known(g) & known(o))
            total = len(known(o)) or 1

            if (
                window is not None
                and abs(seconds(g['time']) - seconds(o['time'])) > window
            ):
                continue

            if shared >= 3 and shared / total >= 0.5:
                scores.append((shared / total, shared, i, j))

    pairs, used_g, used_o = {}, set(), set()

    for _, _, i, j in sorted(scores, reverse=True):
        if i not in used_g and j not in used_o:
            pairs[i] = j
            used_g.add(i)
            used_o.add(j)

    return pairs


def folds(h):
    variant = h['variant']
    players = [surname(x) for x in h['players']]
    assert len(set(players)) == len(players)
    street = 0
    drawn = Counter()
    holdings = defaultdict(list)
    prefix = []
    out = {}
    for action in h['actions']:
        bits = action.split('#')[0].split()
        if bits[:2] == ['d', 'dh']:
            holdings[bits[2]].extend(cards(bits[3]))
        elif bits[:2] == ['d', 'db']:
            street += 1
        elif bits[1] == 'sd':
            drawn[bits[0]] += 1
            if len(bits) > 2:
                for c in cards(bits[2]):
                    holdings[bits[0]].remove(c)
        elif bits[1] != 'sm':
            pid = bits[0]
            nm = players[int(pid[1:]) - 1]
            if bits[1] == 'f':
                st = (
                    len(holdings[pid]) - 3
                    if variant in STUD
                    else drawn[pid]
                    if variant in DRAW
                    else street
                )
                k = (nm, variant, st)
                assert k not in out
                out[k] = dict(
                    pid=pid,
                    cards=''.join(sorted(holdings[pid])),
                    ordered=''.join(sorted_by_street(holdings[pid], h)),
                    prefix=tuple(prefix),
                )
            prefix.append((nm, ' '.join(bits[1:])))
    return out


def complete(cards):
    return bool(cards) and '?' not in cards


def report(label, correct, predicted, reference):
    def rate(total):
        if not total:
            return 'undefined'
        return f'{correct}/{total} ({correct / total:.1%})'

    print(f'  {label}: precision {rate(predicted)}, recall {rate(reference)}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        'reference', type=Path, help='path to phh-dataset/data/wsop/2023/43/5'
    )
    parser.add_argument(
        'predictions',
        nargs='?',
        type=Path,
        default=Path(__file__).parent,
        help='supplement evaluation directory (default: this directory)',
    )
    args = parser.parse_args()
    files = sorted(args.reference.glob('*.phh'))
    assert len(files) == 83, 'Expected the original set of 83 hand histories.'
    manual = [tomllib.loads(corrected(f)) for f in files]
    original = [tomllib.loads(f.read_text()) for f in files]
    for f, a, b in zip(files, manual, original):
        a['_time'] = b['_time'] = f.stem.replace('-', ':')
    gt = list(map(parse, manual))
    before = list(map(parse, original))
    reference = {
        (i, k): v['cards']
        for i, h in enumerate(manual)
        for k, v in folds(h).items()
    }
    known = {k: v for k, v in reference.items() if complete(v)}
    flop = {
        i
        for i, g in enumerate(gt)
        if g['variant'] in {'FT', 'NT', 'FO/8', 'PO'}
    }
    matched = {}
    right = {}
    for run in ('2s', '8s', 'rules'):
        data = args.predictions / f'{run}.phhs'
        hands = list(tomllib.loads(data.read_text()).values())
        our = list(map(parse, hands))
        pairs = pair(gt, our, window=120)

        def exact(ref):
            return {
                i
                for i, j in pairs.items()
                if not diff(ref[i], our[j]) - {'hole-unknown'}
            }

        recovered = exact(gt)
        full = {i for i, j in pairs.items() if not diff(gt[i], our[j])}
        print(
            run,
            'kept',
            len(our),
            'exact before and after corrections',
            len(exact(before)),
            len(recovered),
            'including all known cards',
            len(full),
            'hold’em and Omaha',
            len(flop & recovered),
            '/',
            len(flop),
        )
        if run == 'rules':
            continue

        # Precision includes predictions from hands we could not pair.
        predicted = [folds(h) for h in hands]
        fold_count = sum(len(f) for f in predicted)
        card_count = sum(
            complete(v['cards']) for f in predicted for v in f.values()
        )
        got = {
            (i, k): v['cards']
            for i, j in pairs.items()
            for k, v in predicted[j].items()
        }
        matched[run] = got.keys() & reference.keys()
        right[run] = {k for k in known if got.get(k) == known[k]}
        report('Exact hands', len(recovered), len(our), len(gt))
        report(
            'Who folded and when',
            len(matched[run]),
            fold_count,
            len(reference),
        )
        report(
            'Also what they folded',
            len(right[run]),
            card_count,
            len(known),
        )
    both = matched['2s'] & matched['8s'] & known.keys()
    print(
        'Shared folds with known cards',
        len(both),
        'right only at 2s',
        len((both & right['2s']) - right['8s']),
        'right only at 8s',
        len((both & right['8s']) - right['2s']),
    )


if __name__ == '__main__':
    main()
