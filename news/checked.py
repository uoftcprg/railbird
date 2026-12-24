"""Independent checks against an external set of PokerNews final-day reports.

Run from a folder with data/final-days.txt and data/posts/.
"""

import csv
import json
import re
import tomllib
import unicodedata
from collections import defaultdict
from pathlib import Path

source = Path(__file__).resolve().parents[1] / 'data'
days = Path('data/final-days.txt').read_text().splitlines()
replays = {
    (r['video'], r['time'])
    for r in csv.DictReader(
        (source / 'duplicates.csv').read_text().splitlines()
    )
    if r['folder'] == 'hands'
}
cards = re.compile(r'\[[2-9TJQKA][hscd]\]')
groups = re.compile(r'(?:\[[2-9TJQKA][hscd]\]\s*)+')
hand_number = re.compile(r'\bhand\s*#\s*\d+\s*[:\-.]?\s*', re.I)
word = re.compile(r"(?<![\w'’.-])[\w'’.-]+")
opening = re.compile(
    r"^\s*((?:[^\W\d_][\w.’'-]*\s+){1,4})(raised|opened) to "
    r'(\d{1,3}(?:,\d{3})+)(?![\d,.]\d)(?!\s*(?:million|thousand))',
    re.I,
)
named_pair = re.compile(
    r"([^\W\d_][\w.’'-]*)\s*:\s*(\[[2-9TJQKA][hscd]\])\s*"
    r'(\[[2-9TJQKA][hscd]\])(?!\s*\[)'
)


def name(s):
    return ''.join(
        x for x in unicodedata.normalize('NFKD', s.lower()) if x.isalpha()
    )


def railbird():
    by_flop = defaultdict(list)
    events = set()
    for path in sorted((source / 'hands').glob('WSOP *.phhs')):
        year = path.name.split()[1]
        num = re.search(r'Event #(\d+)', path.stem)
        if num:
            event = f'event-{num[1]}-'
        elif 'Tournament of Champions' in path.stem:
            event = 'tournament-of-champions/'
        elif 'Main Event' in path.stem:
            event = r'(?:event-\d+-\d+-wsop-)?main-event/'
        else:
            raise ValueError(path)
        (day,) = [d for d in days if re.search(f'/{year}-wsop/{event}', d)]
        if '/2023-wsop/event-43-' in day:
            continue
        events.add(day)
        category = 'live' if year == '2024' else 'edited'
        for h in tomllib.loads(path.read_text()).values():
            if (path.stem, h['_time']) in replays or h['variant'] != 'NT':
                continue
            board = [
                act[5:] for act in h['actions'] if act.startswith('d db ')
            ]
            if not board or len(board[0]) != 6 or '?' in board[0]:
                continue
            key = (day, tuple(sorted(re.findall(r'..', board[0]))))
            h.update(category=category, board=board)
            by_flop[key].append(h)
    return events, by_flop


def reports(events):
    by_flop = defaultdict(list)
    for day in sorted(events):
        for line in Path(day).read_text().splitlines():
            post = json.loads(line)
            for item in hand_number.split(post['text']):
                # Require the word 'flop' and one card group of three or more,
                # consisting of exactly three consecutive card symbols.
                if 'flop' not in item.lower():
                    continue
                long = [
                    b
                    for b in groups.finditer(item)
                    if len(cards.findall(b.group())) >= 3
                ]
                if len(long) != 1:
                    continue
                (b,) = long
                c = cards.findall(b.group())
                if len(c) != 3:
                    continue
                key = (day, tuple(sorted(card[1:-1] for card in c)))
                by_flop[key].append((post['id'], item, b.start()))
    return by_flop


def match(videos, news):
    pairs = {}
    for key, hh in videos.items():
        if len(hh) != 1 or len(news[key]) != 1:
            continue
        (h,) = hh
        ((pid, item, i),) = news[key]
        players = {name(x) for x in h['players']}
        if re.search(r'\b(?:next hand|later)\b', item, re.I):
            continue
        # Only count the last token of a capitalized name. In particular,
        # 'James Scott' must not match both 'JAMES' and 'SCOTT'.
        mentions = {
            name(m[0])
            for m in word.finditer(item)
            if m[0][0].isupper()
            and not re.match(r'[ \t]+[A-Z]', item[m.end():])
        }
        if len(players & mentions) >= 2:
            pairs[key] = (h, pid, item, i)
    return pairs


def score(pairs):
    raises, holds = [], []
    for key, (h, pid, text, i) in pairs.items():
        row = dict(
            source=h['category'],
            day=key[0],
            pid=pid,
            flop=key[1],
            video=h['event'],
            time=h['_time'],
        )
        nm = [name(x) for x in h['players']]
        m = opening.match(text[:i])
        if m and all(w[0].isupper() for w in m[1].split()):
            actor = m[1].split()[-1]
            amount = int(m[3].replace(',', ''))
            # Count reported openers even when the players disagree.
            # A repeated surname would make the comparison ambiguous.
            assert nm.count(name(actor)) <= 1
            before = h['actions'][
                : h['actions'].index('d db ' + h['board'][0])
            ]
            found = [a.split() for a in before if ' cbr ' in a]
            if found:
                person = h['players'][int(found[0][0][1:]) - 1]
                wager = int(found[0][2])
            else:
                person = '-'
                wager = 0
            raises.append(
                dict(
                    row,
                    actor=actor,
                    amount=amount,
                    person=person,
                    wager=wager,
                    ok=name(actor) == name(person) and wager == amount,
                )
            )
        checked = set()
        for m in named_pair.finditer(text):
            actor = m[1]
            expected = sorted([m[2][1:-1], m[3][1:-1]])
            if nm.count(name(actor)) != 1:
                continue
            p = nm.index(name(actor)) + 1
            assert p not in checked
            checked.add(p)
            hole = [
                a.split()[-1]
                for a in h['actions']
                if a.startswith(f'd dh p{p} ')
            ]
            actual = sorted(re.findall('..', hole[0])) if hole else []
            holds.append(
                dict(
                    row,
                    actor=actor,
                    expected=expected,
                    actual=actual,
                    ok=expected == actual,
                )
            )
    return raises, holds


if __name__ == '__main__':
    ev, v = railbird()
    n = reports(ev)
    pairs = match(v, n)
    r, c = score(pairs)
    print(
        'both outcomes combined',
        len({(o['day'], o['flop']) for o in r + c}),
        len({o['day'] for o in r + c}),
    )
    print('pairs', len(pairs), 'events', len({key[0] for key in pairs}))
    for title, group in [('raise', r), ('cards', c)]:
        for source in ('edited', 'live', 'all'):
            sub = [
                o for o in group if source == 'all' or o['source'] == source
            ]
            print(
                title,
                source,
                'events',
                len({o['day'] for o in sub}),
                'hands',
                len({(o['day'], o['flop']) for o in sub}),
                'agree',
                sum(o['ok'] for o in sub),
                'of',
                len(sub),
            )
            if title == 'raise':
                print(
                    'raiser',
                    sum(name(o['actor']) == name(o['person']) for o in sub),
                )
            else:
                print(
                    'rank',
                    sum(
                        sorted(c[0] for c in o['expected'])
                        == sorted(c[0] for c in o['actual'])
                        for o in sub
                    ),
                )
