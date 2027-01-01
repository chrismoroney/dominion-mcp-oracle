# Dominion Analytics & MCP Oracle

A real-time, voice-driven state-tracking system and conversational AI for the tabletop game Dominion. This project replaces manual scorekeeping by using an agentic audio pipeline to capture gameplay data, which powers a retrieval-augmented conversational agent (MCP server + Chatbot) to analyze play styles, win rates, and deck-building strategies.

## Important Links
* **Jira Board:** [[Link](https://moroney-dominion.atlassian.net/jira/software/projects/DOM/boards/1?sprintStarted=true)]
* **Database Dashboard (Neon):** 

## Prerequisites
To run this project locally, you will need:
* Node.js (v20+)
* The Gemini CLI
* Python (v3.10+) 

## Environment Variables
This project requires specific keys to connect to the database and LLM. Create a `.env` file in the root directory and add the following (do not commit this file to version control):

DATABASE_URL="postgresql://[user]:[password]@[endpoint].aws.neon.tech/neondb"
GEMINI_API_KEY="your_google_ai_studio_api_key_here"

## Getting Started
1. Clone the repository.
2. Ensure your `.env` file is populated with the correct keys.
3. Run `npm install` to install dependencies.
4. Run `npm run dev` to start the local development server.

## Recording corrections and final results

The server is a record tracker, not a Dominion rules checker. New tools use the
existing database columns; no schema migration is required. Restart Claude Desktop
after changing `mcp/mcp_oracle.py` so it reloads the tool definitions.

- `remove_game_event(game_id, player_identifier, turn_number, action_type,
  card_identifier, quantity)` removes exactly one matching event. Inspect the turn
  first. Zero or multiple matches leave the database unchanged. To remove one of several
  identical events, pass the `event_id` shown in brackets by `get_turn_log`. Removal is permanent;
  this does not provide an audit trail or update the starting-hand snapshot.
- `finish_game(game_id, winner_identifier, final_scores, placements, turns_taken,
  final_decks)` records the reported outcome. Scores and placements must cover every
  participant, keyed by name, alias or ID. Repeating the same call updates existing
  records rather than creating duplicates. See "Turns, ties and final decks".
- `add_game_note(game_id, note)` appends context without replacing previous notes.
- `get_game_notes(game_id)` retrieves that context, and says if it is a test game. Notes can
  identify simulated turns, but do not affect statistics. To leave a game out, see "Test games".
- `log_complete_turn(..., auto_cleanup=False)` disables inferred cleanup for complex
  turns. Record actual cleanup, trash, gain, reveal and discard events separately
  with `log_game_event`. This option does not affect treasure plays or reconstruct
  interleaved action/draw order. Existing calls retain automatic cleanup by default.
- `log_complete_turn` records Treasures exactly as listed in `played_cards`. Use a zero
  (`{"Copper": 0}`) to report that none were played. If no Treasure is listed, it infers
  the fewest needed to pay for the buys and returns a warning, since that can undercount.
  Any Treasure with a fixed value can be guessed, including Platinum, but not variable ones like Bank.
  If Charlatan is in the recorded Kingdom, Curses count as Treasures worth 1.
- `get_player_stats` now counts only games with a recorded placement, and leaves out test
  games. Turn logs list events in recorded order.

### Example requests after restarting Claude

1. “Inspect G-520 Turn 3. Remove only Dad's incorrectly recorded CLEANUP of one
   Estate; keep the TRASH event. Show the turn log again.”
2. “Add a note to G-520: Turns 1–2 were reported gameplay; Turns 3–10 were simulated.”
3. “Record final results for G-520 using the scores and placements I provide.
   Ask me for any missing results; do not invent them.”
4. “Read G-520's notes before interpreting its history.”

These examples are instructions to run deliberately, not changes applied by the
code update. The server does not calculate final deck composition or scores.

### Offline tests

```bash
venv/bin/python -m unittest discover -s tests -v
```

These mock database connections and do not modify Neon. `tests/test_database.py` runs the
real SQL and is skipped unless `TEST_DATABASE_URL` points to a Postgres database on your own
machine. It refuses any other host, works in a temporary schema and never reads `DATABASE_URL`:

```bash
TEST_DATABASE_URL=postgresql://localhost/postgres venv/bin/python -m unittest discover -s tests
```

GitHub runs both on every pull request, using its own temporary Postgres.

### Creating a new database

Apply every file in `migrations/` in name order, starting with `000_baseline.sql`. This
creates empty tables; the card catalog has to be loaded separately. An existing database
only needs the migrations it does not have yet.

## Analytics tools

These only read the database. They use finished games (those with results from
`finish_game`), and leave out test games unless `include_test_games=True`.

- `get_favorite_cards(player_identifier, limit, include_unfinished)`: Kingdom cards ranked
  by how often the player buys them when available. Cards seen in few games rank lower.
- `get_card_win_rates(player_identifier, min_games)`: win rate when a Kingdom card was
  bought and when it was available but not bought, for one player or everyone.
- `get_head_to_head(player_a, player_b)`: for finished games both players were in, how often
  each finished ahead of the other, ties, average scores and average margin. Compares only
  these two placements in larger games. Averages use games where both scores were recorded.
- `get_player_strategy(player_identifier)`: labels each game by the share of Actions among
  the Actions and Treasures added: Big Money (up to 25%), Engine (60% or more) or Mixed.
  This is a rough estimate. The cutoffs are constants in `mcp/mcp_oracle.py`.

- `get_repeated_cards(player_identifier)`: how often each player doubled or tripled a card with
  Throne Room, King's Court, King's Cache, Tiara, Practice, Flagship or Daimyo (`REPEAT_CARDS`), and which
  cards. Includes unfinished games. Only counts plays recorded with their cause.

Favorites and win rates need the Kingdom to be recorded with `set_kingdom_cards`, and skip
players with no recorded buys in a game.

## Test games

These need `migrations/009_test_games.sql`, applied after 008 and before restarting Claude Desktop
with the updated server (the previous server also works with it applied):

```bash
DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/009_test_games.sql
```

`games.is_test` says whether a game is a test. It is false for every existing game: nothing is
guessed from the notes, so mark the old test games yourself.

- `start_smart_game` accepts an optional `test_game=True`.
- `set_test_game(game_ids, is_test)` marks several existing games, or unmarks them with false. If any
  ID is wrong, nothing is changed.
- `get_player_stats`, `get_favorite_cards`, `get_card_win_rates`, `get_head_to_head`,
  `get_player_strategy`, `get_card_effects` and `get_repeated_cards` leave test games out. The last line
  of each report says how many, counting only those it would otherwise have used. Pass
  `include_test_games=True` to count them.
- Tools about one game, such as `get_turn_log`, work the same for test games. `get_game_notes` shows
  that it is one.

A game is counted or left out as a whole. Simulated turns in a game that is not marked still count.

## Ordered event recording

Events are ordered by `gameevents.event_id`, which the database assigns as each row
is inserted. No migration is needed. SQL queries must use `ORDER BY event_id`;
physical table display order is never guaranteed.

Use `log_ordered_events` with a list of `{action_type, card_identifier, quantity}`
objects in the exact reported sequence. For example: PLAY Smithy, DRAW Copper x3,
PLAY Copper x3, BUY Silver, CLEANUP Estate. Multiple draw events can describe the
individual cards drawn. This tool does not infer treasures or cleanup or enforce
Dominion rules. Log the starting hand separately. Do not send the same events via
both this tool and `log_complete_turn`. Calls append; they do not backdate corrections into a sequence.

`log_complete_turn` groups Action plays before draws. Use the ordered tool
when those actions interleave. Concurrent writes from other tools can interleave
with batches; use one recording session/tool stream for a game's announcements.

### Where cards came from and what caused it

These need `migrations/003_card_origins.sql`. Apply it before restarting Claude Desktop with
the updated server (the previous server also works with it applied). Run this from the
project root:

```bash
DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/003_card_origins.sql
```

`log_game_event` and each event in `log_ordered_events` accept two optional details:

- `from_zone`: `HAND`, `DECK`, `DISCARD`, `IN_PLAY`, `SUPPLY`, `NON_SUPPLY` (piles outside
  the Supply, such as Loot), `TRASH` or `SET_ASIDE` (includes mats).
- `cause`: the card, Event, Trait or Prophecy that made it happen, stored as `cause_card_id`.

Blank means not recorded, and nothing is guessed. `log_complete_turn` leaves both blank. For
Throne Room on Smithy, record the first play from `HAND` and the second from `IN_PLAY`, both
caused by Throne Room. A card trashed from `SUPPLY` (Lurker) does not count against the
player's deck. If a card was gained and then trashed (Watchtower), record a `GAIN`, then a
`TRASH` from `DISCARD`. `get_card_effects(player_identifier, cause)` counts what a player's cards caused
on their own turns. Victory tokens count for the card that gave them, which is the card of the
`VP_TOKEN` event, so they need no cause.

### Where cards ended up

These need `migrations/004_card_destination.sql`, applied after 003 and before restarting
Claude Desktop with the updated server (the previous server also works with it applied):

```bash
DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/004_card_destination.sql
```

The same tools accept an optional `to_zone`: `HAND`, `DECK_TOP`, `DECK_BOTTOM`, `DISCARD`,
`IN_PLAY` or `SET_ASIDE`. Use it when a card ends up somewhere unusual, such as gained to
hand. Blank means not recorded. For a card put on the bottom of the deck, record `TOPDECK`
to `DECK_BOTTOM`.

## Masquerade

`log_masquerade(game_id, active_player, turn_number, passes)` records the passing step, e.g.
`{"Chris": "Estate", "Mom": "Curse", "Dad": null}`. List every player, with null for an empty
hand. Each card goes to the next player in `seat_order` who has cards in hand, and is stored as
a PASS for the player who gave it and a RECEIVE for the player who got it. Both count in
calculated decks. Passed cards are not gained, so they are not in buy or strategy reports.
Record the PLAY and DRAW before this call and any TRASH after it, with `log_ordered_events`.
`log_game_event` and `log_ordered_events` refuse PASS and RECEIVE, which would record only one
side, unless `correction=True`. No migration is required.

## Durations and mats

Record `STAY_IN_PLAY` at the end of a turn for each card that is not discarded in Clean-up
(Durations, and a Throne Room that played one), and again each turn it stays. `get_turn_log`
then shows what was still in play when each turn began. It looks back one turn at most, so a
gap in the log can hide a card but never shows a stale one. Search, Cage, Cutthroat and Secluded
Shrine are left out once events show that they left play on another player's turn; for Secluded
Shrine, that is its owner gaining a Treasure. A Throne Room or similar card goes with the card it
played, if that play was recorded with its cause. Effects on a later turn are normal events on that
turn, with the Duration as the cause.

Cards on a mat or set aside are recorded as `SET_ASIDE`, with the cause (Island, Native
Village, Haven). They still belong to the player, so calculated decks keep them. Blockade gains its
card, so that is one `GAIN` with `to_zone` `SET_ASIDE`; a `SET_ASIDE` because of Blockade is refused.
When they return to the hand, record `DRAW` from `SET_ASIDE`.

`get_card_effects` credits cards that only affect their owner (Moat, Monkey, Pirate and the
others in `OWN_EFFECT_CARDS`) to that player on any turn.
No migration is required.

### Whose Corsair, Blockade, Frigate, Haunted Woods or Swamp Hag it was

These need `migrations/006_attack_owner.sql`, applied after 005 and before restarting Claude
Desktop with the updated server (the previous server also works with it applied):

```bash
DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/006_attack_owner.sql
```

These cards hurt opponents on the opponents' own turns, so `active_player_id` does not say whose
card it was. `log_game_event` and `log_ordered_events` accept an optional `cause_player`, stored as
`cause_player_id`. If it is left out and exactly one opponent has the card recorded as
`STAY_IN_PLAY` on their latest turn, that opponent is saved and the result says so. Opponents whose
attack was blocked by a recorded Moat reveal or a Lighthouse in play are left out. With several
Blockades, the owner is worked out from the card each one set aside and the cards the player gained.

Two Corsairs or Frigates hit at the same time but cost only one card or one discard, so there is no
single owner. It then stays blank, `get_turn_log` shows "Alice's or Bob's Corsair", and
`get_card_effects` lists it for both as "from this or another player's copy". This is worked out
when reading, so nothing extra is stored. With no possible owner recorded, it stays blank and the
result says so. `set_attack_owner(game_id, event_id, owner)` adds or corrects an owner later.
`get_card_effects` also shows the event for the player who was hurt.

## Plunder

These need `migrations/008_trait_piles.sql`, applied after 007 and before restarting Claude Desktop
with the updated server (the previous server also works with it applied):

```bash
DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/008_trait_piles.sql
```

- **Loot:** GAIN from `NON_SUPPLY`, with the card that gave it as the cause.
- **Traits:** list them in `set_kingdom_cards`. What a Trait does is recorded with the Trait as the
  cause, and counts for the player it happened to. Which pile it is on
  is given as `trait_piles` (`{"Cheap": "Smithy"}`) and stored in `trait_pile_card_id` on the
  Trait's row of `gamekingdomcards`. It can be added or corrected later; `get_game_notes` shows it.
- **Set aside** by Hasty, Patient, Prepare or Deliver: `SET_ASIDE`, then PLAY, DISCARD or DRAW from
  `SET_ASIDE` with it as the cause.
- **Reckless:** following the card twice is one PLAY. When it is discarded from play, record RETURN
  from `IN_PLAY` with cause Reckless, so calculated decks are right.
- **Inherited:** on turn 1, record for each player a GAIN of the card and a RETURN of the Copper or
  Estate it replaced, with cause Inherited. Calculated decks start from 7 Copper and 3 Estate.
- **Not recorded:** cards left out of a shuffle by Avoid, and Fated cards put on top or bottom.

`migrations/007_plunder_event_costs.sql` corrects the stored cost of Journey and Maelstrom from 3
to 4. No tool uses these costs, so it can be applied at any time.

## Rising Sun

These need `migrations/005_kingdom_roles.sql`, applied after 004 and before restarting Claude
Desktop with the updated server (the previous server also works with it applied):

```bash
DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/005_kingdom_roles.sql
```

- **Omens and Prophecies:** list the Prophecy in `set_kingdom_cards`. Sun tokens are not stored:
  every recorded PLAY of a card in `OMENS` removes one, from a start of 5, 8, 10, 12 or 13 for
  2 to 6 players. An Omen whose pile has the Trait Reckless removes two (`SUN_REMOVED_SQL`), so that
  pile must be recorded. The recording tools say how many are left, and when the last one goes they say
  how to record that Prophecy (`PROPHECY_RECORDING`). `get_prophecy_status(game_id)` shows the
  same at any time, with who removed the tokens.
- **Shadow cards** played from the deck: PLAY from `DECK`, with no DRAW, using
  `log_ordered_events`. Where they are in the deck is not tracked.
- **Riverboat:** pass its set-aside card as `riverboat_card`. It is stored with the role
  `RIVERBOAT` and left out of favorites and win rates. Each later turn, record PLAY of that card
  from `SET_ASIDE` with cause Riverboat.
- **Divine Wind:** when it becomes active, record the ten new piles with `divine_wind=True`. They
  get the role `DIVINE_WIND`, and the original piles stay recorded.
  Favorites and win rates count such a game for a card only if its pile was out for at least 5 of
  that player's turns (`MIN_TURNS_AVAILABLE`), bought or not.
- **Events:** BUY the Event, then record its effects with the Event as the cause. They appear in
  favorites and win rates marked "(Event)".
- **Debt** is not recorded, like coins.

## Adventures

These need `migrations/010_adventures.sql`, which also adds the 58 cards to the catalog. Apply it after 009 and before
restarting Claude Desktop with the updated server (the previous server also works with it applied):

```bash
DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/010_adventures.sql
```

- **Reserve cards** (`RESERVE_CARDS`): PLAY, then `SET_ASIDE` from `IN_PLAY` with the card itself as the cause, which puts it
  on the Tavern mat. `CALL` takes it off. Coppers from Miser are `SET_ASIDE` because of Miser. The mat is worked out from
  these events (`count_tavern_mats`). Calling more than were put there gives a note, but is saved.
- **Distant Lands** is worth 4 only on the Tavern mat, so `finish_game` counts the ones recorded there.
- **Page and Peasant:** an exchange is RETURN of the old card and `EXCHANGE` of the new one in the same call. It changes
  decks but is not a gain, so it is not in buy or strategy reports. An `EXCHANGE` without its RETURN is refused. The upgrades have
  `rules_text` "Traveller" and are refused as Kingdom cards.
- **Tokens:** a `TOKEN` event names the pile, with Teacher or the Event as the cause. Which token it was is stored in
  `gameevents.token` and follows from the cause (`TOKEN_GIVERS`), except for Teacher. For the -1 Card and -$1 tokens the card
  is what gave it, such as Relic. Using those up is not recorded.
- **Inheritance:** PLAY Estate, then PLAY of the chosen card from `SET_ASIDE` because of Inheritance.
- **Swamp Hag and Haunted Woods** hurt players on their own turns, like Corsair. Every Swamp Hag in play gives its own Curse, so
  with several out the owners are worked out from the number of cards bought. A hand can only go back once, so several Haunted
  Woods are shown as shared. A Champion in play protects its owner, like Lighthouse.
- **Mission** gives an extra turn, like Outpost. That no cards can be bought in it is not checked.
- `get_mats_and_tokens(game_id)` shows each Tavern mat, the tokens on piles and which side the Journey token is on.

## Simulated games

`simulator/` plays whole 5-player games with computer-chosen strategies and records them through the tracker's own tools. Each
Kingdom has four or five Adventures cards, the rest from the other six sets, and Platinum and Colony in about half the games.
Every game is marked as a test game, so statistics leave it out.

```bash
venv/bin/python simulator/run_batch.py 1
```

- There are 10 batches of 20 games. Batches can run at the same time, in any order.
- Running a batch again records only its missing games. Nothing is deleted: a game that was cut off stays, unfinished, and is named.
- Each game is compared with what really happened in it (final decks, Tavern mats, tokens, cards left in play) and put through
  `check_game`. The command ends with an error if any game failed.
- It reads `DATABASE_URL` from this checkout's `.env`, or from the main checkout's when run in a git worktree. `--env FILE` names
  another one. The shell's `DATABASE_URL` is never used. `--dry-run` plays the games without recording them.
- Players are `P001` to `P005`, which must exist.

## Lost connections

Every tool gives up if the database does not respond within `DB_TIMEOUT_SECONDS` (30, in
`mcp/mcp_oracle.py`). Each tool writes in a single transaction, so an interrupted call is
saved completely or not at all. Check the turn log before retrying. The database
also drops an abandoned session after the same time, so its lock does not block the retry.

## Input checks

The recording tools reject the following and write nothing:

- action types outside `ACTION_TYPES` in `mcp/mcp_oracle.py` (a likely typo gets a
  suggestion, e.g. "BYU" -> "Did you mean BUY?"). Add new types there if needed.
- quantities below 1 (0 is allowed in `log_complete_turn` and `log_starting_hand`,
  where it means none), and turn numbers below 1.
- games that do not exist, and players who are not in the game.
- events identical to the latest ones recorded for that turn, which are probably a
  resend. If it really happened again, pass `repeat=True`.
- new events or hands for a finished game. To correct one, pass `correction=True`.
- results in `finish_game` that place a player below someone who scored less.

These check input, not Dominion rules. Existing rows are not changed.

## Turns, ties and final decks

These need `migrations/001_turn_context_and_results.sql`. Apply it before restarting
Claude Desktop with the updated server (the previous server also works with it applied).
Run this from the project root. It uses the database in `.env` and ignores any
`DATABASE_URL` set in your shell:

```bash
DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/001_turn_context_and_results.sql
```

- **Whose turn:** `player_id` is who an event happened to and `active_player_id` is whose
  turn it was. For a Curse from Dad's Witch, log a GAIN for Chris with
  `active_player="Dad"`. Omitted, it is the player's own turn. NULL in the database means
  the row predates the migration.
- **Extra turns:** keep the same `turn_number` and set `extra_turn=1` (2 for a second one).
  If Journey, Mission or Outpost gave an extra turn but nothing was recorded for it, the player probably had
  no cards in hand. `get_turn_log` then says so. Everything they had in play is treated as gone, also if only a starting hand was recorded.
- **Seat order:** `start_smart_game` saves the order of `player_names`; list who goes
  first first.
- **Ties:** on equal scores, fewer turns places higher (extra turns do not count), and
  equal turns share the placement. For a shared win, give each winner placement 1 and
  pass `winner_identifier=null`; `games.winner_id` is then NULL, so use
  `gameplayers.placement = 1` to find winners. Turns are counted from the log. Pass
  `turns_taken` if the log is incomplete. Players with no recorded turns are not checked.
- **Final decks:** `finaldeckcomposition` stores only decks passed in `final_decks`. If
  one is missing, `finish_game` returns a deck calculated from the log for the user to
  confirm. It assumes a start of 7 Copper and 3 Estates and leaves out Events, which are
  bought but never enter a deck.

The database also rejects events with an unknown card ID, a missing game, player, turn
or action, a turn below 1 or a negative quantity. These catch broken rows, not illegal
moves.

## Deleting games

`clear_db.py` deletes only the games you name (`python clear_db.py G-300 G-400`), or all
of them with `--all`. It lists them and asks you to type a confirmation first.

## Card catalog integrity

`register_cards` now requires an explicit ID-to-name mapping, for example:

```json
{"cards": {"B027": "Copper"}, "expansion_set": "Base 2E"}
```

The old `card_names` argument is no longer accepted. Never invent IDs to satisfy
this schema. IDs are normalized to uppercase and must contain letters followed
by digits. Identical registrations are skipped; conflicting IDs or duplicate
name/expansion pairs reject the whole transaction. Costs and other metadata must
still be populated separately. Registration briefly locks the cards table against
concurrent writes while checking and inserting catalog entries.

Card names can be plural ("Coppers") or use a curly apostrophe. Lookup ignores legacy rows whose IDs do not match the coded format and
requires an explicit ID when a name matches multiple valid entries. Existing bad
rows and references are not automatically deleted or repaired. Restart Claude
Desktop after updating so it reloads the new tool schema. No migration is required.

## Platinum and Colony

These need `migrations/002_platinum_colony.sql`. Apply it before restarting Claude Desktop
with the updated server (the previous server also works with it applied). Run this from the
project root:

```bash
DB_URL="$(venv/bin/python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['DATABASE_URL'])")" && psql "$DB_URL" -v ON_ERROR_STOP=1 -f migrations/002_platinum_colony.sql
```

Platinum and Colony are optional in any game but always come as a pair, so
`games.uses_platinum_colony` holds one setting: true, false, or NULL for older games where
it was not recorded.

- `start_smart_game` requires `uses_platinum_colony`. The Oracle asks if the user has not said.
- When it is false, the recording tools and `final_decks` refuse either card. When it is
  true or NULL, they are recorded like Gold or Province.
- `set_platinum_colony(game_id, uses_platinum_colony)` corrects the setting. It refuses
  false if either card is already recorded in that game.
- `get_game_notes` shows the setting. `set_kingdom_cards` refuses both cards, since they are
  not Kingdom cards.

## Kingdom and score checks

- `set_kingdom_cards` refuses basic cards, Loot and repeats. It warns, but still saves, if the
  game does not have 10 Kingdom cards. Events, Traits and Prophecies are listed with the
  Kingdom but not counted. It adds to what is recorded; `replace=True` corrects the list.
- `finish_game` warns if a score differs from the player's final deck plus `VP_TOKEN` events.
  It uses the saved deck, or one calculated from the log. The reported score is always kept.
- Card values are in `FIXED_VP` and `score_deck` in `mcp/mcp_oracle.py`. When adding an
  expansion, add its Victory cards there. Until then, decks holding them are not checked.

## Checking a recorded game

`check_game(game_id)` looks for signs that a game was recorded wrongly. Run it after every test game. It
only reads the database, needs no migration, and works for unfinished games too (scores and decks are then skipped).
It reports:

- a player playing, trashing, discarding or passing more copies of a card than they could own by then
- more copies of a card gained than its pile holds (`pile_size`)
- turns that are missing or were recorded out of seating order
- cards still shown in play that should have left
- cards bought or gained that are not in the recorded Kingdom
- saved scores or final decks that do not match the log

Each finding gives the turn, player and `event_id` where there is one, so a wrong event can be removed with
`remove_game_event`. Missing turns, scores and final decks have no event of their own; they name related events where possible.

- **Likely mistake:** the records contradict each other.
- **Worth checking:** probably wrong, but there can be a good reason.
- **The log cannot tell:** not counted as mistakes. Usually `from_zone`, `cause`, the seating order or part of the Kingdom
  was not recorded. For example, two plays of one Smithy without a cause may be a Throne Room.

It prefers missing a problem over a false alarm:

- Only the first problem with a player's copies of a card is reported. Run it again after fixing something.
- Events added after a later turn was recorded count for any point in their own turn.
- Starting hands, draws, clean-up and reveals are not checked against the deck.
- Decks start from 7 Copper and 3 Estate, as in `finish_game`.

The rules are in `GameCheck` in `mcp/mcp_oracle.py`. Decks, cards in play, missing turns and scores come from the same helpers as
`finish_game` and `get_turn_log`. When adding an expansion, look at the card lists above `pile_size`: cards that play others again
(`REPLAYING_CARDS`) or without owning them (`BORROWING_CARDS`), that trash from the Supply (`SUPPLY_TRASHING_CARDS`), give
victory tokens (`TOKEN_CARDS`) or are Durations that always leave after one turn (`ONE_TURN_DURATIONS`).

## Starting games with unrecognized players

`start_smart_game` no longer registers unknown names automatically, because a typo
or unlinked nickname created a duplicate player. If any name does not match a
registered ID, alias or first name, nothing is written and the tool returns the
registered players so the user can be asked. To add someone who really is new,
list them in both arguments:

```json
{"player_names": ["Alice", "Zed"], "uses_platinum_colony": true, "new_players": ["Zed"]}
```

Names in `new_players` that already match a registered player use that player, and
listing the same person twice (for example by name and alias) is rejected. Restart
Claude Desktop after updating so it reloads the tool schema. No migration is required.
