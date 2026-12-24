"""Turn the frame transcripts into hand histories with Claude and PokerKit.

Usage: python hands.py [--sum-awards] [--eight-seconds] data/reads/*

Writes data/hands/<video>.phhs (the valid hands), <video>.txt (the log of
graphics changes that Claude read) and <video>.json (everything Claude
returned, with PokerKit's verdict on each hand). Uses the Message Batches API;
re-run to resume. Once <video>.json exists, re-running only re-checks its
hands; delete it to ask Claude again.
"""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from itertools import groupby
from pathlib import Path
from time import sleep
import json
import re
import warnings

from pokerkit import Automation, ChipsPushing, HandHistory

from batch import batches

warnings.filterwarnings('error', module='pokerkit')  # e.g. a card dealt twice

MODEL = 'claude-opus-5-5'
INTERVAL = 2  # seconds between frames
CHUNK_SIZE = 600  # log lines per request
AUTOMATIONS = (  # PokerKit also plays out the showdowns
    *HandHistory.__dataclass_fields__['automations'].default,
    Automation.HOLE_CARDS_SHOWING_OR_MUCKING,
)
FIELDS = (
    'variant', 'antes', 'blinds_or_straddles', 'bring_in', 'small_bet',
    'big_bet', 'min_bet', 'starting_stacks', 'actions', 'players',
    'starting_board_count',
)
VARIANTS = (
    'NT', 'FT', 'PO', 'FO/8', 'F7S', 'F7S/8', 'FR', 'N2L1D', 'F2L3D', 'FB',
    'PO/8', 'P5O/8', 'NTBP', 'POBP', 'POBP/8', 'P5OBP/8',
)
INTEGERS = {'type': 'array', 'items': {'type': 'integer'}}
STRINGS = {'type': 'array', 'items': {'type': 'string'}}
HAND = {  # the JSON schema of a hand
    'type': 'object',
    'properties': {
        'time': {'type': 'string'},
        'variant': {'type': 'string', 'enum': VARIANTS},
        'players': STRINGS,
        'starting_stacks': INTEGERS,
        'antes': INTEGERS,
        'blinds_or_straddles': INTEGERS,
        'min_bet': {'type': 'integer'},
        'bring_in': {'type': 'integer'},
        'small_bet': {'type': 'integer'},
        'big_bet': {'type': 'integer'},
        'starting_board_count': {'type': 'integer'},
        'actions': STRINGS,
        'pot': {'type': 'integer'},
    },
    'required': [
        'time', 'variant', 'players', 'starting_stacks', 'antes', 'actions',
        'pot',
    ],
    'additionalProperties': False,
}
SCHEMA = {
    'type': 'object',
    'properties': {'hands': {'type': 'array', 'items': HAND}},
    'required': ['hands'],
    'additionalProperties': False,
}
PROMPT = '''\
Below is a log of the on-screen graphics of a poker TV broadcast ({video}). \
Convert every hand shown into a hand history in the Poker Hand History (PHH) \
format.

The log has a line whenever the graphics change (it was sampled every 2 \
seconds):
[h:mm:ss] TABLE: HEADER: blinds/antes ; the players at the table in seat \
order as NAME STACK, with D/SB/BB markers || other text (event or game name)
[h:mm:ss] the boxes of the players in the hand, as NAME | CARDS | ACTION | \
STACK, separated by ";" || BOARD: ... ; POT: ...
[h:mm:ss] - (no graphics)
It was transcribed by an imperfect model: expect occasional misread cards, \
digits or names and some junk; trust the readings that are consistent across \
lines (a card can't appear twice in a hand). The broadcast is edited, so \
hands may be shown only in part. "X TO CALL" is a prompt, not an action. A \
player box disappearing usually means that the player folded.

Reply with the hands, in order. Skip hands where too little is shown to \
reconstruct the betting, and hands of any game not listed below; never pass \
one off as a listed game. Each hand has these keys:
"time": "h:mm:ss" when the hand first appears
"variant": "NT" no-limit hold'em, "FT" limit hold'em, "PO" pot-limit Omaha, \
"FO/8" limit Omaha hi-lo, "F7S" seven card stud, "F7S/8" seven card stud \
hi-lo, "FR" razz, "N2L1D" no-limit 2-7 single draw, "F2L3D" limit 2-7 triple \
draw, "FB" badugi, "PO/8" pot-limit Omaha hi-lo, "P5O/8" Big O (pot-limit \
Omaha hi-lo with five hole cards), "NTBP", "POBP", "POBP/8", "P5OBP/8" bomb \
pots of "NT", "PO", "PO/8", "P5O/8"
"players": the names of all players dealt in, from the seat after the button \
(the small blind) clockwise to the button (heads-up: the big blind, then the \
button); in stud, in seat order
"starting_stacks": their stacks before the hand (before antes and blinds), \
from the TABLE line shown before the hand's action
"antes": per player, e.g. [0, 1000000, 0, ...] for a big blind ante
"blinds_or_straddles": per player, e.g. [500000, 1000000, 0, ...] (omit in \
stud and bomb pots); heads-up, write the blinds and antes as if the small \
blind were p1, e.g. [500000, 1000000] and [0, 1000000] (PokerKit's \
convention)
"min_bet": the big blind (no-limit and pot-limit games only)
"starting_board_count": 2 for a double-board hand (omit otherwise)
"small_bet", "big_bet": the limits (limit games only)
"bring_in": the bring-in (stud games only)
"actions": PHH actions, naming players p1, p2, ... in the order above:
  "d dh p3 AdQh" deals known hole cards (omit unknown hands); stud: third \
street down, down, up cards, then e.g. "d dh p3 7c" on later streets (stud \
boxes usually show the up cards in the top row and the down cards in the \
bottom row); draw games: also the new cards, after all the discards
  "d db Ts4d3s" deals the flop, "d db 8h" the turn, "d db Qc" the river; \
with two boards, each street is dealt to both in turn, in the order their \
cards appear: "d db <first board>", then "d db <second board>"
  "p3 cbr 2700000" bets or raises to this total for the street (all-in: the \
player's whole stack for the street)
  "p3 cc" checks or calls, "p3 f" folds, "p3 pb" posts the bring-in, "p3 sd \
7h2c" discards these cards (the ones that leave the box; "p3 sd" stands pat)
  Unseen folds and checks, and the showdown, are filled in automatically, so \
you may leave out players who are never shown.
"pot": the largest pot amount shown during the hand, as an integer
In a bomb pot, every player puts the bomb in as an ante (e.g. [100000, \
100000, ...] if the pot before the flop is 100,000 per player), there are no \
blinds, and nobody bets before the flop (write no pre-flop actions).

'''


