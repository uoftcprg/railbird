"""Six changes to the published manual reference, identified by video time."""

FIXES = {
    # the turn was checked through; the river was dealt but never shown
    '00-18-39': [
        (
            '"d db As", "p1 cc", "p2 cbr 300000", "p1 f"',
            '"d db As", "p1 cc", "p2 cc", "d db ??", '
            '"p1 cc", "p2 cbr 300000", "p1 f"',
        )
    ],
    # fifth street: Ashton bet 400,000 and Shakerchi called
    '00-32-02': [
        (
            '"d dh p4 6s", "p4 cc", "p2 cbr 400000", "p4 cc"',
            '"d dh p4 6s", "p4 cbr 400000", "p2 cc"',
        )
    ],
    # the hole cards were listed two seats off
    '00-41-13': [
        ('"d dh p1 8d7d5d4d"', '"d dh p1 @1"'),
        ('"d dh p2 Jc9s9d6s"', '"d dh p2 @2"'),
        ('"d dh p3 As8c7s5h"', '"d dh p3 @3"'),
        ('"d dh p4 KcTd7c5c"', '"d dh p4 @4"'),
        ('"d dh p5 AdTs3d2s"', '"d dh p5 @5"'),
        ('"p3 sm As8c7s5h"', '"p3 sm AdTs3d2s"'),
        ('@1', 'As8c7s5h'),
        ('@2', 'KcTd7c5c'),
        ('@3', 'AdTs3d2s'),
        ('@4', '8d7d5d4d'),
        ('@5', 'Jc9s9d6s'),
    ],
    # Tong held the nine of spades
    '01-37-39': [('AcTc9h2d', 'AcTc9s2d')],
    # Shakerchi held the four of hearts
    '03-42-38': [('KsJs5s4d', 'KsJs5s4h')],
    # The first player bet on the river.
    '03-44-38': [
        (
            '"d db 6h", "p1 cc", "p2 cbr 600000", '
            '"p1 cbr 1200000", "p2 cbr 1800000", "p1 cc"',
            '"d db 6h", "p1 cbr 600000", '
            '"p2 cbr 1200000", "p1 cbr 1800000", "p2 cc"',
        )
    ],
}


def corrected(file):
    text = file.read_text()
    name = file.stem
    for old, new in FIXES.get(name, []):
        for a, b in (
            (old, new),
            (old.replace('"', "'"), new.replace('"', "'")),
        ):
            if a in text:
                text = text.replace(a, b)
                break
        else:
            raise SystemExit(f'{name}: {old} not found')

    return text
