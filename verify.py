"""Reproduce the collection statistics from the archived proposals and logs."""

from argparse import ArgumentParser
from bisect import bisect_right
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
import csv
import json
import re
import tomllib
import unicodedata


DATA = Path(__file__).resolve().parent / 'data'


def seconds(timestamp):
    hours, minutes, secs = map(int, timestamp.split(':'))
    return hours * 3600 + minutes * 60 + secs


def surname(name):
    return ''.join(
        c for c in unicodedata.normalize('NFKD', name.upper()) if c.isalpha()
    )


def chip_pots(line):
    """Read amounts in chips, skipping incomplete readings and other units."""
    if line.startswith('TABLE:'):
        return
    for field in re.findall(r'\bPOT:\s*([^;|]*)', line):
        amount = 0
        for part in field.split('/'):
            match = re.fullmatch(
                r'\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*([KM]?)\s*',
                part,
            )
            if not match:
                break
            scale = {'': 1, 'K': 1000, 'M': 1000000}[match[2]]
            amount += int(Decimal(match[1].replace(',', '')) * scale)
        else:
            yield amount


def read_log(path, proposals):
    """Assign each reading to the most recent proposed start time."""
    times = sorted({seconds(p['time']) for p in proposals})
    pots = defaultdict(int)
    markers = defaultdict(set)
    for line in path.read_text(encoding='utf-8').splitlines():
        match = re.match(r'\[([0-9:]+)\] (.*)', line)
        if not match:
            continue
        i = bisect_right(times, seconds(match[1])) - 1
        if i < 0:
            continue
        start = times[i]
        for amount in chip_pots(match[2]):
            pots[start] = max(pots[start], amount)
        for field in match[2].split('||')[0].split(';'):
            if re.search(r'\bFOLD\b', field):
                markers[start].add(surname(field.split('|')[0]))
    return pots, markers


def starting_cards(hand, proposal, markers, folds):
    names = list(map(surname, hand['players']))
    proposed = {a.strip() for a in proposal['actions']}
    initial = {}
    for i, action in enumerate(hand['actions'], 1):
        fields = action.split()
        if fields[:2] == ['d', 'dh']:
            # The third card in stud is dealt face up.
            cards = fields[3]
            if hand['variant'] in {'F7S', 'F7S/8', 'FR'}:
                cards = cards[:4]
            initial.setdefault(fields[2], cards)
        if fields[1] == 'f':
            player = fields[0]
            name = names[int(player[1:]) - 1]
            marker = name in markers and names.count(name) == 1
            known = '?' not in initial.get(player, '??')
            source = 'Opus' if action in proposed else 'PokerKit'
            folds.append(
                (
                    hand['event'],
                    hand['hand'],
                    hand['_time'],
                    i,
                    player,
                    source,
                    int(marker),
                    int(known),
                )
            )
    return len(initial) == len(names) and '?' not in ''.join(initial.values())


def compare_stacks(previous, hand, counts):
    finish = dict(
        zip(previous['players'], previous['finishing_stacks'], strict=True)
    )
    start = dict(zip(hand['players'], hand['starting_stacks'], strict=True))
    if finish.keys() != start.keys() or not (
        len(finish) == len(previous['players']) == len(hand['players'])
    ):
        return
    counts['pairs'] += 1
    counts['equal'] += finish == start
    if previous['variant'] == 'NT' and not any(
        a.startswith('d db ') for a in previous['actions']
    ):
        counts['preflop'] += 1
        counts['equal_preflop'] += finish == start


def replay(proposal, hand, path):
    from hands import check

    # check() writes the error into the proposal. Keep the original intact.
    history = check(proposal.copy())
    if history is None:
        assert hand is None, (path.name, proposal['time'])
        return False
    if hand is None:
        # The released split-pot repairs are stored separately.
        repair = DATA / 'repaired-hands' / 'bad-pot' / path.name
        with repair.open('rb') as file:
            hands = tomllib.load(file).values()
        hand, = (h for h in hands if h['_time'] == proposal['time'])
    assert history.actions == hand['actions']
    assert history.finishing_stacks == hand['finishing_stacks']
    return True


