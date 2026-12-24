"""Compare prize predictions and export the Main Event trajectories.

prizes.csv gives the top payouts from the official WSOP results used in
the paper. The names match the broadcast graphics, including five cases
with two spellings. Each row represents one place in one tournament.
"""

import argparse
import csv
import re
import sys
import tomllib
from collections import Counter, defaultdict
from math import fsum
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAIN = {2019: 73, 2021: 67, 2022: 70, 2023: 76, 2024: 81}


def event(hand):
    year, title = hand['year'], hand['event']
    number = re.search(r'Event #(\d+)', title)
    if number:
        return year, number[1]
    if 'Main Event' in title:
        return year, str(MAIN[year])
    return year, 'Tournament of Champions'


def icm(chips, payouts):
    """Sum over sets of players still in contention for the next prize."""
    n = len(chips)
    equity = [0.0] * n
    probability = [0.0] * (1 << n)
    probability[-1] = 1.0
    for subset in range((1 << n) - 1, 0, -1):
        players = [i for i in range(n) if (1 << i) & subset]
        total = sum(chips[i] for i in players)
        prize = payouts[n - len(players)]
        for i in players:
            p = probability[subset] * chips[i] / total
            equity[i] += p * prize
            probability[subset ^ (1 << i)] += p
    return equity


def rank(chips, payouts):
    order = sorted(chips, reverse=True)
    return [
        fsum(p for c, p in zip(order, payouts) if c == stack)
        / order.count(stack)
        for stack in chips
    ]


def chop(chips, payouts):
    floor = payouts[-1]
    extra = 1 - len(chips) * floor
    return [floor + extra * stack / sum(chips) for stack in chips]


def eligible_hands(data, prize_file):
    places = defaultdict(dict)
    prizes = defaultdict(dict)
    with prize_file.open(encoding='utf-8', newline='') as f:
        for row in csv.DictReader(f):
            key = int(row['year']), row['event']
            place = int(row['place'])
            prizes[key][place] = int(row['prize_usd'])
            for name in (row['screen_name'], row['alternate_spelling']):
                if name:
                    places[key][name] = place

    with (data / 'duplicates.csv').open(encoding='utf-8', newline='') as f:
        replays = {
            (r['video'], r['time'])
            for r in csv.DictReader(f)
            if r['folder'] == 'hands'
        }

    for path in sorted((data / 'hands').glob('*.phhs')):
        with path.open('rb') as f:
            hands = tomllib.load(f)
        for hand in hands.values():
            if (path.stem, hand['_time']) in replays:
                continue
            key = event(hand)
            order = [places[key].get(name, 0) for name in hand['players']]
            n = len(order)
            if sorted(order) != list(range(1, n + 1)):
                continue
            awards = [prizes[key][i] for i in range(1, n + 1)]
            yield key, hand, order, awards


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        'prizes', type=Path, help='prize/prizes.csv from the supplement'
    )
    parser.add_argument('--data', type=Path, default=HERE.parent / 'data')
    parser.add_argument(
        '--trajectory',
        action='store_true',
        help='write the 2024 Main Event equity curves as CSV',
    )
    args = parser.parse_args()
    if args.trajectory:
        writer = csv.writer(sys.stdout, lineterminator='\n')
        writer.writerow(
            ['index', 'day', 'time', 'player', 'place', 'icm_usd', 'prize_usd']
        )

    errors = {m: defaultdict(list) for m in ('ICM', 'Rank', 'Chip chop')}
    hands = 0
    days = Counter()
    for key, hand, order, awards in eligible_hands(args.data, args.prizes):
        hands += 1
        chips = hand['starting_stacks']
        total = sum(awards)
        payouts = [award / total for award in awards]
        won = [payouts[i - 1] for i in order]
        equity = icm(chips, payouts)
        for model, prediction in [
            ('ICM', equity),
            ('Rank', rank(chips, payouts)),
            ('Chip chop', chop(chips, payouts)),
        ]:
            errors[model][key].extend(
                (x - y) ** 2 for x, y in zip(prediction, won)
            )
        if key == (2024, '81'):
            day = int(hand['event'][-1])
            days[day] += 1
            if args.trajectory:
                for name, place, value in zip(hand['players'], order, equity):
                    writer.writerow(
                        [
                            sum(days.values()),
                            day,
                            hand['_time'],
                            name,
                            place,
                            round(value * total, 2),
                            awards[place - 1],
                        ]
                    )

    count = sum(map(len, errors['ICM'].values()))
    assert (hands, len(errors['ICM']), count) == (5485, 117, 21401)
    assert days == {1: 156, 2: 74}
    if args.trajectory:
        return

    print(
        f'{hands} hands in {len(errors["ICM"])} tournaments, '
        f'{count} player observations'
    )
    print(f'2024 Main Event final table: {sum(days.values())} hands')
    for model, groups in errors.items():
        mse = fsum(fsum(group) for group in groups.values()) / count
        print(f'{model} MSE: {mse:.8f}')
        if model != 'ICM':
            differences = [
                (fsum(groups[k]) - fsum(errors['ICM'][k])) / len(groups[k])
                for k in groups
            ]
            wins = sum(d > 1e-13 for d in differences)
            losses = sum(d < -1e-13 for d in differences)
            print(
                f'  ICM wins {wins}, {model} wins {losses}, '
                f'ties {len(groups) - wins - losses}'
            )


if __name__ == '__main__':
    main()
