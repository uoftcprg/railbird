"""Compare reported bets with the first aggressor on the same street."""

import re

import checked as p

bet = re.compile(
    r"(?<![\w'’.-])([^\W\d_][\w.’'-]*) bet "
    r"(\d{1,3}(?:,\d{3})+)(?=[,.;](?:\s|$)| and |$)",
    re.I,
)


def check(pairs):
    for key, (h, pid, text, i) in pairs.items():
        names = list(map(p.name, h['players']))
        for m in bet.finditer(text, i):
            actor = m[1]
            if not actor[0].isupper() or names.count(p.name(actor)) != 1:
                continue
            # Count cards starting at the news story's flop. Require an
            # explicit turn/river mention for later streets. An amount must be
            # followed by punctuation, ' and ', or the end of the item to
            # avoid mis-scoring 'A bet 10,000 on the [Td] turn' as a flop bet.
            cards = [x[1:-1] for x in p.cards.findall(text[i:m.start()])]
            street = len(cards) - 2
            if not 1 <= street <= 3:
                continue
            if street == 1 and re.search(
                r'\b(turn|river)\b', text[i:m.start()], re.I
            ):
                continue
            if street == 2 and not re.search(
                r'\bturn\b', text[i:m.start()], re.I
            ):
                continue
            if street == 3 and not re.search(
                r'\briver\b', text[i:m.start()], re.I
            ):
                continue
            amount = int(m[2].replace(',', ''))
            num = names.index(p.name(actor)) + 1
            stage = 0
            first = ''
            for a in h['actions']:
                if a.startswith('d db '):
                    stage += 1
                if stage == street and ' cbr ' in a:
                    first = a
                    break
            action = f'p{num} cbr {amount}'
            yield dict(
                key=key,
                source=h['category'],
                pid=pid,
                street=street,
                actor=actor,
                expected=action,
                actual=first,
                exact=first == action,
                board_matches=h['board'][1:street] == cards[3:],
                actor_matches=first.split()[:1] == action.split()[:1],
                event=h['event'],
                time=h['_time'],
            )


if __name__ == '__main__':
    ev, v = p.railbird()
    pairs = p.match(v, p.reports(ev))
    rows = list(check(pairs))

    assert len({(r['key'], r['street']) for r in rows}) == len(rows)
    for label, select in [
        ('all', lambda r: True),
        ('edited', lambda r: r['source'] == 'edited'),
        ('live', lambda r: r['source'] == 'live'),
        ('flop', lambda r: r['street'] == 1),
        ('turn', lambda r: r['street'] == 2),
        ('river', lambda r: r['street'] == 3),
    ]:
        group = [r for r in rows if select(r)]
        print(
            label,
            dict(
                bets=len(group),
                hands=len({r['key'] for r in group}),
                events=len({r['key'][0] for r in group}),
                bettor=sum(r['actor_matches'] for r in group),
                bettor_amount=sum(r['exact'] for r in group),
                bettor_amount_board=sum(
                    r['exact'] and r['board_matches'] for r in group
                ),
            ),
        )
    raises, holes = p.score(pairs)
    previous = {(o['day'], tuple(o['flop'])) for o in raises + holes}
    new = {o['key'] for o in rows}
    print(
        'previous hands',
        len(previous),
        'new overlap',
        len(previous & new),
        'total hands',
        len(previous | new),
        'total events',
        len({k[0] for k in previous | new}),
    )