def write_csv(path, header, rows):
    with path.open('w', newline='', encoding='utf-8') as file:
        writer = csv.writer(file)
        writer.writerow(header.split())
        writer.writerows(rows)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        '--output', type=Path, help='write the two supplement CSVs here'
    )
    parser.add_argument(
        '--replay',
        action='store_true',
        help='also replay every proposal with PokerKit',
    )
    args = parser.parse_args()

    with (DATA / 'duplicates.csv').open(encoding='utf-8', newline='') as file:
        duplicates = {
            (r['video'], r['time'])
            for r in csv.DictReader(file)
            if r['folder'] == 'hands'
        }
    files = sorted((DATA / 'hands').glob('WSOP *.phhs'))
    counts = Counter()
    by_year = Counter()
    variants = Counter()
    proposals = []
    folds = []
    for path in files:
        video = path.stem
        with path.open('rb') as file:
            kept = iter(tomllib.load(file).items())
        raw = json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
        pots, markers = read_log(path.with_suffix('.txt'), raw)
        previous = None
        for i, proposal in enumerate(raw, 1):
            time = proposal['time']
            if proposal['error'] is not None:
                proposals.append((video, i, time, '', '', ''))
                if args.replay:
                    counts['repairs'] += replay(proposal, None, path)
                # The next kept hand is no longer the next proposal.
                previous = None
                continue
            index, hand = next(kept)
            assert hand['hand'] == int(index) and hand['event'] == video
            assert (
                hand['_time'] == time
                and hand['players'] == proposal['players']
            )
            assert hand['variant'] == proposal['variant']
            if args.replay:
                replay(proposal, hand, path)
            by_year[hand['year']] += 1
            variants[hand['variant']] += 1
            start = seconds(time)
            proposals.append(
                (video, i, time, index, proposal['pot'], pots[start])
            )
            counts['pots'] += proposal['pot'] == pots[start]
            counts['complete'] += starting_cards(
                hand, proposal, markers[start], folds
            )
            if hand['year'] != 2024 or (video, time) in duplicates:
                previous = None
                continue
            if previous:
                compare_stacks(previous, hand, counts)
            previous = hand
        assert next(kept, None) is None

    known = sum(row[-1] for row in folds)
    supplied = sum(row[5] == 'PokerKit' for row in folds)
    marked = sum(row[-2] for row in folds)
    kept_count = by_year.total()
    print(
        len(files),
        'broadcasts,',
        kept_count,
        'of',
        len(proposals),
        'proposals kept',
    )
    print('By year', dict(sorted(by_year.items())))
    print('By variant', dict(variants.most_common()))
    print('Pot agreement', counts['pots'], '/', kept_count)
    print('Complete starting deals', counts['complete'])
    print(
        'Known cards on folds',
        known,
        '/',
        len(folds),
        'PokerKit supplied',
        supplied,
        'FOLD in log',
        marked,
    )
    print('All stacks agree', counts['equal'], '/', counts['pairs'])
    print('Preflop hold’em', counts['equal_preflop'], '/', counts['preflop'])
    assert (len(files), len(proposals), kept_count, by_year[2024]) == (
        183,
        6057,
        5726,
        3903,
    )
    assert (counts['complete'], len(folds), known, supplied) == (
        4683,
        14701,
        13118,
        77,
    )
    assert counts['pots'] == 5615 and marked == 9367
    assert (counts['equal'], counts['pairs']) == (3482, 3605)
    assert (counts['equal_preflop'], counts['preflop']) == (1371, 1408)
    if args.replay:
        assert counts['repairs'] == 11
        print(f"Replayed {kept_count} hands and {counts['repairs']} repairs")
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
        write_csv(
            args.output / 'proposals.csv',
            'video proposal time hand pot pot_in_log',
            proposals,
        )
        write_csv(
            args.output / 'fold_sources.csv',
            'video hand time action_index_1based actor source '
            'transcript_marker known_starting_cards',
            folds,
        )


if __name__ == '__main__':
    main()
