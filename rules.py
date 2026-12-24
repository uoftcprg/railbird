"""A rule-based stitcher: the baseline without a language model.

python rules.py LOG.txt [OUT.json]

Reads the same log of graphics changes that hands.py gives to Claude and
writes hands in the same JSON form, so hands.check() applies
unchanged. It covers the flop games (hold'em and Omaha, limit, pot-limit and
no-limit): the game is told from the header (BLINDS or LIMITS) and the number
of hole cards. Rules: a hand ends when a player's cards change or the pot is
reset; an action is a change of a player's action text; amounts are read from
the text, made exact with the pot when they are rounded, and all-ins are the
stack; a player who acts on a later street must have called; cards are
majority votes; the seat rotation is the first one PokerKit accepts.
"""

import collections
import copy
import difflib
import json
import re
import sys

import hands as H

CARD = r'(?:[2-9TJQKA][shdc]|\?\?)'
RAISES = ('BET', 'RAISE', 'ALL IN', 'ALL-IN', 'ALLIN', 'SHOVE')


def amount(text):
    text = re.sub(r'\d-BET', '', text.upper())
    matches = re.findall(r'(\d[\d,]*\.?\d*)\s*([KM]?)\b', text)

    if not matches:
        return None

    number, unit = matches[-1]
    value = float(number.replace(',', ''))

    return round(value * {'': 1, 'K': 1e3, 'M': 1e6}[unit])


def amounts(text):
    return [
        amount(m[0])
        for m in re.finditer(r'\d[\d,]*\.?\d*\s*[KM]?\b', text.upper())
    ]


def seconds(time):
    h, m, s = map(int, time.split(':'))

    return 3600 * h + 60 * m + s


def parse_line(line):
    time, rest = line[1:].split('] ', 1)

    if rest.startswith('TABLE:'):
        body, _, other = rest[6:].partition('||')
        parts = [p.strip() for p in body.split(';')]
        header = next(
            (p[7:].strip() for p in parts if p.startswith('HEADER:')), ''
        )
        seats = []

        for part in parts:
            match = re.match(
                r"([A-Z][A-Z'. -]*?)\s+(?:(D|SB|BB)\s+)?"
                r"([\d,.]+[KM]?)\s*(D|SB|BB)?$",
                part,
            )

            if match and not part.startswith('HEADER'):
                seats.append(
                    (match[1].strip(), amount(match[3]), match[2] or match[4])
                )

        return time, 'table', (header, seats, other.strip())

    if rest.strip() == '-':
        return time, 'gap', None

    left, _, right = rest.partition('||')
    boxes = []

    for box in left.split(';'):
        fields = [f.strip() for f in box.split('|')]

        if not fields[0]:
            continue

        fields += [''] * (4 - len(fields))
        name, cards, action, stack = fields[:4]

        if not re.fullmatch(rf'(?:{CARD}\s*)*', cards):  # a shifted field
            cards, action = '', cards + ' ' + action

        boxes.append(
            (name.upper(), tuple(re.findall(CARD, cards)), action.upper())
        )

    board = re.search(r'BOARD: ([^;]*)', right)
    pot = re.search(r'POT: ([\d,.]+[KM]?)', right)

    return (
        time,
        'state',
        (
            boxes,
            tuple(re.findall(CARD, board[1])) if board else (),
            amount(pot[1]) if pot else None,
        ),
    )


