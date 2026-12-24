# Railbird

We reconstructed 5,726 hands from 183 World Series of Poker broadcasts.
The hand histories follow the [Poker Hand History (PHH) standard](https://github.com/uoftcprg/phh-std).

## Checking the released hands

From the repository root, run the following with Python 3.11 or newer.
The first two commands use only the standard library and the files in this repository.

```sh
python3 verify.py
python3 verify.py --output /path/to/derived
```

For each broadcast, `data/hands/` contains the log of changes in the graphics (`.txt`), all of Claude Opus's proposals (`.json`), and the hands retained after replay (`.phhs`).
Read the last file as TOML.
Each numbered table describes one hand.
The field `_time` gives its starting time in the broadcast, and both sets of stacks follow the order in `players`.
A card written as `??` is unknown.

The second command also rebuilds two tables from the paper's supplement.

* `proposals.csv` lists all 6,057 proposals in order.
  A blank hand number marks a rejection.
  For a kept hand, `pot` is the amount Opus reported and `pot_in_log` is the largest amount read directly from the log.
  The two agree in 5,615 hands.
* `fold_sources.csv` identifies each fold by broadcast, hand, and action number, starting at 1.
  We know the player's starting cards for 13,118 of 14,701 folds.
  PokerKit supplied 77 folds during replay.
  Independently, `transcript_marker` records whether the log showed FOLD beside the player's unambiguous surname.
  A zero alone cannot tell us what the broadcast showed.

For the stack comparison, we use consecutive proposals on the same 2024 live stream.
Both must have been kept, have the same players, and be free of broadcast replays listed in `data/duplicates.csv`.
In particular, we never skip over a rejected proposal.
Matching players by name, every finishing stack agrees with the next starting stack in 3,482 of 3,605 pairs.
When the first hand is no-limit hold'em and ends before the flop, the count is 1,371 of 1,408.

The 332 records in `data/repaired-hands/` are separate.
They include 290 repairs of rejected proposals, 41 corrections to kept hands and one missed hand.
Appending all 332 would double-count some hands.

## Replaying hands and checking big blind decisions

We used PokerKit 0.7.9.dev1.
With PokerKit installed, both commands run locally without an API key.

```sh
python3 verify.py --replay
python3 big_blind.py
```

The first command checks every acceptance, rejection, action and finishing stack against the saved results.
We froze the collection before refining the check for split pots.
For the collection, we used the larger of the peak pot during replay and the largest single push of chips.
For the separate 83-hand comparison, we summed the awards across pushes before comparing with the peak pot.
Rechecking the collection this way retains all 5,726 hands and admits 11 additional Omaha hi-lo hands.
These 11 are excluded from the reported analyses.

The second command checks the 484 big blind decisions.
We pair each suited hand with every offsuit hand of the same ranks.
Of the 236 pairs with just one fold, it was the offsuit hand that was folded 217 times.

## Comparisons requiring other inputs

Set `SUPPLEMENT` to the extracted `railbird/` directory from the paper's supplementary archive.
The files used below are final predictions and payouts, so there is no need to run the models again.

```sh
SUPPLEMENT=/path/to/railbird
python3 prize/compare.py "$SUPPLEMENT/prize/prizes.csv"
python3 prize/compare.py "$SUPPLEMENT/prize/prizes.csv" --trajectory > trajectory.csv
python3 evaluation/compare.py /path/to/phh-dataset/data/wsop/2023/43/5 "$SUPPLEMENT/evaluation"
```

* The top payouts in `prize/prizes.csv` come from official WSOP results.
  The comparison covers 5,485 hands in 117 tournaments.
  The trajectory file gives each player's equity over the 230 hands at the 2024 Main Event final table.
* `evaluation/2s.phhs`, `8s.phhs` and `rules.phhs` are the saved predictions for the 2023 Poker Players Championship.
  The 83 manual annotations come from the [PHH dataset at the revision used in the paper](https://github.com/uoftcprg/phh-dataset/tree/e01f44652afcbb6052a0af19beb1ed3eda80fea4/data/wsop/2023/43/5).
  The two-second run matches 66 hands before the six corrections in `evaluation/corrections.py` and 72 afterwards.
  Corrections are applied in memory.

The PokerNews comparison uses an independent collection of final-day reports.
From the directory containing that collection, run the following.

```sh
python3 /path/to/railbird/news/checked.py
python3 /path/to/railbird/news/bets.py
python3 /path/to/railbird/news/flops.py
```

The scripts expect `data/final-days.txt` to list chronological JSON Lines files under `data/posts/` with the year and event in the path and fields `id`, `time` and `text` in each post.
Together, the first two scripts compare bets or cards in 668 hands from 82 tournaments.
The last script checks flop coverage on live streams.

## Extracting new hands

Only use material you have permission to process and send to the model provider.
The read and stitch steps submit paid batches to Anthropic.
You need the models specified in `read.py` and `hands.py`, an `ANTHROPIC_API_KEY` environment variable or entry in a local `.env` file, and FFmpeg with CUDA support.

Use a fresh working directory to keep new results separate from the released collection.
Place videos named like `WSOP 2024 Event #1.mp4` under `data/videos/` in that directory.

```sh
REPO=/path/to/railbird
python3 -m pip install -r "$REPO/requirements.txt"
python3 "$REPO/frames.py" data/videos/*.mp4
python3 "$REPO/read.py" data/frames/*
python3 "$REPO/hands.py" data/reads/*
```

Each frame is sampled two seconds after the preceding one.
For the separate evaluation, add `--sum-awards` to the last command.
To repeat that comparison at eight seconds, also add `--eight-seconds`.
This uses the readings from every fourth frame, beginning with the first, and writes to `data/hands-8s/`.
The rule-based baseline takes a two-second log as input, e.g., `python3 "$REPO/rules.py" "data/hands/WSOP 2024 Event #1.txt" baseline.json`.

New model calls can yield different proposals.
As described in the paper, we also resubmitted two portions of the log in which Opus had missed hands.