def words(text):
    return sorted(re.findall(r'\w+', text))


def entries(text):  # also drop notes like "(none)" and empty trailing fields
    text = text.translate(str.maketrans('♠♥♦♣', 'shdc'))
    text = re.sub(r'10([shdc])', r'T\1', text)
    text = re.sub(r' *\([^)]*\)', '', text)
    text = re.sub(r'\| *[\d.]+% *(?=\||$)', '|', text, flags=re.M)  # odds

    return [line.strip(' |') for line in text.splitlines() if line.strip(' |')]


def log(reads, *, eight_seconds=False):  # one line per change of the graphics
    rows = []
    table = ''

    for path in sorted(reads.glob('*.jsonl')):
        for row in map(json.loads, path.read_text().splitlines()):
            # Subsample before removing glitches or unchanged readings.
            if eight_seconds and (row['frame'] - 1) % 4:
                continue

            players = [e for e in entries(row.get('players', '')) if '|' in e]
            corner = entries(row.get('corner', ''))
            board_and_pot = [e for e in corner if e[:3] in {'BOA', 'POT'}]
            other = ' '.join(e[6:] for e in corner if e[:5] == 'OTHER')
            state = ' ; '.join(players) + ' || ' + ' ; '.join(board_and_pot)

            if 'table' in row:  # keep "HEADER: ..." and "NAME STACK" lines
                table = ' ; '.join(
                    e for e in entries(row['table'])
                    if e[:7] == 'HEADER:'
                    or re.search(r'\d', e) and len(e.split()) < 6
                )

            if not players and not board_and_pot:
                state = '-'

            rows.append([row['frame'], table, state, other])

    for i in range(1, len(rows) - 1):  # remove one-frame glitches
        for j in (1, 2):
            if rows[i - 1][j] == rows[i + 1][j] != rows[i][j]:
                rows[i][j] = rows[i - 1][j]

    lines = []
    last_table = last_state = None

    for frame, table, state, other in rows:
        seconds = INTERVAL * (frame - 1)
        time = f'[{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}]'

        if words(table) and words(table) != words(last_table or ''):
            lines.append(f'{time} TABLE: {table} || {other[:60]}')
            last_table = table

        if state != last_state:
            lines.append(f'{time} {state}')
            last_state = state

    return lines


def chunks(lines):  # split where the graphics vanish and a new table appears
    start = 0

    while start < len(lines):
        end = start + CHUNK_SIZE

        while end < len(lines) and not (
                lines[end - 1].endswith(' -') and 'TABLE:' in lines[end]
        ):
            end += 1

        yield lines[start:end]

        start = end


def request(video, i, lines):
    return {
        'custom_id': str(i),
        'params': {
            'model': MODEL,
            'max_tokens': 64000,
            'output_config': {
                'effort': 'medium',
                'format': {'type': 'json_schema', 'schema': SCHEMA},
            },
            'messages': [
                {
                    'role': 'user',
                    'content': PROMPT.format(video=video) + '\n'.join(lines),
                },
            ],
        },
    }


def clean(action):  # 'd db Td Jh9s' -> 'd db TdJh9s', 'p1 pb 5' -> 'p1 pb'
    action = re.sub(r'^(p\d+ pb) .*', r'\1', action)
    match = re.match(r'(d d[bh] (?:p\d+ )?|p\d+ sd )(.*)', action)

    return match[1] + match[2].replace(' ', '') if match else action