def split(lines):
    """Cut the log into hands: a hand ends when a player's cards change."""
    hands, current, held, tables, pot = [], [], {}, [], None

    for line in lines:
        try:
            time, kind, data = parse_line(line)
        except Exception:
            continue

        if kind == 'table':
            if len(data[1]) >= 2:
                tables.append((seconds(time), data))

            continue

        if kind == 'state':
            fresh = False

            if (
                data[2]
                and pot
                and data[2] < 0.5 * pot
                and len(str(data[2])) > 3
            ):
                fresh = True  # the pot was reset

            pot = data[2] or pot

            for name, cards, _ in data[0]:
                known = [c for c in cards if c != '??']

                if not known:
                    continue

                old = held.get(name)

                if old and len(set(old) & set(known)) * 2 < len(known):
                    fresh = True

            if fresh:
                if any(k == 'state' for _, k, _ in current):
                    hands.append(current)

                current = []
                held = {}
                pot = data[2]

            for name, cards, _ in data[0]:
                if any(c != '??' for c in cards):
                    held[name] = cards

        current.append((time, kind, data))

    if any(k == 'state' for _, k, _ in current):
        hands.append(current)

    starts = [
        seconds(next(t for t, k, _ in hand if k == 'state')) for hand in hands
    ]

    for i, hand in enumerate(hands):  # the strip shown just before the hand
        before = starts[i - 1] if i else -1
        after = starts[i + 1] if i + 1 < len(hands) else 10**9
        early = [d for t, d in tables if before < t <= starts[i] + 6]
        late = [d for t, d in tables if starts[i] + 6 < t < after]

        for data in early[-1:] or late[:1]:
            hand.append((None, 'table', data))

    return hands


def closest(name, names):
    """Return the seat name that a (possibly misread) box name refers to."""
    if name in names:
        return name

    scores = [
        (difflib.SequenceMatcher(None, name, n).ratio(), n) for n in names
    ]
    score, best = max(scores, default=(0, None))

    return best if score >= 0.8 else None


def vote(readings):
    return (
        collections.Counter(readings).most_common(1)[0][0]
        if readings
        else None
    )


def build(events):
    """Turn one hand's events into hand dicts, one per seat rotation."""
    tables = [d for _, k, d in events if k == 'table' and len(d[1]) >= 2]
    states = [(t, d) for t, k, d in events if k == 'state']

    if not tables or not states:
        return []

    header, seats, _ = tables[0]
    names = [s[0] for s in seats]
    stacks = {s[0]: s[1] for s in seats}
    numbers = amounts(header)
    cards = {}

    for name in names:
        readings = [
            c
            for _, d in states
            for n, c, _ in d[0]
            if closest(n, names) == name and c and '??' not in c
        ]
        cards[name] = vote(readings)

    count = vote([len(c) for c in cards.values() if c])

    if count not in (2, 4) or len(numbers) < 2:
        return []

    limit = 'LIMIT' in header
    variant = {
        (False, 2): 'NT',
        (True, 2): 'FT',
        (False, 4): 'PO',
        (True, 4): 'FO/8',
    }[limit, count]

    if limit:
        small_bet, big_bet = numbers[:2]
        small_blind, big_blind = small_bet // 2, small_bet
        ante = 0
    else:
        small_blind, big_blind = numbers[:2]
        ante = numbers[2] if len(numbers) > 2 else 0

    # the actions and board cards in the order they appear
    sequence, last, board, pot, pots = [], {}, (), None, []
    boards = collections.defaultdict(list)
    done = {}  # the last action of each player on this street

    for time, (boxes, shown, shown_pot) in states:
        if shown_pot:
            pots.append(shown_pot)

        if len(shown) >= 3:
            boards[len(shown)].append(shown)

        if len(shown) > len(board) and len(shown) >= 3:
            sequence.append(('board', len(board), len(shown)))
            board = shown
            done = {}

        for name, _, text in boxes:
            name = closest(name, names)

            if name is None or text == last.get(name, ''):
                continue

            last[name] = text

            if not text or 'TO CALL' in text or '+' in text or 'WIN' in text:
                continue

            if 'FOLD' in text:
                item = ('f', name, None, None)
            elif 'CHECK' in text or 'CALL' in text:
                item = ('cc', name, None, None)
            elif any(word in text for word in RAISES):
                item = (
                    'cbr',
                    name,
                    amount(text),
                    (pot, shown_pot, 'ALL' in text),
                )
            else:
                continue

            key = (
                'FOLD'
                if 'FOLD' in text
                else 'CHECK'
                if 'CHECK' in text
                else 'CALL'
                if 'CALL' in text
                else 'ALL'
                if 'ALL' in text
                else item[2]
            )

            if done.get(name) == key:  # the same action, read again
                continue

            done[name] = key
            sequence.append(item)

        pot = shown_pot or pot

    final = ()

    for size in (5, 4, 3):
        if boards[size]:
            best = vote(boards[size])
            final = best if len(best) > len(final) else final

    hands = []
    n = len(names)
    marked = [
        i for i, s in enumerate(seats) if s[2] == ('BB' if n == 2 else 'SB')
    ]
    button = [i + 1 for i, s in enumerate(seats) if s[2] == 'D' and n > 2]
    first = (marked + button + [0])[0]
    order = [first, first + 1, first - 1] + list(range(n))
    seen = set()

    for start in order:
        start %= n

        if start in seen:
            continue

        seen.add(start)
        players = names[start:] + names[:start]
        blinds = [small_blind, big_blind] + [0] * (n - 2)
        antes = [0] * n

        if ante:
            antes[1] = ante

        left = {
            p: stacks[p] - a - b for p, a, b in zip(players, antes, blinds)
        }
        put = dict(zip(players, blinds))
        folded = set()
        actions = [
            f'd dh p{i + 1} {"".join(cards[p])}'
            for i, p in enumerate(players)
            if cards[p]
        ]

        aggressor = None

        for index, item in enumerate(sequence):
            if item[0] == 'board':
                _, old, new = item
                later = {i[1] for i in sequence[index:] if i[0] != 'board'}
                top = max(put.values())

                if aggressor in players:  # players seen later must have called
                    j = players.index(aggressor)

                    for name in players[j + 1:] + players[:j]:
                        if (
                            name in later
                            and name not in folded
                            and put[name] < top
                            and left[name]
                        ):
                            pay = min(top - put[name], left[name])
                            put[name] += pay
                            left[name] -= pay
                            actions.append(f'p{players.index(name) + 1} cc')

                aggressor = None
                for a, b in ((0, 3), (3, 4), (4, 5)):
                    if old <= a and new >= b and len(final) >= b:
                        actions.append('d db ' + ''.join(final[a:b]))
                put = dict.fromkeys(players, 0)
                continue

            kind, name, value, extra = item
            i = players.index(name) + 1

            if kind == 'f':
                folded.add(name)
                actions.append(f'p{i} f')
            elif kind == 'cc':
                pay = min(max(put.values()) - put[name], left[name])
                put[name] += pay
                left[name] -= pay
                actions.append(f'p{i} cc')
            else:
                before, after, all_in = extra
                total = put[name] + left[name]

                if value is None or all_in and value >= 0.9 * total:
                    value = total
                elif before and after and after > before:
                    exact = put[name] + after - before

                    if abs(exact - value) <= 0.03 * value:
                        value = exact

                if value >= 0.97 * total:
                    value = total

                left[name] -= value - put[name]
                put[name] = value
                aggressor = name
                actions.append(f'p{i} cbr {value}')

        if len(final) == 5 and not any(a.startswith('d db') for a in actions):
            actions += [
                'd db ' + ''.join(final[:3]),
                'd db ' + final[3],
                'd db ' + final[4],
            ]

        hand = {
            'time': states[0][0],
            'variant': variant,
            'players': players,
            'starting_stacks': [stacks[p] for p in players],
            'antes': antes,
            'actions': actions,
            'pot': max(pots) if pots else 0,
        }

        if limit:
            hand.update(
                blinds_or_straddles=blinds,
                small_bet=small_bet,
                big_bet=big_bet,
            )
        else:
            hand.update(blinds_or_straddles=blinds, min_bet=big_blind)

        hands.append(hand)

    return hands


def stitch(lines):
    out = []

    for events in split(lines):
        candidates = build(events)
        chosen = None

        for hand in candidates:
            trial = copy.deepcopy(hand)

            if H.check(trial) is not None:
                chosen = hand
                break

        if chosen is None and candidates:
            chosen = candidates[0]

        if chosen:
            out.append(chosen)

    return out


if __name__ == '__main__':
    hands = stitch(open(sys.argv[1]).read().splitlines())
    kept = 0

    for hand in hands:
        trial = copy.deepcopy(hand)

        ok = H.check(trial) is not None

        hand['error'] = None if ok else trial.get('error')
        kept += ok

    print(len(hands), 'hands,', kept, 'kept')

    if len(sys.argv) > 2:
        json.dump(hands, open(sys.argv[2], 'w'), indent=1)