def dealing(action):
    return action.startswith('d dh')


def drawing(action):
    return dealing(action) or ' sd' in action


def check(hand, *, sum_awards=False):
    """Return a PokerKit-validated hand history, or None on rejection."""
    fields = {key: hand[key] for key in FIELDS if key in hand}

    try:
        blinds = fields.get('blinds_or_straddles', [])

        if len(blinds) == 2 and blinds[0] > blinds[1]:  # see the prompt
            fields['blinds_or_straddles'] = blinds[::-1]
            fields['antes'] = fields['antes'][::-1]

        fields['actions'] = [
            clean(action) for action in fields['actions']
            if ' sm' not in action  # PokerKit plays out the showdown
        ]
        fields['actions'] = [  # draws: all the discards, then the new cards
            action
            for draws, actions in groupby(fields['actions'], drawing)
            for action in (sorted(actions, key=dealing) if draws else actions)
        ]
        history = HandHistory(
            ante_trimming_status=False,
            automations=AUTOMATIONS,
            **fields,
        )
        pot = 0

        for state, _ in history.state_actions:
            pot = max(pot, state.total_pot_amount)

        while state.status and state.can_fold():  # the last folds aren't shown
            state.fold()

        # Match the frozen dataset by default. For the separate evaluation
        # we also counted awards paid in multiple pushes, e.g. in hi-lo.
        awards = [
            sum(op.amounts) for op in state.operations
            if isinstance(op, ChipsPushing)
        ]
        if awards:
            pot = max(pot, sum(awards) if sum_awards else max(awards))

        if abs(pot - hand['pot']) > 0.02 * pot:
            raise ValueError(f'the pot is {pot}, but {hand["pot"]} is shown')
        elif state.status:
            raise ValueError('the hand is unfinished')
    except Exception as error:
        hand['error'] = repr(error)

        return None

    hand['error'] = None
    history.actions = HandHistory.from_game_state(
        history.create_game(),
        state,
    ).actions
    history.finishing_stacks = list(state.stacks)
    history.user_defined_fields['_time'] = hand['time']

    return history


def run(reads, *, sum_awards=False, eight_seconds=False):
    """Submit or collect one video's batch. Return True when done."""
    directory = 'hands-8s' if eight_seconds else 'hands'
    output = Path('data') / directory / f'{reads.name}.phhs'
    batch = output.with_suffix('.batch')
    hands = []

    if list(reads.glob('*.batch')):
        print(reads, 'is still being read')

        return True
    elif output.with_suffix('.json').exists():  # just re-check the hands
        hands = json.loads(output.with_suffix('.json').read_text())
    elif not batch.exists():
        lines = log(reads, eight_seconds=eight_seconds)
        requests = [
            request(reads.name, i, chunk)
            for i, chunk in enumerate(chunks(lines))
        ]

        output.parent.mkdir(exist_ok=True)
        output.with_suffix('.txt').write_text('\n'.join(lines))
        batch.write_text(batches().create(requests=requests).id)

        return False
    elif batches().retrieve(
            batch.read_text(),
    ).processing_status != 'ended':
        return False
    else:
        results = batches().results(batch.read_text())

        for result in sorted(results, key=lambda r: int(r.custom_id)):
            if result.result.type == 'succeeded':
                message = result.result.message
                text = message.content[-1].text

                print(reads.name, message.stop_reason, message.usage)
                hands.extend(json.loads(text)['hands'])

        batch.unlink()

    histories = [
        h for hand in hands if (h := check(hand, sum_awards=sum_awards))
    ]

    for i, history in enumerate(histories):
        history.event = reads.name
        history.hand = i + 1
        history.city = 'Las Vegas'
        history.region = 'Nevada'
        history.country = 'United States of America'
        history.year = int(reads.name.split()[1])

    output.write_text(HandHistory.dumps_all(histories))
    output.with_suffix('.json').write_text(json.dumps(hands, indent=1))
    print(output, len(histories), 'of', len(hands), 'hands are valid')

    return True


def try_run(reads, **options):
    try:
        return run(reads, **options)
    except Exception as error:  # e.g. a batch that can't be created yet
        print(reads, repr(error))

        return False


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        '--sum-awards', action='store_true',
        help='sum individual awards for the held-out broadcast',
    )
    parser.add_argument(
        '--eight-seconds', action='store_true',
        help='use every fourth frame and write to data/hands-8s',
    )
    parser.add_argument('reads', type=Path, nargs='+')
    args = parser.parse_args()
    tasks = args.reads
    submit = partial(
        try_run, sum_awards=args.sum_awards, eight_seconds=args.eight_seconds,
    )

    while tasks:
        with ThreadPoolExecutor(8) as executor:
            done = list(executor.map(submit, tasks))

        tasks = [task for task, done in zip(tasks, done) if not done]

        if tasks:
            sleep(60)


if __name__ == '__main__':
    main()
