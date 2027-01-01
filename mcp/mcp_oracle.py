from fastmcp import FastMCP
import psycopg2
import psycopg2.extensions
from psycopg2.extras import DictCursor
import difflib
import os
import re
import select
from pydantic import BaseModel, Field

# Initialize FastMCP Server
mcp = FastMCP("Dominion Oracle")

# Securely grab your Neon connection string from environment variables
DATABASE_URL = os.environ.get("DATABASE_URL")

# Longest wait for any single database response, including connecting.
DB_TIMEOUT_SECONDS = 30

def wait_for_database(conn):
    """Gives up on a silent connection; by default psycopg2 can wait on one for many minutes."""
    while True:
        state = conn.poll()
        if state == psycopg2.extensions.POLL_OK:
            return
        reading = [conn] if state == psycopg2.extensions.POLL_READ else []
        writing = [conn] if state == psycopg2.extensions.POLL_WRITE else []
        if not any(select.select(reading, writing, [], DB_TIMEOUT_SECONDS)):
            raise psycopg2.OperationalError(
                f"The database did not respond within {DB_TIMEOUT_SECONDS} seconds. If this was a change, "
                "check what was recorded before trying again.")

psycopg2.extensions.set_wait_callback(wait_for_database)

class OracleConnection(psycopg2.extensions.connection):
    def rollback(self):
        # A lost connection is already closed, and the database discards its open transaction.
        # Rolling back would raise and hide the original error.
        if not self.closed:
            super().rollback()

def get_db_connection():
    return psycopg2.connect(DATABASE_URL, cursor_factory=DictCursor, connection_factory=OracleConnection)

def resolve_player_id(cur, player_identifier: str) -> str:
    """Helper to resolve identifiers (Name, Alias, or ID) using the player_aliases table."""
    if player_identifier.upper().startswith("P_") or player_identifier.upper().startswith("P0"):
        return player_identifier.upper()
    
    cur.execute("SELECT player_id FROM player_aliases WHERE LOWER(alias) = LOWER(%s);", (player_identifier,))
    row = cur.fetchone()
    if row:
        return row[0]
        
    cur.execute("SELECT player_id FROM players WHERE LOWER(first_name) = LOWER(%s) LIMIT 1;", (player_identifier,))
    row = cur.fetchone()
    return row[0] if row else player_identifier

def singular_forms(name: str) -> list[str]:
    """Possible singulars of a plural card name, e.g. "Duchies" -> "Duchie", "Duchi", "Duchy"."""
    endings = (("s", ""), ("es", ""), ("ies", "y"))
    return [name[:-len(plural)] + singular for plural, singular in endings if name.lower().endswith(plural)]

def resolve_card_id(cur, card_identifier: str) -> str:
    """Resolve an explicit coded ID first, otherwise an unambiguous card name.

    Curly apostrophes, extra spaces and plurals ("Coppers") are accepted. An exact name
    always wins, so "Nobles" is never read as a plural.

    Legacy rows with name-based IDs are never selected. Ambiguous names require
    an explicit card ID instead of silently choosing one expansion's card.
    """
    identifier = " ".join(re.sub("[\u2018\u2019\u02bc`\u00b4]", "'", card_identifier).split())
    cur.execute("""
        SELECT card_id FROM cards
        WHERE card_id ~ '^[A-Za-z]+[0-9]+$' AND LOWER(card_id) = LOWER(%s);
    """, (identifier,))
    rows = cur.fetchall()
    for names in ([identifier], singular_forms(identifier)):
        if rows or not names:
            break
        cur.execute("""
            SELECT card_id FROM cards
            WHERE card_id ~ '^[A-Za-z]+[0-9]+$' AND LOWER(name) = ANY(%s);
        """, ([name.lower() for name in names],))
        rows = cur.fetchall()
    if not rows:
        raise ValueError(f"Card '{identifier}' has no registered coded ID. Register it with its official ID; do not invent one.")
    if len(rows) > 1:
        raise ValueError(f"Card '{identifier}' is ambiguous; supply an explicit card ID.")
    return rows[0][0]

ACTION_TYPES = ("PLAY", "DRAW", "BUY", "GAIN", "TRASH", "DISCARD", "REVEAL", "CLEANUP",
                "TOPDECK", "SET_ASIDE", "RETURN", "PASS", "RECEIVE", "STAY_IN_PLAY", "VP_TOKEN",
                "CALL", "EXCHANGE", "TOKEN")

def normalize_action(action_type: str) -> str:
    """Returns the canonical action type, or raises with a suggestion for a likely typo."""
    action = re.sub(r"[\s-]+", "_", action_type.strip().upper())
    if action in ACTION_TYPES:
        return action
    close = difflib.get_close_matches(action, ACTION_TYPES, n=1, cutoff=0.5)
    hint = f" Did you mean {close[0]}?" if close else ""
    raise ValueError(f"Unknown action type '{action_type}'.{hint} Use one of: {', '.join(ACTION_TYPES)}.")

# These only ever affect their owner, sometimes on another player's turn.
OWN_EFFECT_CARDS = ("Abundance", "Buried Treasure", "Cage", "Caravan Guard", "Diplomat", "Doubloons", "Duplicate", "Gondola",
                    "Jewelled Egg", "Mapmaker", "Moat", "Monkey", "Pirate", "Search", "Secluded Shrine", "Shield", "Stowaway", "Watchtower",
                    "Wealthy Village")

# Whether an event belongs to the player it happened to, whoever's turn it was. Takes OWN_EFFECT_CARDS.
# Cutthroat and Siren also attack, but the Loot from Cutthroat and the trashing for Siren are the owner's.
# Traits and Prophecies belong to no one. Frigate discards count for the player hurt; their owner is saved separately.
OWN_EFFECT_SQL = """(cause.name = ANY(%s) OR cause.rules_text IN ('Prophecy', 'Trait')
    OR (cause.name, e.action_type) IN (('Cutthroat', 'GAIN'), ('Siren', 'TRASH'), ('Frigate', 'DISCARD')))"""

# Opponents choose for themselves whether to trash a card when someone plays these.
OPPONENT_CHOICE_CARDS = ("Bishop",)

# These hurt opponents later, usually on the opponents' own turns, so whose card it was is saved separately.
# Corsair trashes a Silver or Gold they play; Blockade gives them a Curse; Frigate makes them discard after an Action;
# when they buy a card, Swamp Hag gives them a Curse and Haunted Woods puts their hand on their deck.
LASTING_ATTACKS = {"Corsair": "TRASH", "Blockade": "GAIN", "Frigate": "DISCARD", "Haunted Woods": "TOPDECK",
                   "Swamp Hag": "GAIN"}
LASTING_ATTACK_NAMES = "Corsair, Blockade, Frigate, Haunted Woods or Swamp Hag"
# Each of these in play gives its own Curse, so the owners can be told apart even when several players have one.
CURSING_ATTACKS = ("Blockade", "Swamp Hag")

# Extra turns come from these, with the action that gives one.
EXTRA_TURN_GIVERS = (("Journey", "BUY"), ("Mission", "BUY"), ("Outpost", "PLAY"))

# How many plays with this cause make up one repeated card. Flagship and Daimyo repeat a card
# that was already played normally, so only the second play has them as its cause.
REPEAT_CARDS = {"Throne Room": 2, "King's Court": 3, "King's Cache": 3, "Tiara": 2, "Practice": 2, "Disciple": 2,
                "Flagship": 1, "Daimyo": 1, "Royal Carriage": 1}
REPLAY_ONLY = tuple(name for name, plays in REPEAT_CARDS.items() if plays == 1)

# Adventures. Reserve cards go to their owner's Tavern mat when played, and most are called from it later.
RESERVE_CARDS = ("Coin of the Realm", "Distant Lands", "Duplicate", "Guide", "Ratcatcher", "Royal Carriage", "Teacher",
                 "Transmogrify", "Wine Merchant")
DISTANT_LANDS_VP = 4  # each, only on the Tavern mat

# Tokens as stored in gameevents.token, with what they are called. Each player has one of each.
TOKENS = {"PLUS_CARD": "+1 Card token", "PLUS_ACTION": "+1 Action token", "PLUS_BUY": "+1 Buy token",
          "PLUS_COIN": "+$1 token", "CHEAPER": "-$2 cost token", "TRASHING": "Trashing token", "ESTATE": "Estate token",
          "MINUS_CARD": "-1 Card token", "MINUS_COIN": "-$1 token"}
TOKEN_ALIASES = {"+1_CARD": "PLUS_CARD", "+1_ACTION": "PLUS_ACTION", "+1_BUY": "PLUS_BUY", "+1_COIN": "PLUS_COIN",
                 "+$1": "PLUS_COIN", "-$2": "CHEAPER", "-2_COST": "CHEAPER", "-$2_COST": "CHEAPER", "-1_CARD": "MINUS_CARD",
                 "-$1": "MINUS_COIN", "-1_COIN": "MINUS_COIN"}
PLAYER_TOKENS = ("MINUS_CARD", "MINUS_COIN")  # taken by a player; the others go on a pile
# What each of these does with a token. Teacher moves one of four, so that has to be said.
TOKEN_GIVERS = {"Pathfinding": "PLUS_CARD", "Lost Arts": "PLUS_ACTION", "Seaway": "PLUS_BUY", "Training": "PLUS_COIN",
                "Ferry": "CHEAPER", "Plan": "TRASHING", "Inheritance": "ESTATE", "Borrow": "MINUS_CARD",
                "Raid": "MINUS_CARD", "Relic": "MINUS_CARD", "Ball": "MINUS_COIN", "Bridge Troll": "MINUS_COIN"}
JOURNEY_CARDS = ("Giant", "Pilgrimage", "Ranger")  # each turns the Journey token over, which starts face up

# Omens remove a Sun token from the game's Prophecy each time they are played.
OMENS = ("Kitsune", "Mountain Shrine", "Poet", "River Shrine", "Rustic Village", "Tea House")
SUN_TOKENS = {2: 5, 3: 8, 4: 10, 5: 12, 6: 13}  # by number of players

# How many times the instructions of event e's card were followed, e.g. the Sun tokens removed by a play of an
# Omen. The Reckless Trait makes players follow a card twice, so an Omen from that pile removes two each time.
FOLLOWED_SQL = """e.quantity * CASE WHEN EXISTS (
    SELECT 1 FROM gamekingdomcards tk JOIN cards trait ON trait.card_id = tk.card_id
    WHERE tk.game_id = e.game_id AND tk.trait_pile_card_id = e.card_id AND trait.name = 'Reckless') THEN 2 ELSE 1 END"""

# How to record each Prophecy once it is active.
PROPHECY_RECORDING = {
    "Approaching Army": "It only adds coins, so there is nothing extra to record.",
    "Biding Time": "Record cards still in hand at Clean-up as SET_ASIDE from HAND instead of CLEANUP, and as DRAW "
                   "from SET_ASIDE at the start of that player's next turn. The starting hand is the hand before that.",
    "Bureaucracy": "Record each extra Copper as a GAIN.",
    "Divine Wind": "The old Kingdom piles are gone. Ask for the ten new ones and record them with set_kingdom_cards "
                   "and divine_wind=True.",
    "Enlightenment": "For a Treasure played in the Action phase, record the PLAY, then the DRAW with that Treasure as "
                     "the cause.",
    "Flourishing Trade": "It only changes costs and Buys, so there is nothing extra to record.",
    "Good Harvest": "It only adds coins and Buys, so there is nothing extra to record.",
    "Great Leader": "It only adds Actions, so there is nothing extra to record.",
    "Growth": "Record each cheaper card as a GAIN.",
    "Harsh Winter": "It only moves Debt, so there is nothing extra to record.",
    "Kind Emperor": "Record a GAIN to HAND at the start of each turn, and one right now for the player who removed the "
                    "last Sun token.",
    "Panic": "Record Treasures discarded from play as RETURN from IN_PLAY, since they leave the deck.",
    "Progress": "Record gained cards, including bought ones, with to_zone DECK_TOP.",
    "Rapid Expansion": "Record gained and bought Actions and Treasures with to_zone SET_ASIDE, then as PLAY from "
                       "SET_ASIDE on that player's next turn.",
    "Sickness": "At the start of each turn, record a GAIN of a Curse to DECK_TOP or a DISCARD from HAND.",
}

def refuse_one_sided_pass(actions, correction: bool) -> None:
    """A pass recorded for one player only would take a card from one deck and never add it to another."""
    if not correction and any(action in ("PASS", "RECEIVE") for action in actions):
        raise ValueError("Use log_masquerade for passed cards, so that both the giver and the receiver are recorded. "
                         "Only to repair one side of a recorded pass, call again with correction=True.")

def refuse_unpaired_exchange(events: list[tuple[str, int]], correction: bool) -> None:
    """An exchange without the card that went back would leave that card in the player's deck. Takes (action, quantity)."""
    given, taken = (sum(quantity for action, quantity in events if action == kind) for kind in ("RETURN", "EXCHANGE"))
    if not correction and given < taken:
        raise ValueError("An exchange is two events in one log_ordered_events call: RETURN of the old card from IN_PLAY, then "
                         "EXCHANGE of the new card from NON_SUPPLY, both with the old card as the cause. Only to add the "
                         "missing half of a recorded exchange, call again with correction=True.")

def find_token(cur, action: str, card_id: str, cause_id: str | None, token: str | None) -> str | None:
    """Which token a TOKEN event is about, worked out from its cause if it was not given. None for other events."""
    if action != "TOKEN":
        if token:
            raise ValueError("token is only for the action type TOKEN.")
        return None
    cur.execute("SELECT card_id, name, rules_text FROM cards WHERE card_id = ANY(%s);", ([card_id, cause_id or card_id],))
    cards = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
    card, kind = cards[card_id]
    giver = cards[cause_id][0] if cause_id else card
    if token:
        found = re.sub(r"[\s_]+", "_", token.strip().upper().removesuffix(" TOKEN"))
        found = TOKEN_ALIASES.get(found, found)
        if found not in TOKENS:
            raise ValueError(f"Unknown token '{token}'. Use one of: {', '.join(TOKENS)}.")
    else:
        found = TOKEN_GIVERS.get(giver)
        if not found:
            raise ValueError(f"Say which token it was with token, one of: {', '.join(TOKENS)}.")
    if found not in PLAYER_TOKENS and (kind in LANDSCAPES or card == "Teacher"):
        raise ValueError(f"The card of this event must be the pile the {TOKENS[found]} went on, with {card} as the cause.")
    return found

FROM_ZONES = ("HAND", "DECK", "DISCARD", "IN_PLAY", "SUPPLY", "NON_SUPPLY", "TRASH", "SET_ASIDE")
ZONE_ALIASES = {"DISCARD_PILE": "DISCARD", "DRAW_PILE": "DECK", "PLAY": "IN_PLAY", "MAT": "SET_ASIDE"}

TO_ZONES = ("HAND", "DECK_TOP", "DECK_BOTTOM", "DISCARD", "IN_PLAY", "SET_ASIDE")
TO_ZONE_ALIASES = {**ZONE_ALIASES, "DECK": "DECK_TOP", "DRAW_PILE": "DECK_TOP", "TOP_OF_DECK": "DECK_TOP",
                   "BOTTOM_OF_DECK": "DECK_BOTTOM"}

def normalize_zone(value: str | None, field: str = "from_zone") -> str | None:
    """Returns the canonical from_zone or to_zone, or None if it was not given."""
    if value is None:
        return None
    zones, aliases = (TO_ZONES, TO_ZONE_ALIASES) if field == "to_zone" else (FROM_ZONES, ZONE_ALIASES)
    zone = re.sub(r"[\s-]+", "_", value.strip().upper())
    zone = aliases.get(zone, zone)
    if zone not in zones:
        raise ValueError(f"Unknown {field} '{value}'. Use one of: {', '.join(zones)}, or leave it out.")
    return zone

def describe_origin(from_zone: str | None, to_zone: str | None, cause: str | None, owner: str | None = None) -> str:
    """e.g. " (from supply, to hand, because of Artisan)", or "" if nothing was recorded."""
    details = [f"{word} {zone.lower().replace('_', ' ')}" for word, zone in (("from", from_zone), ("to", to_zone)) if zone]
    if cause:
        details.append(f"because of {owner}'s {cause}" if owner else f"because of {cause}")
    return f" ({', '.join(details)})" if details else ""

def check_quantities(label: str, cards: dict[str, int], minimum: int = 0) -> None:
    for card, quantity in cards.items():
        if type(quantity) is not int or quantity < minimum:
            raise ValueError(f"{label} quantity for '{card}' must be a whole number of at least {minimum}, got {quantity}.")

def check_turn(cur, game_id: str, player_identifier: str, turn_number: int, correction: bool) -> str:
    """Returns the player's ID if this turn can be recorded, otherwise raises.

    Also serializes writes to the same game and turn until the transaction ends.
    """
    if turn_number < 1:
        raise ValueError(f"Turn number must be 1 or higher, got {turn_number}.")
    # The timeout makes the database drop our session, and this lock, if we lose the connection.
    # Otherwise the lock could outlive us and block a retry.
    cur.execute("""
        SELECT set_config('idle_in_transaction_session_timeout', %s, true), pg_advisory_xact_lock(hashtext(%s));
    """, (f"{DB_TIMEOUT_SECONDS}s", f"{game_id}:{turn_number}"))
    cur.execute("""
        SELECT g.winning_score, gp.player_id FROM games g
        LEFT JOIN gameplayers gp ON gp.game_id = g.game_id
        WHERE g.game_id = %s ORDER BY gp.player_id;
    """, (game_id,))
    rows = cur.fetchall()
    if not rows:
        raise ValueError(f"Game {game_id} was not found.")
    player_id = resolve_player_id(cur, player_identifier)
    roster = [row[1] for row in rows if row[1]]
    if player_id not in roster:
        raise ValueError(f"'{player_identifier}' is not a player in {game_id}. Players: {', '.join(roster) or 'none'}.")
    if rows[0][0] is not None and not correction:
        raise ValueError(f"{game_id} is already finished. Check the game ID with the user; only if they "
                         "are correcting this finished game, call again with correction=True.")
    return player_id

def describe_platinum_colony(uses_platinum_colony: bool | None) -> str:
    setting = {True: "in use", False: "not in use", None: "not recorded"}[uses_platinum_colony]
    return f"Platinum and Colony: {setting}."

def find_platinum_colony(cur, card_ids) -> list[str]:
    """Names of Platinum and Colony, if they are among these cards."""
    cur.execute("SELECT name FROM cards WHERE name IN ('Platinum', 'Colony') AND card_id = ANY(%s) ORDER BY name;",
                (list(card_ids),))
    return [row[0] for row in cur.fetchall()]

def check_platinum_colony(cur, game_id: str, card_ids) -> None:
    """Refuses Platinum and Colony in a game set up without them. Unknown (older) games allow them."""
    found = find_platinum_colony(cur, card_ids)
    if not found:
        return
    cur.execute("SELECT uses_platinum_colony FROM games WHERE game_id = %s;", (game_id,))
    if cur.fetchone()[0] is False:
        raise ValueError(f"{game_id} is set up without Platinum and Colony, but this includes {' and '.join(found)}. "
                         "Check with the user; if the game does use them, call set_platinum_colony first.")

def find_prophecies(cur, game_id: str) -> list[str]:
    cur.execute("""
        SELECT c.name FROM gamekingdomcards k JOIN cards c ON c.card_id = k.card_id
        WHERE k.game_id = %s AND c.rules_text = 'Prophecy' ORDER BY c.name;
    """, (game_id,))
    return [row[0] for row in cur.fetchall()]

def find_trait_piles(cur, game_id: str) -> dict[str, str | None]:
    """The game's Traits, each with the name of the pile it is on, or None if that is not recorded."""
    cur.execute("""
        SELECT c.name, pile.name FROM gamekingdomcards k JOIN cards c ON c.card_id = k.card_id
        LEFT JOIN cards pile ON pile.card_id = k.trait_pile_card_id
        WHERE k.game_id = %s AND c.rules_text = 'Trait' ORDER BY c.name;
    """, (game_id,))
    return {row[0]: row[1] for row in cur.fetchall()}

def count_starting_sun_tokens(cur, game_id: str) -> int | None:
    """Sun tokens the Prophecy starts with, or None for a number of players the rules do not cover."""
    cur.execute("SELECT COUNT(*) FROM gameplayers WHERE game_id = %s;", (game_id,))
    return SUN_TOKENS.get(cur.fetchone()[0])

def describe_prophecy_recording(cur, game_id: str, prophecy: str) -> str:
    if prophecy == "Divine Wind":
        cur.execute("SELECT COUNT(*) FROM gamekingdomcards WHERE game_id = %s AND role = 'DIVINE_WIND';", (game_id,))
        recorded = cur.fetchone()[0]
        if recorded >= KINGDOM_SIZE:
            return "The old Kingdom piles are gone, and the ten new ones are already recorded."
        if recorded:
            return (f"The old Kingdom piles are gone, and {recorded} of the ten new ones are recorded. Ask for the "
                    "rest and add them with set_kingdom_cards and divine_wind=True.")
    return f"{PROPHECY_RECORDING.get(prophecy, '')} Give {prophecy} as the cause of anything it makes happen.".strip()

def describe_sun_tokens(cur, game_id: str, plays: dict[str, int]) -> str:
    """Says how many Sun tokens are left after these just-recorded plays (card ID to quantity), or "" without Omens."""
    cur.execute("SELECT card_id, name FROM cards WHERE name = ANY(%s) AND card_id = ANY(%s);", (list(OMENS), list(plays)))
    omens = cur.fetchall()
    removed = sum(plays[card_id] for card_id, _ in omens)
    if not removed:
        return ""
    prophecies, start = find_prophecies(cur, game_id), count_starting_sun_tokens(cur, game_id)
    if len(prophecies) != 1:
        return (" NOTE: an Omen was played, but this game does not have exactly one Prophecy recorded. Ask the user "
                "which one it is and add it with set_kingdom_cards.")
    if start is None:
        return ""
    reckless = find_trait_piles(cur, game_id).get("Reckless")
    removed += sum(plays[card_id] for card_id, name in omens if name == reckless)
    cur.execute(f"""
        SELECT COALESCE(SUM({FOLLOWED_SQL}), 0) FROM gameevents e JOIN cards c ON c.card_id = e.card_id
        WHERE e.game_id = %s AND e.action_type = 'PLAY' AND c.name = ANY(%s);
    """, (game_id, list(OMENS)))
    left, prophecy = start - int(cur.fetchone()[0]), prophecies[0]
    if left > 0:
        return f" {prophecy} has {left} Sun token{'s' if left != 1 else ''} left."
    if left + removed > 0:
        return (f" The last Sun token is gone, so {prophecy} is now active for the rest of the game. "
                f"{describe_prophecy_recording(cur, game_id, prophecy)}")
    return ""

def check_extra_turn(extra_turn: int) -> None:
    if extra_turn < 0:
        raise ValueError(f"extra_turn must be 0 (normal turn) or higher, got {extra_turn}.")

def insert_events(cur, game_id: str, player_id: str, turn_number: int,
                  events: list[tuple], repeat: bool,
                  active_player_id: str, extra_turn: int) -> None:
    """Inserts one player's events in order.

    Each is (action, card_id, quantity, from_zone, cause_card_id, to_zone, cause_player_id, token).
    """
    insert_player_events(cur, game_id, turn_number, [(player_id, *event) for event in events], repeat,
                         active_player_id, extra_turn)

def insert_player_events(cur, game_id: str, turn_number: int,
                         events: list[tuple], repeat: bool,
                         active_player_id: str, extra_turn: int) -> None:
    """Inserts events that each start with the player they happened to. Refuses an immediate resend."""
    if not repeat:
        cur.execute("""
            SELECT player_id, action_type, card_id, quantity, from_zone, cause_card_id, to_zone, cause_player_id,
                   token, active_player_id, extra_turn
            FROM gameevents
            WHERE game_id = %s AND turn_number = %s ORDER BY event_id DESC LIMIT %s;
        """, (game_id, turn_number, len(events)))
        latest = [tuple(row) for row in cur.fetchall()][::-1]
        # Compared without the owner when none was given, since the stored one may have been filled in.
        if len(latest) == len(events) and all(
                stored[:7] == event[:7] and event[7] in (None, stored[7]) and stored[8:] == (event[8], active_player_id, extra_turn)
                for stored, event in zip(latest, events)):
            raise ValueError("The latest events recorded for this turn are identical, so this looks like a "
                             "resend. If it really happened again, call again with repeat=True.")
    for player_id, action, card_id, quantity, from_zone, cause_card_id, to_zone, cause_player_id, token in events:
        cur.execute("""
            INSERT INTO gameevents (game_id, player_id, turn_number, action_type, card_id, quantity,
                                    active_player_id, extra_turn, from_zone, cause_card_id, to_zone,
                                    cause_player_id, token)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
        """, (game_id, player_id, turn_number, action, card_id, quantity, active_player_id, extra_turn,
              from_zone, cause_card_id, to_zone, cause_player_id, token))

def is_lasting_hit(cause: str | None, action: str, card: str, to_zone: str | None, own_turn: bool) -> bool:
    """Whether an opponent's Corsair, Blockade, Frigate, Haunted Woods or Swamp Hag did this.

    Blockade also gains and sets aside its owner's own card. Frigate also hurts players who play an
    Action on someone else's turn.
    """
    return ((own_turn or cause == "Frigate") and LASTING_ATTACKS.get(cause) == action
            and (cause not in CURSING_ATTACKS or (card == "Curse" and to_zone != "SET_ASIDE")))

def find_lasting_attackers(cur, game_id: str, event_ids: list[int]) -> dict[int, list[dict]]:
    """For each of these hits, the other players with that card still in play, in seating order.

    It stayed at the end of their latest turn, or the player whose turn it is (when that is not the hurt player)
    has played it this turn. Leaves out players whose attack did not affect the hurt player, because of a Moat
    revealed right after every play of it or a Lighthouse or Champion in play.
    """
    cur.execute(f"""
        WITH events AS MATERIALIZED (  -- read once: there is no index by game
            SELECT * FROM gameevents WHERE game_id = %(game)s
        ), unrecorded AS MATERIALIZED ({UNRECORDED_EXTRA_TURNS}), hits AS (
            SELECT h.event_id, h.player_id AS victim, h.cause_card_id AS cause, h.turn_number AS turn,
                   h.extra_turn AS extra, h.active_player_id AS active, a.seat_order AS active_seat,
                   v.seat_order AS victim_seat
            FROM events h
            JOIN gameplayers a ON a.game_id = h.game_id AND a.player_id = h.active_player_id
            JOIN gameplayers v ON v.game_id = h.game_id AND v.player_id = h.player_id
            WHERE h.event_id = ANY(%(events)s)
        ), attackers AS (
            SELECT DISTINCT h.*, s.player_id, gp.seat_order, s.turn_number AS attack_turn, s.extra_turn AS attack_extra
            FROM hits h
            JOIN events s ON s.card_id = h.cause
             AND s.player_id = s.active_player_id AND s.player_id <> h.victim
            JOIN gameplayers gp ON gp.game_id = s.game_id AND gp.player_id = s.player_id
            WHERE CASE WHEN s.player_id = h.active
                  THEN s.action_type = 'PLAY' AND s.turn_number = h.turn AND s.extra_turn = h.extra
                  ELSE s.action_type = 'STAY_IN_PLAY'
                    AND s.turn_number = h.turn - CASE WHEN gp.seat_order > h.active_seat THEN 1 ELSE 0 END
                    AND s.extra_turn = (SELECT MAX(e.extra_turn) FROM events e
                                        WHERE e.active_player_id = s.player_id AND e.turn_number = s.turn_number)
                    AND (s.turn_number, s.player_id) NOT IN (SELECT turn_number, player_id FROM unrecorded)
                  END
        )
        SELECT a.event_id, a.player_id, p.first_name, a.attack_turn, a.attack_extra
        FROM attackers a JOIN players p ON p.player_id = a.player_id
        WHERE (SELECT COALESCE(SUM(m.quantity), 0) FROM events m
               JOIN cards c ON c.card_id = m.card_id AND c.name = 'Moat'
               WHERE m.player_id = a.victim AND m.action_type = 'REVEAL'
                 AND m.active_player_id = a.player_id AND m.turn_number = a.attack_turn AND m.extra_turn = a.attack_extra
                 AND a.cause IN (m.cause_card_id, (
                     SELECT l.card_id FROM events l WHERE l.player_id = a.player_id
                       AND l.active_player_id = a.player_id AND l.action_type = 'PLAY' AND l.event_id < m.event_id
                       AND l.turn_number = m.turn_number AND l.extra_turn = m.extra_turn
                     ORDER BY l.event_id DESC LIMIT 1))
              ) < (SELECT COALESCE(SUM(l.quantity), 1) FROM events l
                   WHERE l.player_id = a.player_id AND l.active_player_id = a.player_id AND l.action_type = 'PLAY'
                     AND l.card_id = a.cause AND l.turn_number = a.attack_turn AND l.extra_turn = a.attack_extra)
          AND NOT EXISTS (
              SELECT 1 FROM events l JOIN cards c ON c.card_id = l.card_id AND c.name IN ('Lighthouse', 'Champion')
              WHERE l.player_id = a.victim AND l.active_player_id = a.victim
                AND l.action_type = 'STAY_IN_PLAY'
                AND l.turn_number = a.attack_turn - CASE WHEN a.victim_seat > a.seat_order THEN 1 ELSE 0 END
                AND l.extra_turn = (SELECT MAX(e.extra_turn) FROM events e
                                    WHERE e.active_player_id = l.player_id AND e.turn_number = l.turn_number)
                AND (l.turn_number, l.player_id) NOT IN (SELECT turn_number, player_id FROM unrecorded))
        ORDER BY a.event_id, a.seat_order;
    """, {'game': game_id, 'events': list(event_ids)})
    found = {event_id: [] for event_id in event_ids}
    for event_id, player_id, name, turn, extra in cur.fetchall():
        found[event_id].append({'id': player_id, 'name': name, 'turn': turn, 'extra': extra})
    return found

def match_blockades(aside: dict[str, dict[str, int]], turn: list[tuple], event_id: int) -> tuple[list[str], dict[int, str]]:
    """Works out whose Blockade gave a Curse, from the cards that the Blockades set aside.

    aside has each possible owner's cards set aside, empty if not recorded. turn has the hurt player's events in
    order: (event_id, kind, card, quantity, owner), with kind CURSE for a Curse from a Blockade, GAIN or OTHER.
    Returns who it can have been, and owners by event_id for every Curse this turn that is now certain.
    """
    owners = list(aside)
    unknown = [owner for owner in owners if not aside[owner]]
    before, previous = [], None  # gains before this Curse, and the event right before it
    for number, kind, card, quantity, _ in turn:
        if number >= event_id:
            break
        if kind != "CURSE":
            previous = (kind, card)
        if kind == "GAIN":
            before.append(card)
    matching = lambda card: [owner for owner in owners if aside[owner].get(card)]
    possible = [owner for owner in owners if any(owner in matching(card) for card in before)]
    if not possible:
        # The gain was not recorded, or a Blockade's card was not.
        possible = (unknown if before else None) or owners
        return possible, {event_id: possible[0]} if len(possible) == 1 else {}
    if len(possible) == 1:
        return possible, {event_id: possible[0]}

    # Each Blockade gives one Curse for each copy gained, so when all of them were recorded, each owner gave
    # their share. First compare the Curses right after each gain, then those of the whole turn.
    def allot(gains, curses):
        share = {owner: sum(quantity * aside[owner].get(card, 0) for card, quantity in gains) for owner in owners}
        if unknown or sum(quantity for _, quantity, _ in curses) != sum(share.values()):
            return {}
        for _, quantity, owner in curses:
            if owner:
                share[owner] = share.get(owner, 0) - quantity
        allotted = {}
        for number, quantity, owner in curses:
            if not owner:
                fits = [o for o in owners if share[o] >= quantity]
                if not fits:
                    return {}
                allotted[number] = fits[0]
                share[fits[0]] -= quantity
        return {} if any(share.values()) else allotted

    certain, gains, curses, group, last = {}, [], [], None, None
    groups = []  # (gain, the Curses after it, up to the next gain), if a Curse came right after the gain
    for number, kind, card, quantity, owner in turn:
        if kind == "GAIN":
            gains.append((card, quantity))
            group = None
        elif kind == "CURSE":
            curses.append((number, quantity, owner))
            if last == "GAIN":
                group = []
                groups.append((gains[-1], group))
            if group is not None:
                group.append(curses[-1])
        last = kind
    for gain, following in groups:
        certain.update(allot([gain], following))
    settled = [(number, quantity, owner or certain.get(number)) for number, quantity, owner in curses]
    certain.update(allot(gains, settled))
    if event_id in certain:
        return [certain[event_id]], certain
    if previous and previous[0] == "GAIN" and len(matching(previous[1])) == 1:
        return matching(previous[1]), {**certain, event_id: matching(previous[1])[0]}
    return possible, certain

def find_attack_owners(cur, game_id: str, event_ids: list[int]) -> tuple[dict[int, list[tuple[str, str]]], dict[int, str], set[int]]:
    """Who can have caused each of these hits on a player's own turn: (ID, name) by event_id.

    Also returns the owners that are certain, which can include other Curses of the same turn, and the hits that
    were narrowed down by the cards the Blockades set aside or the cards bought with several Swamp Hags out.
    """
    found = find_lasting_attackers(cur, game_id, event_ids)
    certain = {event_id: attackers[0]['id'] for event_id, attackers in found.items() if len(attackers) == 1}
    several = [event_id for event_id, attackers in found.items() if len(attackers) > 1]
    narrowed = set()
    if several:
        cur.execute("""
            SELECT h.event_id, h.player_id, h.turn_number, h.extra_turn, h.cause_card_id, c.name FROM gameevents h
            JOIN cards c ON c.card_id = h.cause_card_id WHERE h.event_id = ANY(%s) AND c.name = ANY(%s) ORDER BY 1;
        """, (several, list(CURSING_ATTACKS)))
        for event_id, victim, turn, extra, attack, attack_name in cur.fetchall():
            # A Blockade gives a Curse for a copy of its card that is gained, a Swamp Hag for any card that is bought.
            cur.execute("""
                SELECT e.event_id, CASE WHEN e.action_type = 'GAIN' AND e.cause_card_id = %s AND c.name = 'Curse' THEN 'CURSE'
                                        WHEN e.action_type = ANY(%s) AND c.rules_text IS DISTINCT FROM 'Event' THEN 'GAIN'
                                        ELSE 'OTHER' END,
                       e.card_id, e.quantity, e.cause_player_id
                FROM gameevents e JOIN cards c ON c.card_id = e.card_id
                WHERE e.game_id = %s AND e.player_id = %s AND e.active_player_id = %s AND e.turn_number = %s AND e.extra_turn = %s
                ORDER BY e.event_id;
            """, (attack, ['BUY'] if attack_name == "Swamp Hag" else ['BUY', 'GAIN'], game_id, victim, victim, turn, extra))
            events = [tuple(row) for row in cur.fetchall()]
            aside = {}
            for attacker in found[event_id]:
                if attack_name == "Swamp Hag":
                    cur.execute("""
                        SELECT COALESCE(SUM(quantity), 0) FROM gameevents
                        WHERE game_id = %s AND player_id = %s AND active_player_id = player_id AND turn_number = %s
                          AND extra_turn = %s AND card_id = %s AND action_type = 'PLAY';
                    """, (game_id, attacker['id'], attacker['turn'], attacker['extra'], attack))
                    plays = int(cur.fetchone()[0])
                    aside[attacker['id']] = {card: plays for _, kind, card, *_ in events if kind == "GAIN" and plays}
                    continue
                cur.execute("""
                    SELECT card_id, SUM(quantity) FROM gameevents
                    WHERE game_id = %s AND player_id = %s AND active_player_id = player_id AND turn_number = %s
                      AND extra_turn = %s AND cause_card_id = %s
                      AND (action_type = 'SET_ASIDE' OR action_type = 'GAIN' AND to_zone = 'SET_ASIDE') GROUP BY 1;
                """, (game_id, attacker['id'], attacker['turn'], attacker['extra'], attack))
                aside[attacker['id']] = {card: int(quantity) for card, quantity in cur.fetchall()}
            possible, settled = match_blockades(aside, events, event_id)
            if len(possible) < len(found[event_id]):
                narrowed.add(event_id)
                found[event_id] = [attacker for attacker in found[event_id] if attacker['id'] in possible]
            certain.update(settled)
    return {event_id: [(a['id'], a['name']) for a in attackers] for event_id, attackers in found.items()}, certain, narrowed

def check_attack_owners(cur, game_id: str, player_id: str, active_id: str, turn_number: int,
                        events: list[tuple]) -> tuple[list[tuple], int]:
    """Checks the reported owners of Corsair, Blockade and the like. Returns the events and how many are such hits.

    Also refuses a card set aside by Blockade that is not recorded as gained.

    Each event is (action, card_id, quantity, from_zone, cause_card_id, to_zone, cause_player_id, token). Several Curses
    in one event are split when they can come from different players' Blockades or Swamp Hags.
    """
    if not any(event[4] or event[6] for event in events):
        return events, 0
    cur.execute("SELECT card_id, name FROM cards WHERE card_id = ANY(%s);",
                (list({card_id for event in events for card_id in (event[1], event[4]) if card_id}),))
    names = dict(cur.fetchall())
    checked, hits = [], 0
    for action, card_id, quantity, from_zone, cause_id, to_zone, owner_id, token in events:
        cause = names.get(cause_id)
        if cause == "Blockade" and action == "SET_ASIDE":
            raise ValueError("Blockade gains the card it sets aside. Record it as one GAIN with to_zone SET_ASIDE instead of a "
                             "SET_ASIDE, or it is missing from the player's deck. If the GAIN is already recorded without "
                             "that to_zone, replace it.")
        hit = is_lasting_hit(cause, action, names.get(card_id), to_zone, player_id == active_id)
        if owner_id and not hit:
            raise ValueError("cause_player is only for a card trashed to an opponent's Corsair, a Curse from an opponent's "
                             f"Blockade or Swamp Hag or a hand put back by Haunted Woods, on {player_id}'s own turn, or a "
                             "discard to an opponent's Frigate. Otherwise leave it out.")
        if owner_id == player_id:
            raise ValueError(f"{player_id} cannot be hurt by their own {cause}. Check whose it was, or leave out cause_player.")
        copies = 1
        if hit and not owner_id and cause in CURSING_ATTACKS and quantity > 1:
            cur.execute("""
                SELECT COUNT(DISTINCT player_id) FROM gameevents WHERE game_id = %s AND card_id = %s
                  AND action_type = 'STAY_IN_PLAY' AND player_id <> %s AND turn_number BETWEEN %s AND %s;
            """, (game_id, cause_id, player_id, turn_number - 1, turn_number))
            if cur.fetchone()[0] > 1:
                copies, quantity = quantity, 1
        checked += [(action, card_id, quantity, from_zone, cause_id, to_zone, owner_id, token)] * copies
        hits += copies if hit else 0
    return checked, hits

def fill_attack_owners(cur, game_id: str, player_id: str, active_id: str, turn_number: int, extra_turn: int,
                       hits: int) -> str:
    """Saves whose Corsair, Blockade or other lasting attack the latest hits were, where that is certain, and describes them."""
    if not hits:
        return ""
    cur.execute("""
        SELECT e.event_id, e.action_type, c.name, e.to_zone, e.cause_player_id, cause.name
        FROM gameevents e JOIN cards c ON c.card_id = e.card_id JOIN cards cause ON cause.card_id = e.cause_card_id
        WHERE e.game_id = %s AND e.player_id = %s AND e.active_player_id = %s AND e.turn_number = %s AND e.extra_turn = %s
          AND cause.name = ANY(%s) ORDER BY e.event_id;
    """, (game_id, player_id, active_id, turn_number, extra_turn, list(LASTING_ATTACKS)))
    latest = [(event_id, cause, owner) for event_id, action, card, to_zone, owner, cause in cur.fetchall()
              if is_lasting_hit(cause, action, card, to_zone, player_id == active_id)][-hits:]
    blank = {event_id: cause for event_id, cause, owner in latest if not owner}
    if not blank:
        return ""
    possible, certain, narrowed = find_attack_owners(cur, game_id, list(blank))
    for event_id, owner_id in certain.items():
        cur.execute("UPDATE gameevents SET cause_player_id = %s WHERE event_id = %s AND cause_player_id IS NULL;",
                    (owner_id, event_id))
    cur.execute("SELECT player_id, first_name FROM players WHERE player_id = ANY(%s);", (list(set(certain.values())),))
    names = dict(cur.fetchall())
    notes = []
    for event_id, cause in blank.items():
        who = " and ".join(f"{name} ({player})" for player, name in possible[event_id])
        if event_id in certain:
            owner_id = certain[event_id]
            note = (f" Saved as {names[owner_id]} ({owner_id})'s {cause}, "
                    + ("since each Swamp Hag gives a Curse for every card bought." if event_id in narrowed and cause == "Swamp Hag"
                       else "going by the cards the Blockades set aside." if event_id in narrowed
                       else "since no other opponent has one recorded as still in play that affects them."))
        elif who:
            note = (f" NOTE: {who} each have one in play, so no single owner is saved for the {cause} and it is shown as "
                    "either's. If the user says whose it was, add it with set_attack_owner.")
        else:
            note = (f" NOTE: whose {cause} it was is not saved, because no opponent has one recorded as still in play. "
                    "If the user knows, add it with set_attack_owner.")
        if note not in notes:
            notes.append(note)
    if set(certain) - set(blank):
        notes.append(" This also settled who gave the earlier Curse this turn.")
    return "".join(notes)

def describe_turn(turn_number: int, player_id: str, active_player_id: str | None, extra_turn: int) -> str:
    """e.g. "Turn 3" or "Turn 3 (extra turn 1, P002's turn)"."""
    details = [f"extra turn {extra_turn}"] if extra_turn else []
    if active_player_id and active_player_id != player_id:
        details.append(f"{active_player_id}'s turn")
    return f"Turn {turn_number}" + (f" ({', '.join(details)})" if details else "")

# ==========================================
# READ TOOLS (Analytics)
# ==========================================

TEST_GAME_TEXT = "This is a test game, so statistics leave it out."

def describe_test_games(count: int, included: bool) -> str:
    """The last line of every report across games. count is the test games the report could have used."""
    return f"\nTest games {'included' if included else 'left out'}: {count}."

@mcp.tool()
def get_player_stats(player_identifier: str, include_test_games: bool = False) -> str:
    """Retrieves stats for games with recorded placements. Accepts player name, alias or ID.

    Test games are left out unless include_test_games is true.
    """
    conn = get_db_connection()
    cur = conn.cursor()
    actual_player_id = resolve_player_id(cur, player_identifier)
    
    query = """
        WITH results AS (
            SELECT gp.placement, gp.score, g.is_test
            FROM gameplayers gp JOIN games g ON g.game_id = gp.game_id
            WHERE gp.player_id = %s AND gp.placement IS NOT NULL
        )
        SELECT COUNT(*) AS games_played, COUNT(CASE WHEN placement = 1 THEN 1 END) AS wins, AVG(score) AS avg_score,
               (SELECT COUNT(*) FROM results WHERE is_test) AS test_games
        FROM results WHERE %s OR NOT is_test;
    """
    cur.execute(query, (actual_player_id, include_test_games))
    row = cur.fetchone()
    cur.close()
    conn.close()
    
    tests = describe_test_games(row['test_games'], include_test_games)
    if row['games_played'] == 0:
        return f"No data found for player {actual_player_id}.{tests}"
        
    win_rate = (row['wins'] / row['games_played']) * 100
    return f"Player {actual_player_id} Stats:\n- Games Played: {row['games_played']}\n- Wins: {row['wins']} ({win_rate:.1f}% Win Rate)\n- Avg Score: {format(row['avg_score'], '.1f') if row['avg_score'] is not None else 'unknown'} VP{tests}"

SMALL_SAMPLE = 5  # Fewer games than this is flagged as too few to rely on.
MIN_TURNS_AVAILABLE = 5  # Divine Wind games count for a card only if its pile was out this many of a player's turns.

# Shares of Action cards among the Actions and Treasures a player added to their deck.
BIG_MONEY_MAX_ACTION_SHARE = 0.25
ENGINE_MIN_ACTION_SHARE = 0.6
MIN_CARDS_FOR_STRATEGY = 5

def rate(part: int, whole: int) -> str:
    return f"{part} of {whole} ({part / whole:.0%})" if whole else "no games"

def kingdom_card_history(cur, player_id: str | None, include_unfinished: bool, include_test_games: bool) -> tuple[list, int]:
    """Per Kingdom card: games it was available, games bought, copies bought, and wins.
    Also returns how many test games these include or would have included.

    One "game" is one player in one game. Games where the player has no recorded BUY are
    left out, since an unlogged game would look like a choice not to buy. Events count too, but
    not the card set aside for Riverboat, which nobody can buy.

    When Divine Wind replaced the Kingdom, a game counts for a card only if its pile was out for at
    least MIN_TURNS_AVAILABLE of the player's turns, bought or not: leaving out only the unbought
    ones would make every card look more popular. The switch is found from the recorded Omen plays;
    if they do not add up to it, every pile counts.
    """
    params = {'player_id': player_id, 'include_unfinished': include_unfinished, 'include_test_games': include_test_games,
              'omens': list(OMENS), 'player_counts': list(SUN_TOKENS), 'tokens': list(SUN_TOKENS.values()),
              'landscapes': list(LANDSCAPES), 'min_turns': MIN_TURNS_AVAILABLE}
    cur.execute("""
        SELECT COUNT(*) FROM games g
        WHERE g.is_test AND (%(include_unfinished)s OR g.winning_score IS NOT NULL)
          AND g.game_id IN (SELECT game_id FROM gamekingdomcards WHERE role IS DISTINCT FROM 'RIVERBOAT')
          AND g.game_id IN (SELECT game_id FROM gameevents WHERE action_type = 'BUY' AND quantity > 0
                              AND (%(player_id)s::text IS NULL OR player_id = %(player_id)s));
    """, params)
    test_games = cur.fetchone()[0]
    cur.execute(f"""
        WITH omens AS (
            SELECT e.game_id, e.turn_number, e.event_id, COALESCE(e.active_player_id, e.player_id) AS player_id,
                   SUM({FOLLOWED_SQL}) OVER (PARTITION BY e.game_id ORDER BY e.event_id) AS removed
            FROM gameevents e JOIN cards c ON c.card_id = e.card_id
            WHERE e.action_type = 'PLAY' AND c.name = ANY(%(omens)s)
              AND e.game_id IN (SELECT game_id FROM gamekingdomcards WHERE role = 'DIVINE_WIND')
        ), wind AS (
            SELECT DISTINCT ON (o.game_id) o.game_id, o.turn_number, o.player_id, gp.seat_order
            FROM omens o
            JOIN gameplayers gp ON gp.game_id = o.game_id AND gp.player_id = o.player_id
            JOIN unnest(%(player_counts)s::int[], %(tokens)s::int[]) AS sun(players, tokens)
              ON sun.players = (SELECT COUNT(*) FROM gameplayers n WHERE n.game_id = o.game_id)
            WHERE o.removed >= sun.tokens
            ORDER BY o.game_id, o.event_id
        ), pile_turns AS (
            -- The player who removed the last token, and those after them, had the new piles that same turn.
            SELECT game_id, player_id, switch_turn - 1 AS old_turns, last_turn - switch_turn + 1 AS new_turns
            FROM (
                SELECT w.game_id, gp.player_id,
                       w.turn_number + CASE WHEN gp.player_id = w.player_id OR gp.seat_order > w.seat_order
                                            THEN 0 ELSE 1 END AS switch_turn,
                       (SELECT MAX(e.turn_number) FROM gameevents e WHERE e.game_id = w.game_id
                          AND COALESCE(e.active_player_id, e.player_id) = gp.player_id) AS last_turn
                FROM wind w JOIN gameplayers gp ON gp.game_id = w.game_id
            ) switches
        ), bought AS (
            SELECT game_id, player_id, card_id, SUM(quantity) AS copies
            FROM gameevents WHERE action_type = 'BUY' AND quantity > 0
            GROUP BY game_id, player_id, card_id
        ), played AS (
            SELECT gp.game_id, gp.player_id, gp.placement = 1 AS won
            FROM gameplayers gp JOIN games g ON g.game_id = gp.game_id
            WHERE (%(player_id)s::text IS NULL OR gp.player_id = %(player_id)s)
              AND (%(include_unfinished)s OR g.winning_score IS NOT NULL)
              AND (%(include_test_games)s OR NOT g.is_test)
              AND EXISTS (SELECT 1 FROM bought b WHERE b.game_id = gp.game_id AND b.player_id = gp.player_id)
        )
        SELECT c.name || CASE WHEN c.rules_text = 'Event' THEN ' (Event)' ELSE '' END AS name,
               COUNT(*) AS available,
               COUNT(b.copies) AS bought_in,
               COALESCE(SUM(b.copies), 0) AS copies,
               COUNT(*) FILTER (WHERE p.won AND b.copies IS NOT NULL) AS wins_with,
               COUNT(*) FILTER (WHERE p.won AND b.copies IS NULL) AS wins_without
        FROM played p
        JOIN gamekingdomcards k ON k.game_id = p.game_id AND k.role IS DISTINCT FROM 'RIVERBOAT'
        JOIN cards c ON c.card_id = k.card_id
        LEFT JOIN bought b ON b.game_id = p.game_id AND b.player_id = p.player_id AND b.card_id = k.card_id
        LEFT JOIN pile_turns t ON t.game_id = p.game_id AND t.player_id = p.player_id
        WHERE t.game_id IS NULL OR c.rules_text = ANY(%(landscapes)s)
           OR CASE WHEN k.role = 'DIVINE_WIND' THEN t.new_turns ELSE t.old_turns END >= %(min_turns)s
        GROUP BY c.card_id, c.name, c.rules_text;
    """, params)
    return cur.fetchall(), test_games

def classify_strategy(actions: int, treasures: int) -> str:
    """Labels a game by the Actions and Treasures the player bought or gained."""
    if actions + treasures < MIN_CARDS_FOR_STRATEGY:
        return "Too few cards recorded"
    share = actions / (actions + treasures)
    if share <= BIG_MONEY_MAX_ACTION_SHARE:
        return "Big Money"
    return "Engine" if share >= ENGINE_MIN_ACTION_SHARE else "Mixed"

def run_analysis(player_identifier: str | None, analyze) -> str:
    """Calls analyze(cur, player_id) on a read-only connection."""
    conn = get_db_connection()
    try:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            player_id = None
            if player_identifier is not None:
                player_id = find_registered_player(cur, player_identifier.strip())
                if player_id is None:
                    return f"No registered player matches '{player_identifier}'."
            return analyze(cur, player_id)
    except Exception as e:
        return f"Analysis failed: {e}"
    finally:
        conn.close()


@mcp.tool()
def get_favorite_cards(player_identifier: str, limit: int = 5, include_unfinished: bool = False,
                       include_test_games: bool = False) -> str:
    """Ranks the Kingdom cards a player chooses most, e.g. "what is Chris's favorite card?".

    A favorite is a card the player buys in a large share of the games where it was
    available, not the one with the most copies. Cards seen in few games rank lower.
    Counts BUY events only, in finished games unless include_unfinished is true.
    Basic cards such as Silver and Province are excluded. When Divine Wind replaced the Kingdom,
    piles that were out for only a few turns are left out for that game. Test games are left out
    unless include_test_games is true.
    """
    def analyze(cur, player_id):
        history, test_games = kingdom_card_history(cur, player_id, include_unfinished, include_test_games)
        tests = describe_test_games(test_games, include_test_games)
        bought = [row for row in history if row['bought_in']]
        if not bought:
            return (f"No Kingdom card buys found for {player_id} in "
                    f"{'any game' if include_unfinished else 'finished games'}.{tests}")
        # Adding one bought and one not-bought game keeps 1 of 1 from outranking 9 of 10.
        bought.sort(key=lambda row: (-(row['bought_in'] + 1) / (row['available'] + 2), -row['copies'], row['name']))
        lines = [f"Favorite Kingdom cards and Events for {player_id}, by how often they buy it when available:"]
        for place, row in enumerate(bought[:max(limit, 1)], start=1):
            few = " - few games" if row['available'] < SMALL_SAMPLE else ""
            lines.append(f"  {place}. {row['name']}: bought in {rate(row['bought_in'], row['available'])} games, "
                         f"{row['copies']} copies{few}")
        return "\n".join(lines) + tests
    return run_analysis(player_identifier, analyze)


@mcp.tool()
def get_card_win_rates(player_identifier: str | None = None, min_games: int = 1,
                       include_test_games: bool = False) -> str:
    """Compares win rates in finished games when a Kingdom card was bought and when it was not.

    Covers one player, or every player if player_identifier is omitted. Only games with
    the card in the Kingdom count. min_games hides cards bought in fewer games. Ordered
    by games bought in. A shared win counts as a win. When Divine Wind replaced the Kingdom,
    piles out for only a few turns are left out for that game. Test games are left out unless
    include_test_games is true. This shows which cards go along with winning, not that a card
    causes wins.
    """
    def analyze(cur, player_id):
        history, test_games = kingdom_card_history(cur, player_id, False, include_test_games)
        tests = describe_test_games(test_games, include_test_games)
        rows = [row for row in history if row['bought_in'] >= max(min_games, 1)]
        who = player_id or "all players"
        if not rows:
            return f"No finished games with enough recorded buys found for {who}.{tests}"
        rows.sort(key=lambda row: (-row['bought_in'], row['name']))
        lines = [f"Win rates by Kingdom card for {who} (one game = one player's result):"]
        for row in rows:
            skipped = row['available'] - row['bought_in']
            few = " - few games" if min(row['bought_in'], skipped) < SMALL_SAMPLE else ""
            lines.append(f"  - {row['name']}: won {rate(row['wins_with'], row['bought_in'])} when bought, "
                         f"{rate(row['wins_without'], skipped)} when available but not bought{few}")
        return "\n".join(lines) + tests
    return run_analysis(player_identifier, analyze)


@mcp.tool()
def get_head_to_head(player_a: str, player_b: str, include_test_games: bool = False) -> str:
    """Compares two players in the finished games they both played, e.g. "does Chris usually beat Dad?".

    Reports games shared, how often each finished ahead of the other, ties (the same placement),
    average scores and the average score margin. In games with more players only these two placements
    are compared, so finishing ahead does not mean winning the game. Averages use only games where both
    scores were recorded. Test games are left out unless include_test_games is true.
    """
    def analyze(cur, first):
        second = find_registered_player(cur, player_b.strip())
        if second is None:
            return f"No registered player matches '{player_b}'."
        if first == second:
            return f"'{player_a}' and '{player_b}' are both {first}. Name two different players."
        cur.execute("""
            SELECT a.placement AS placement_a, b.placement AS placement_b, a.score AS score_a, b.score AS score_b,
                   g.is_test
            FROM games g
            JOIN gameplayers a ON a.game_id = g.game_id AND a.player_id = %s
            JOIN gameplayers b ON b.game_id = g.game_id AND b.player_id = %s
            WHERE g.winning_score IS NOT NULL;
        """, (first, second))
        shared = cur.fetchall()
        tests = describe_test_games(sum(row['is_test'] for row in shared), include_test_games)
        rows = [row for row in shared if include_test_games or not row['is_test']]
        if not rows:
            return f"No finished games found with both {first} and {second}.{tests}"

        placed = [(row['placement_a'], row['placement_b']) for row in rows
                  if row['placement_a'] is not None and row['placement_b'] is not None]
        scored = [(row['score_a'], row['score_b']) for row in rows
                  if row['score_a'] is not None and row['score_b'] is not None]
        few = " Few games, so treat this as tentative." if len(rows) < SMALL_SAMPLE else ""
        lines = [f"Head to head for {first} and {second} over {len(rows)} shared finished game(s).{few}"]

        def few_recorded(games):
            """Flags a figure that rests on few games when the heading has not already said so."""
            return " - few games" if len(games) < SMALL_SAMPLE <= len(rows) else ""
        if placed:
            flag = few_recorded(placed)
            lines += [f"  - {first} finished ahead: {rate(sum(a < b for a, b in placed), len(placed))}{flag}",
                      f"  - {second} finished ahead: {rate(sum(b < a for a, b in placed), len(placed))}{flag}",
                      f"  - Tied: {rate(sum(a == b for a, b in placed), len(placed))}{flag}"]
        if len(placed) < len(rows):
            lines.append(f"  - Placements not recorded for both players: {rate(len(rows) - len(placed), len(rows))}")
        if scored:
            average_a, average_b = (sum(scores) / len(scored) for scores in zip(*scored))
            margin = sum(a - b for a, b in scored) / len(scored)
            leader = f"{first if margin > 0 else second} by {abs(margin):.1f} VP" if margin else "even"
            lines += [f"  - Average score: {first} {average_a:.1f} VP, {second} {average_b:.1f} VP "
                      f"(both scores recorded in {len(scored)} of {len(rows)} games){few_recorded(scored)}",
                      f"  - Average margin: {leader}"]
        else:
            lines.append("  - No games with both scores recorded.")
        return "\n".join(lines) + tests
    return run_analysis(player_a, analyze)


@mcp.tool()
def get_player_strategy(player_identifier: str, include_test_games: bool = False) -> str:
    """Describes a player's strategy per finished game and overall, with wins for each.

    The label is a rough estimate from the cards bought or gained: Big Money when Actions
    are at most 25% of the Actions and Treasures added, Engine when at least 60%, Mixed in
    between. It does not detect rushes or judge how cards combine; use the listed cards to
    say more. Cards gained or trashed because of an opponent (Swindler, Witch, Corsair) are left
    out, since the player did not choose them; trashing to an opponent's Bishop is a choice, so it
    counts. Test games are left out unless include_test_games is true.
    """
    def analyze(cur, player_id):
        cur.execute("""
            SELECT e.game_id, g.is_test, gp.placement = 1 AS won, c.name, c.is_action, c.is_treasure, c.is_attack,
                   COALESCE(SUM(e.quantity) FILTER (WHERE e.action_type IN ('BUY', 'GAIN')), 0) AS added,
                   COALESCE(SUM(e.quantity) FILTER (WHERE e.action_type = 'TRASH'
                                                   AND e.from_zone IS DISTINCT FROM 'SUPPLY'), 0) AS trashed
            FROM gameevents e
            JOIN games g ON g.game_id = e.game_id AND g.winning_score IS NOT NULL
            JOIN gameplayers gp ON gp.game_id = e.game_id AND gp.player_id = e.player_id
            JOIN cards c ON c.card_id = e.card_id
            LEFT JOIN cards cause ON cause.card_id = e.cause_card_id
            WHERE e.player_id = %s AND e.action_type IN ('BUY', 'GAIN', 'TRASH')
              AND (e.active_player_id IS NULL OR e.active_player_id = e.player_id OR cause.name = ANY(%s)
                   OR (cause.name, e.action_type) = ('Cutthroat', 'GAIN'))
              AND NOT (e.action_type = 'TRASH' AND cause.name IS NOT DISTINCT FROM 'Corsair')
            GROUP BY e.game_id, g.is_test, g.date_played, gp.placement, c.card_id
            ORDER BY g.date_played, e.game_id, added DESC, c.name;
        """, (player_id, list(OWN_EFFECT_CARDS + OPPONENT_CHOICE_CARDS)))
        games, test_games = {}, set()
        for row in cur.fetchall():
            if row['is_test']:
                test_games.add(row['game_id'])
            if include_test_games or not row['is_test']:
                games.setdefault(row['game_id'], []).append(row)
        tests = describe_test_games(len(test_games), include_test_games)
        if not games:
            return f"No finished games with recorded buys found for {player_id}.{tests}"

        totals, details = {}, []
        for game_id, cards in games.items():
            def added(*columns):
                return sum(card['added'] for card in cards if all(card[column] for column in columns))
            label = classify_strategy(added('is_action'), added('is_treasure'))
            won = bool(cards[0]['won'])
            count, wins = totals.get(label, (0, 0))
            totals[label] = (count + 1, wins + won)
            actions = ", ".join(f"{card['added']} {card['name']}" for card in cards
                                if card['is_action'] and card['added']) or "none"
            details.append(f"  - {game_id}: {label}, {'won' if won else 'lost'}. Added {added('is_action')} Actions "
                           f"({added('is_action', 'is_attack')} Attacks) and {added('is_treasure')} Treasures; trashed "
                           f"{sum(card['trashed'] for card in cards)}. Actions: {actions}")
        few = " Few games, so treat this as tentative." if len(games) < SMALL_SAMPLE else ""
        summary = [f"  - {label}: {count} game{'s' if count != 1 else ''}, won {rate(wins, count)}"
                   for label, (count, wins) in sorted(totals.items(), key=lambda item: (-item[1][0], item[0]))]
        return "\n".join([f"Strategy for {player_id} over {len(games)} finished game(s).{few}", *summary,
                          "By game:", *details]) + tests
    return run_analysis(player_identifier, analyze)

def find_shared_hits(cur, player_id: str, cause_id: str | None, include_test_games: bool) -> tuple[list[dict], set[str]]:
    """Hits by lasting attacks such as Corsair on others without a saved owner, when this player is one of several
    who can have caused them. Totals in the form get_card_effects uses, and the test games with such hits."""
    cur.execute("""
        SELECT e.game_id, e.event_id, e.player_id, e.active_player_id, e.action_type, e.quantity, e.to_zone,
               c.name AS card, cause.name AS cause, cause.rules_text AS kind, g.is_test
        FROM gameevents e JOIN cards c ON c.card_id = e.card_id JOIN cards cause ON cause.card_id = e.cause_card_id
        JOIN games g ON g.game_id = e.game_id
        WHERE cause.name = ANY(%s) AND cause.card_id = COALESCE(%s, cause.card_id) AND e.cause_player_id IS NULL
          AND e.player_id <> %s
          AND EXISTS (SELECT 1 FROM gameevents s WHERE s.game_id = e.game_id AND s.card_id = cause.card_id
                        AND s.player_id = %s AND s.action_type IN ('PLAY', 'STAY_IN_PLAY'))
        ORDER BY cause.name, e.action_type, c.name, e.event_id;
    """, (list(LASTING_ATTACKS), cause_id, player_id, player_id))
    games = {}
    for row in cur.fetchall():
        if is_lasting_hit(row['cause'], row['action_type'], row['card'], row['to_zone'], row['player_id'] == row['active_player_id']):
            games.setdefault(row['game_id'], []).append(row)
    totals, test_games = {}, set()
    for game_id, hits in games.items():
        possible = find_attack_owners(cur, game_id, [hit['event_id'] for hit in hits])[0]
        for hit in hits:
            owners = [owner for owner, _ in possible[hit['event_id']]]
            if len(owners) > 1 and player_id in owners:
                if hit['is_test']:
                    test_games.add(game_id)
                    if not include_test_games:
                        continue
                total = totals.setdefault((hit['cause'], hit['kind'], hit['action_type'], hit['card']), [0, set()])
                total[0] += hit['quantity']
                total[1].add(game_id)
    return [{'cause': cause, 'cause_kind': kind, 'side': "opponents, from this or another player's copy", 'action_type': action,
             'name': card, 'total': total, 'games': len(played)}
            for (cause, kind, action, card), (total, played) in totals.items()], test_games


@mcp.tool()
def get_card_effects(player_identifier: str, cause: str | None = None, include_test_games: bool = False) -> str:
    """Counts what a player's cards caused, e.g. Curses given out by their Witch.

    Covers events with a recorded cause on this player's own turns, in finished and
    unfinished games, split by whether they happened to the player or to opponents. Cards
    that only affect their owner, such as Moat, Monkey and Search, are also counted on other
    players' turns. Events, Traits and Prophecies are listed too, marked as such; a Trait or Prophecy
    belongs to no one, so it is counted for the player it happened to. Corsair, Blockade,
    Frigate, Haunted Woods and Swamp Hag hurt players on their own turns. Those count for the card's owner, and are also shown for
    the player who was hurt, as from the owner's copy. If the owner was not recorded, they are shown only
    for the player who was hurt, as "from an opponent's copy"; do not guess whose it was. Set
    cause to one card's name to see only that card. The cause is optional when recording,
    so these are minimum counts: say so, and never treat a missing cause as "it never happened".
    Victory tokens (VP_TOKEN) count for the card that gave them, even without a cause.
    When several players had the same one of these in play, the hit is listed for each
    of them as "from this or another player's copy", so do not add those lines up across players.
    For Masquerade, each passed card is counted twice: as PASS for the giver and RECEIVE for the
    player who got it. Opponents also pass to each other, so an opponent's RECEIVE is not always
    a card this player gave away; get_turn_log shows who passed what.
    Test games are left out unless include_test_games is true.
    """
    def analyze(cur, player_id):
        cause_id = resolve_card_id(cur, cause) if cause else None
        source = f"""
            FROM gameevents e  -- the card of a VP_TOKEN event is what gave the tokens
            JOIN cards cause ON cause.card_id = COALESCE(e.cause_card_id, CASE WHEN e.action_type = 'VP_TOKEN' THEN e.card_id END)
            JOIN games g ON g.game_id = e.game_id
            JOIN cards c ON c.card_id = e.card_id
            LEFT JOIN players owner ON owner.player_id = e.cause_player_id
            WHERE (CASE WHEN {OWN_EFFECT_SQL}
                        THEN e.player_id ELSE e.active_player_id END = %s OR e.cause_player_id = %s)
              AND cause.card_id = COALESCE(%s, cause.card_id)
        """
        source_params = (list(OWN_EFFECT_CARDS), player_id, player_id, cause_id)
        cur.execute(f"SELECT DISTINCT e.game_id {source} AND g.is_test;", source_params)
        test_games = {row[0] for row in cur.fetchall()}
        cur.execute(f"""
            SELECT cause.name AS cause, cause.rules_text AS cause_kind,
                   CASE WHEN e.cause_player_id = %s THEN 'opponents'
                        WHEN (cause.name = 'Corsair' AND e.action_type = 'TRASH' AND e.player_id = e.active_player_id)
                          OR (cause.name = 'Haunted Woods' AND e.action_type = 'TOPDECK' AND e.player_id = e.active_player_id)
                          OR (cause.name IN ('Blockade', 'Swamp Hag') AND e.action_type = 'GAIN' AND c.name = 'Curse'
                              AND e.player_id = e.active_player_id AND e.to_zone IS DISTINCT FROM 'SET_ASIDE')
                          OR (cause.name = 'Frigate' AND e.action_type = 'DISCARD')
                        THEN 'self, from ' || COALESCE(owner.first_name, 'an opponent') || '''s copy'
                        WHEN e.player_id = %s THEN 'self' ELSE 'opponents' END AS side,
                   e.action_type, c.name,
                   SUM(e.quantity) AS total, COUNT(DISTINCT e.game_id) AS games
            {source} AND (%s OR NOT g.is_test)
            GROUP BY cause.name, cause.rules_text, side, e.action_type, c.name
            ORDER BY cause.name, side DESC, total DESC, e.action_type, c.name;
        """, (player_id, player_id, *source_params, include_test_games))
        rows = cur.fetchall()
        shared_hits, shared_test_games = find_shared_hits(cur, player_id, cause_id, include_test_games)
        tests = describe_test_games(len(test_games | shared_test_games), include_test_games)
        for shared in shared_hits:
            place = max((i + 1 for i, row in enumerate(rows) if row['cause'] == shared['cause']), default=len(rows))
            rows.insert(place, shared)
        if not rows:
            return f"No events with a recorded cause found for {player_id}{f' and {cause}' if cause else ''}.{tests}"
        lines = [f"Recorded effects of {player_id}'s cards. Causes are optional, so these are "
                 "minimum counts."]
        current = None
        for row in rows:
            if row['cause'] != current:
                current = row['cause']
                kind = f" ({row['cause_kind']})" if row['cause_kind'] in LANDSCAPES else ""
                lines.append(f"{current}{kind}:")
            lines.append(f"  - {row['side']}: {row['action_type']} {row['total']}x {row['name']}"
                         f" in {row['games']} game{'s' if row['games'] != 1 else ''}")
        return "\n".join(lines) + tests
    return run_analysis(player_identifier, analyze)


@mcp.tool()
def get_repeated_cards(player_identifier: str | None = None, include_test_games: bool = False) -> str:
    """Counts how often players doubled or tripled a card, e.g. Smithy with King's Court.

    Covers one player, or every player if player_identifier is omitted, in finished and
    unfinished games. Counts Throne Room, King's Court, King's Cache, Tiara, Practice, Flagship
    and Daimyo. A card played three times by King's Court counts once, as tripled. When one of these cards
    repeats another, each is counted: King's Court on King's Court on three Monuments is one
    King's Court and three Monuments tripled. Only plays recorded with their cause can be
    counted, so these are minimum counts: say so. Test games are left out unless
    include_test_games is true.
    """
    def analyze(cur, player_id):
        source = """
            FROM gameevents e JOIN cards cause ON cause.card_id = e.cause_card_id
            JOIN games g ON g.game_id = e.game_id
            JOIN unnest(%s, %s) AS r(name, plays) ON r.name = cause.name
            JOIN cards c ON c.card_id = e.card_id
            WHERE e.action_type = 'PLAY' AND e.player_id = COALESCE(%s, e.player_id)
              AND (r.plays > 1 OR e.from_zone IS DISTINCT FROM 'HAND')
        """
        source_params = (list(REPEAT_CARDS), list(REPEAT_CARDS.values()), player_id)
        cur.execute(f"SELECT COUNT(DISTINCT e.game_id) {source} AND g.is_test;", source_params)
        tests = describe_test_games(cur.fetchone()[0], include_test_games)
        cur.execute(f"""
            WITH turns AS (
                SELECT e.player_id, e.game_id, cause.name AS cause, r.plays, c.name,
                       CEIL(SUM(e.quantity)::numeric / r.plays)::int AS times
                {source} AND (%s OR NOT g.is_test)
                GROUP BY e.player_id, e.game_id, e.active_player_id, e.turn_number, e.extra_turn,
                         cause.name, r.plays, c.name
            )
            SELECT t.player_id, p.first_name, t.cause, t.plays, t.name, SUM(t.times) AS times,
                   COUNT(DISTINCT t.game_id) AS games
            FROM turns t JOIN players p ON p.player_id = t.player_id
            GROUP BY t.player_id, p.first_name, t.cause, t.plays, t.name
            ORDER BY t.player_id, t.cause, times DESC, t.name;
        """, (*source_params, include_test_games))
        rows = cur.fetchall()
        if not rows:
            return f"No doubled or tripled cards recorded for {player_id or 'any player'}.{tests}"
        lines = ["Doubled and tripled cards. Causes are optional, so these are minimum counts."]
        groups = {}
        for row in rows:
            groups.setdefault((row['player_id'], row['first_name']), {}).setdefault(
                (row['cause'], row['plays']), []).append(row)
        for (row_player, first_name), causes in groups.items():
            lines.append(f"{first_name} ({row_player}):")
            for (cause, plays), cards in causes.items():
                total = sum(card['times'] for card in cards)
                listed = ", ".join(f"{card['name']} {card['times']}x in {card['games']} "
                                   f"game{'s' if card['games'] != 1 else ''}" for card in cards)
                lines.append(f"  - {cause} {'tripled' if plays == 3 else 'doubled'} {total} "
                             f"card{'s' if total != 1 else ''}: {listed}")
        return "\n".join(lines) + tests
    return run_analysis(player_identifier, analyze)


class RecordedEvent(BaseModel):
    """A reported event, not a rules-validated move."""
    action_type: str = Field(min_length=1, description=f"One of: {', '.join(ACTION_TYPES)}")
    card_identifier: str = Field(min_length=1)
    quantity: int = Field(gt=0)
    from_zone: str | None = Field(default=None, description=(
        f"Where the card came from, one of: {', '.join(FROM_ZONES)}. Only if the user said so or it is clear."))
    to_zone: str | None = Field(default=None, description=(
        f"Where the card ended up, one of: {', '.join(TO_ZONES)}. Only when it is unusual, e.g. gained to HAND."))
    cause: str | None = Field(default=None, description=(
        "The card, Event, Trait or Prophecy that caused this, e.g. Witch for a Curse gained. Only if known."))
    cause_player: str | None = Field(default=None, description=(
        f"Whose {LASTING_ATTACK_NAMES} it was, when an opponent's hurt this player later. Only if the user said "
        "so; it is filled in when the log shows whose it was. Leave out for every other card."))
    token: str | None = Field(default=None, description=(
        f"Only for TOKEN: one of {', '.join(TOKENS)}. Needed for Teacher; otherwise it follows from the cause."))


# Turns that gave the player an extra turn for which no event was recorded. Everything in play was discarded in it,
# or STAY_IN_PLAY would have been recorded. An extra turn with an empty hand can leave nothing to record, and one
# where nothing was played can leave only its starting hand.
UNRECORDED_EXTRA_TURNS = f"""
    SELECT DISTINCT given.turn_number, given.player_id
    FROM gameevents given JOIN cards c ON c.card_id = given.card_id
    WHERE given.game_id = %(game)s AND given.extra_turn = 0 AND given.player_id = given.active_player_id
      AND (c.name, given.action_type) IN {EXTRA_TURN_GIVERS}
      AND NOT EXISTS (SELECT 1 FROM gameevents x WHERE x.game_id = given.game_id AND x.extra_turn > 0
                        AND x.turn_number = given.turn_number AND x.active_player_id = given.player_id)
"""


def drop_finished_repeaters(stayed: dict[str, int], left: dict[str, int], plays: list[tuple]) -> dict[str, int]:
    """Removes from left the Throne Rooms and similar cards that were only in play because of a card that has gone.

    stayed and left count the cards in play at the end of the owner's turn and now. plays are the owner's
    (name, quantity, from_zone, cause) plays of those cards, newest first. A card whose cause was not
    recorded cannot be linked, so its Throne Room stays listed.
    """
    links = {}  # card -> the repeating card that played it -> how many of the copies in play
    for card, copies in stayed.items():
        found, links[card] = 0, {}
        for name, quantity, from_zone, cause in plays:
            if name != card:
                continue
            if found >= copies:
                break
            if cause in REPLAY_ONLY:  # these only cause the second play of a copy
                links[card][cause] = links[card].get(cause, 0) + quantity
                continue
            # Without a zone, the first play and the repeats look the same, so share them out.
            quantity = 0 if from_zone == "IN_PLAY" else quantity if from_zone or cause not in REPEAT_CARDS else \
                quantity / REPEAT_CARDS[cause]
            quantity = min(quantity, copies - found)
            found += quantity
            if cause in stayed and cause in REPEAT_CARDS:
                links[card][cause] = links[card].get(cause, 0) + quantity
    left = dict(left)
    gone = [card for card in stayed if not left.get(card) and card not in REPEAT_CARDS]
    linked = any(links[card] for card in gone)
    for card in gone:  # grows as repeating cards go, for a Throne Room on a Throne Room
        for repeater, count in links[card].items():
            if left.get(repeater):
                left[repeater] = max(0, left[repeater] - round(count))
                if not left[repeater]:
                    gone.append(repeater)
    if linked and not any(links[card] for card in stayed if left.get(card) and card not in REPEAT_CARDS):
        # Nothing they played is left. A Flagship can still be waiting for its card.
        left = {card: count for card, count in left.items() if card not in REPEAT_CARDS or card == "Flagship"}
    return {card: count for card, count in left.items() if count}


def count_cards_left_in_play(cur, game_id: str, player_id: str, turn_number: int, extra_turn: int) -> dict[str, int]:
    """e.g. {"Wharf": 1}: cards recorded as STAY_IN_PLAY since the start of this player's previous turn.

    Never looks back further than the turn before, so gaps in the log do not show stale cards. Leaves out
    cards that left play on another player's turn: a trashed Search or Cage, Cutthroats once they gave Loot, and
    Secluded Shrines once their owner gained a Treasure, whether or not anything was trashed. Also leaves out
    a Throne Room or similar card once what it played has left play, and everything from before an extra turn for which nothing
    was recorded.
    """
    cur.execute(f"""
        WITH events AS (
            SELECT e.*, (e.turn_number, gp.seat_order, e.extra_turn) AS position
            FROM gameevents e JOIN gameplayers gp ON gp.game_id = e.game_id AND gp.player_id = e.active_player_id
            WHERE e.game_id = %(game)s AND gp.seat_order IS NOT NULL
              AND (e.turn_number, gp.seat_order, e.extra_turn) <
                  (%(turn)s, (SELECT seat_order FROM gameplayers WHERE game_id = %(game)s AND player_id = %(player)s), %(extra)s)
        ), recent AS (
            SELECT e.*, c.name, cause.name AS cause,
                   -- Charlatan makes Curses Treasures for the whole game.
                   c.is_treasure OR (c.name = 'Curse' AND EXISTS (
                       SELECT 1 FROM gamekingdomcards k JOIN cards kc ON kc.card_id = k.card_id
                       WHERE k.game_id = %(game)s AND kc.name = 'Charlatan')) AS is_a_treasure
            FROM events e JOIN cards c ON c.card_id = e.card_id
            LEFT JOIN cards cause ON cause.card_id = e.cause_card_id
            WHERE e.player_id = %(player)s
              AND e.position >= (%(turn)s - 1, (SELECT seat_order FROM gameplayers
                                                WHERE game_id = %(game)s AND player_id = %(player)s), 0)
              AND e.position >= COALESCE((SELECT position FROM events WHERE active_player_id = %(player)s
                                          ORDER BY position DESC LIMIT 1), e.position)
              AND NOT (e.active_player_id = %(player)s
                       AND (e.turn_number, e.player_id) IN ({UNRECORDED_EXTRA_TURNS}))
        ), stayed AS (
            SELECT r.name, SUM(r.quantity) AS stayed, SUM(r.quantity) - COALESCE((
                SELECT SUM(gone.quantity) FROM recent gone WHERE gone.name = r.name AND gone.active_player_id <> %(player)s
                  AND gone.from_zone = 'IN_PLAY' AND gone.action_type <> 'PLAY'), 0) AS quantity
            FROM recent r WHERE r.action_type = 'STAY_IN_PLAY' GROUP BY r.name
        )
        SELECT name, stayed, CASE
            WHEN name = 'Cutthroat' AND EXISTS (
                SELECT 1 FROM recent WHERE action_type = 'GAIN' AND cause = 'Cutthroat' AND active_player_id <> %(player)s) THEN 0
            WHEN name = 'Secluded Shrine' AND EXISTS (
                SELECT 1 FROM recent WHERE action_type = 'GAIN' AND is_a_treasure AND active_player_id <> %(player)s) THEN 0
            ELSE GREATEST(quantity, 0) END
        FROM stayed ORDER BY name;
    """, {'game': game_id, 'turn': turn_number, 'player': player_id, 'extra': extra_turn})
    rows = cur.fetchall()
    stayed = {name: int(count) for name, count, _ in rows}
    left = {name: int(count) for name, _, count in rows if count}
    if len(left) < len(stayed) and any(name in REPEAT_CARDS for name in left):
        cur.execute("""
            SELECT c.name, e.quantity, e.from_zone, cause.name
            FROM gameevents e JOIN cards c ON c.card_id = e.card_id LEFT JOIN cards cause ON cause.card_id = e.cause_card_id
            WHERE e.game_id = %s AND e.player_id = %s AND e.active_player_id = %s AND e.action_type = 'PLAY'
              AND (e.turn_number, e.extra_turn) < (%s, %s) AND c.name = ANY(%s)
            ORDER BY e.turn_number DESC, e.extra_turn DESC, e.event_id DESC;
        """, (game_id, player_id, player_id, turn_number, extra_turn, list(stayed)))
        left = drop_finished_repeaters(stayed, left, cur.fetchall())
    return left

def find_cards_left_in_play(cur, game_id: str, player_id: str, turn_number: int, extra_turn: int) -> str:
    """The same as text, e.g. "1x Wharf"."""
    left = count_cards_left_in_play(cur, game_id, player_id, turn_number, extra_turn)
    return ", ".join(f"{count}x {name}" for name, count in left.items())


@mcp.tool()
def get_turn_log(game_id: str, turn_number: int) -> str:
    """Retrieves a turn's events in the order they were recorded (by event_id).

    This is the recording order, which matches play order only if events were
    logged as they happened. Corrections added later appear after earlier events.
    The number in brackets is the event_id, which remove_game_event accepts.
    """
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT e.event_id, e.player_id, e.active_player_id, e.extra_turn, e.action_type, e.quantity,
                       COALESCE(c.name, e.card_id) AS card_name, e.from_zone, e.to_zone,
                       cause.name AS cause_name, owner.first_name AS owner_name, e.token
                FROM gameevents e LEFT JOIN cards c ON c.card_id = e.card_id
                LEFT JOIN cards cause ON cause.card_id = e.cause_card_id
                LEFT JOIN players owner ON owner.player_id = e.cause_player_id
                WHERE e.game_id = %s AND e.turn_number = %s ORDER BY e.event_id;
            """, (game_id, turn_number))
            rows = cur.fetchall()
            blank = [row['event_id'] for row in rows if row['cause_name'] in LASTING_ATTACKS and not row['owner_name']
                     and is_lasting_hit(row['cause_name'], row['action_type'], row['card_name'], row['to_zone'],
                                        row['player_id'] == row['active_player_id'])]
            possible = find_attack_owners(cur, game_id, blank)[0] if blank else {}
            shared = {event_id: "'s or ".join(name for _, name in owners) for event_id, owners in possible.items()
                      if len(owners) > 1}
            empty = find_empty_turns(cur, game_id, turn_number)
            empty_extra = find_empty_extra_turns(cur, game_id, turn_number)
            cur.execute("SELECT player_id, first_name FROM players WHERE player_id = ANY(%s);",
                        (list({row[key] for row in rows for key in ('player_id', 'active_player_id')}.union(empty, empty_extra) - {None}),))
            names = {player_id: f"{first_name} ({player_id})" for player_id, first_name in cur.fetchall()}
            left_in_play = {turn: find_cards_left_in_play(cur, game_id, turn[0], turn_number, turn[1])
                            for turn in {(row['active_player_id'], row['extra_turn']) for row in rows} if turn[0]}
    finally:
        conn.close()

    if not rows:
        return f"No events found for {game_id} on Turn {turn_number}."
        
    log_output = f"--- Activity for {game_id}, Turn {turn_number} ---\n"
    log_output += "Recorded order (later corrections appear last).\n"
    current = None
    shown = set()
    for row in rows:
        turn = (row['active_player_id'], row['extra_turn'])
        if turn not in shown:
            shown.add(turn)
            if left_in_play.get(turn):
                player = names.get(turn[0], turn[0])
                log_output += (f"\nStill in play from before {player}, "
                               f"{describe_turn(turn_number, player, player, turn[1])}: {left_in_play[turn]}\n")
        context = (row['player_id'], row['active_player_id'], row['extra_turn'])
        if context != current:
            current = context
            player, active = (names.get(player_id, player_id) for player_id in context[:2])
            log_output += f"\nPlayer {player}, {describe_turn(turn_number, player, active, row['extra_turn'])}:\n"
        origin = describe_origin(row['from_zone'], row['to_zone'], row['cause_name'],
                                 row['owner_name'] or shared.get(row['event_id']))
        what = f"{row['quantity']}x {row['card_name'] or 'Nothing'}"
        if row['token']:
            what = TOKENS[row['token']] + ("" if row['token'] in PLAYER_TOKENS else f" on {row['card_name']}")
        log_output += (f"  - {row['action_type']}: {what}{origin} "
                       f"[{row['event_id']}]\n")
    for kind, players in (("turn", empty), ("extra turn (from Journey, Mission or Outpost)", empty_extra)):
        if players:
            log_output += (f"\nNothing recorded for the {kind} of {', '.join(names.get(player, player) for player in players)}: "
                           "either they had no cards in hand, or the turn was not logged.\n")
    return log_output

# ==========================================
# WRITE TOOLS (Data Entry & Setup)
# ==========================================

def infer_treasures(cur, available: dict[str, int], played_actions: dict[str, int],
                    bought: dict[str, int]) -> dict[str, int]:
    """Guesses the fewest Treasures that pay for the buys. All keys are card IDs; available has only Treasures.

    Considers every available Treasure worth a fixed amount, highest first. Treasures with
    a variable value, such as Bank, have plus_coin 0 and are never guessed. Curses are only
    available here in games with Charlatan, which makes them Treasures worth 1.
    """
    def card_value(card_id, column):
        cur.execute(f"SELECT {column} FROM cards WHERE card_id = %s;", (card_id,))
        row = cur.fetchone()
        return (row[0] or 0) if row else 0

    needed = sum(card_value(card_id, 'cost_coin') * qty for card_id, qty in bought.items() if qty > 0)
    needed -= sum(card_value(card_id, 'plus_coin') * qty for card_id, qty in played_actions.items() if qty > 0)

    cur.execute("""
        SELECT card_id, CASE WHEN name = 'Curse' THEN 1 ELSE plus_coin END AS value FROM cards
        WHERE card_id = ANY(%s) AND (plus_coin > 0 OR name = 'Curse') ORDER BY value DESC, card_id;
    """, (list(available),))
    used = {}
    for card_id, value in cur.fetchall():
        if needed <= 0:
            break
        quantity = min(available.get(card_id, 0), (needed + value - 1) // value)
        if quantity > 0:
            used[card_id] = quantity
            needed -= quantity * value
    return used


def describe_hidden_leftovers(cur, held: dict[str, int], played: dict[str, int]) -> str:
    """Names Actions that may be missing from CLEANUP because a Throne Room or similar card played one copy again.

    held is the hand plus the cards drawn. Totals do not say whether two plays were one copy or two.
    """
    cur.execute("SELECT card_id, name FROM cards WHERE name = ANY(%s) AND card_id = ANY(%s);",
                (list(REPEAT_CARDS), [card_id for card_id, quantity in played.items() if quantity]))
    repeaters = dict(cur.fetchall())
    if not repeaters:
        return ""
    times = max(max(REPEAT_CARDS[name], 2) for name in repeaters.values())
    hidden = [card_id for card_id, quantity in played.items()
              if card_id not in repeaters and quantity >= times and held.get(card_id, 0) > -(-quantity // times)]
    if not hidden:
        return ""
    cur.execute("SELECT name FROM cards WHERE card_id = ANY(%s) ORDER BY name;", (hidden,))
    return (f" NOTE: {' and '.join(row[0] for row in cur.fetchall())} may have been left in hand without a CLEANUP, since "
            f"each play was counted as a separate copy and {' and '.join(sorted(repeaters.values()))} can play one copy "
            "again. Ask the user; if a copy was left, add its CLEANUP with log_game_event.")


@mcp.tool()
def log_complete_turn(game_id: str, player_identifier: str, turn_number: int, 
                      starting_hand: dict[str, int], played_cards: dict[str, int], 
                      buys: dict[str, int], mid_turn_draws: list[str] = None,
                      auto_cleanup: bool = True, correction: bool = False,
                      extra_turn: int = 0) -> str:
    """
    Orchestrates logging an entire active turn sequence for a player.
    Logs starting hand, explicit plays, intermediate card DRAWS from actions, buys, 
    and automatically calculates unplayed cards as CLEANUP events.
    
    Include every Treasure played in played_cards, e.g. {"Smithy": 1, "Copper": 3}; they
    are recorded exactly as given, even beyond the cost of the buys. If a Treasure was
    held but not played, or none were played, say so with a zero, e.g. {"Copper": 0}.
    Only when played_cards names no Treasure at all are Treasure plays inferred from the
    cost of the buys; that can undercount, and the result says when it happened. With Charlatan in
    the recorded Kingdom, Curses are Treasures too.

    Groups inserts: Action PLAYS -> DRAWs -> Treasure PLAYS -> BUYS -> CLEANUP.
    Set auto_cleanup=False for turns with trash/discard effects, then record actual
    CLEANUP and other events explicitly with log_game_event. This records reports;
    it does not validate Dominion rules. Finished games are refused unless the user is
    correcting one, in which case set correction=True. For an extra turn (e.g. from
    Outpost) keep the same turn_number and set extra_turn=1, or 2 for a second one.
    If a Shadow card (Alley, Fishmonger, Ninja, Ronin, Tanuki) was played from the deck, use
    log_ordered_events instead, since this tool takes played cards out of the hand. Use it too for a turn with
    Reserve cards, exchanges or tokens from Adventures.
    """
    conn = get_db_connection()
    cur = conn.cursor()
    
    try:
        check_quantities("Starting hand", starting_hand)
        check_quantities("Played", played_cards)
        check_quantities("Buy", buys)
        check_extra_turn(extra_turn)
        actual_player_id = check_turn(cur, game_id, player_identifier, turn_number, correction)
        
        # Key everything by card ID so names, casing and IDs can be mixed freely.
        def by_card_id(cards):
            totals = {}
            for card_name, quantity in cards.items():
                card_id = resolve_card_id(cur, card_name)
                totals[card_id] = totals.get(card_id, 0) + quantity
            return totals

        hand = by_card_id(starting_hand)
        played = by_card_id(played_cards)
        bought = by_card_id(buys)
        draws = [resolve_card_id(cur, card_name) for card_name in mid_turn_draws or []]
        check_platinum_colony(cur, game_id, [*draws, *(card_id for cards in (hand, played, bought)
                                                       for card_id, quantity in cards.items() if quantity)])

        def log_event(action, card_id, quantity):
            cur.execute("""
                INSERT INTO gameevents (game_id, player_id, turn_number, action_type, card_id, quantity,
                                        active_player_id, extra_turn)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
            """, (game_id, actual_player_id, turn_number, action, card_id, quantity, actual_player_id, extra_turn))

        # 1. Log the starting hand state
        for card_id, quantity in hand.items():
            if quantity == 0:
                continue
            cur.execute("""
                INSERT INTO turnstartinghands (game_id, player_id, turn_number, card_id, quantity, extra_turn)
                VALUES (%s, %s, %s, %s, %s, %s);
            """, (game_id, actual_player_id, turn_number, card_id, quantity, extra_turn))

        cur.execute("""
            SELECT c.card_id FROM cards c WHERE c.card_id = ANY(%s)
              AND (c.is_treasure OR (c.name = 'Curse' AND EXISTS (  -- Charlatan makes Curses Treasures for the whole game
                  SELECT 1 FROM gamekingdomcards k JOIN cards kc ON kc.card_id = k.card_id
                  WHERE k.game_id = %s AND kc.name = 'Charlatan')));
        """, (list({*hand, *draws, *played}), game_id))
        treasure_ids = {row[0] for row in cur.fetchall()}
        played_treasures = {k: v for k, v in played.items() if k in treasure_ids}
        played_actions = {k: v for k, v in played.items() if k not in treasure_ids}

        # 2. FIRST: Log explicit action card plays
        for card_id, quantity in played_actions.items():
            if quantity > 0:
                log_event('PLAY', card_id, quantity)

        # 3. SECOND: Log mid-turn DRAWS right after actions, tracking them as in hand
        leftovers = hand.copy()
        for card_id in draws:
            log_event('DRAW', card_id, 1)
            leftovers[card_id] = leftovers.get(card_id, 0) + 1
        hidden = describe_hidden_leftovers(cur, leftovers, played_actions) if auto_cleanup and played_actions else ""
        for card_id, quantity in played_actions.items():
            if card_id in leftovers:
                leftovers[card_id] -= quantity

        # 4. THIRD: Log Treasures as reported, inferring them only if none were named
        inferred = not played_treasures and any(leftovers.get(card_id, 0) > 0 for card_id in treasure_ids)
        if inferred:
            available = {card_id: quantity for card_id, quantity in leftovers.items() if card_id in treasure_ids}
            played_treasures = infer_treasures(cur, available, played_actions, bought)
        for card_id, quantity in played_treasures.items():
            if quantity > 0:
                log_event('PLAY', card_id, quantity)
                if card_id in leftovers:
                    leftovers[card_id] -= quantity

        # 5. FOURTH: Log purchases (BUY)
        for card_id, quantity in bought.items():
            if quantity > 0:
                log_event('BUY', card_id, quantity)

        # 6. FIFTH: Explicitly log whatever remains untouched as CLEANUP
        if auto_cleanup:
            for card_id, quantity in leftovers.items():
                if quantity > 0:
                    log_event('CLEANUP', card_id, quantity)

        sun_tokens = describe_sun_tokens(cur, game_id, played_actions) if played_actions else ""
        conn.commit()
        if not draws and not any(quantity for cards in (hand, played, bought) for quantity in cards.values()):
            return (f"Successfully checked {describe_turn(turn_number, actual_player_id, None, extra_turn)}: "
                    f"{describe_empty_hand(actual_player_id, extra_turn)}")
        warning = (" WARNING: no Treasures were listed, so Treasure plays were inferred from the "
                   "cost of the buys and may be too low. Confirm with the user.") if inferred else ""
        return f"Successfully logged full {describe_turn(turn_number, actual_player_id, None, extra_turn)} for {actual_player_id}.{warning}{hidden}{sun_tokens}"
        
    except Exception as e:
        conn.rollback()
        return f"Failed to log complete turn: {e}"
    finally:
        cur.close()
        conn.close()

@mcp.tool()
def log_game_event(game_id: str, player_identifier: str, turn_number: int, action_type: str,
                   card_identifier: str, quantity: int, repeat: bool = False,
                   correction: bool = False, active_player: str | None = None,
                   extra_turn: int = 0, from_zone: str | None = None, cause: str | None = None,
                   to_zone: str | None = None, cause_player: str | None = None,
                   token: str | None = None) -> str:
    """Logs an individual discrete game action (e.g. out-of-turn DISCARD events).

    action_type is one of PLAY, DRAW, BUY, GAIN, TRASH, DISCARD, REVEAL, CLEANUP,
    TOPDECK, SET_ASIDE, RETURN, STAY_IN_PLAY, CALL (a Reserve card), TOKEN (see
    log_ordered_events) or VP_TOKEN (quantity is the tokens, card is the source). An event identical to the one just recorded is
    refused as a likely resend; set repeat=True only if it really happened again.
    Finished games are refused; set correction=True only if the user is correcting one.

    player_identifier is who the event happened to. When it happened on someone else's
    turn (a Curse from their Witch, a discard to their Militia), set active_player to the
    player whose turn it was, and use that turn's turn_number and extra_turn. Omit it for
    a player's own turn. extra_turn is 0 normally, 1 for an extra turn taken after it.

    from_zone is where the card came from (HAND, DECK, DISCARD, IN_PLAY, SUPPLY, NON_SUPPLY,
    TRASH or SET_ASIDE) and cause is the card that made it happen, e.g. a Curse gained from
    SUPPLY because of Witch. Both are optional: give them only if the user said so or it is
    clear, and do not ask for them. A card replayed by Throne Room comes from IN_PLAY. Loot
    comes from NON_SUPPLY. TRASH from SUPPLY means the player never gained the card (Lurker);
    if it was gained and then trashed (Watchtower), record GAIN, then TRASH from DISCARD.
    The cause can be a card played on an earlier turn or by another player.

    to_zone is where the card ended up (HAND, DECK_TOP, DECK_BOTTOM, DISCARD, IN_PLAY or
    SET_ASIDE). Give it only when that is unusual and known, e.g. a card gained to HAND
    because of Artisan. For a card put on the bottom of the deck, record TOPDECK to DECK_BOTTOM.

    cause_player is only for Corsair, Blockade, Frigate, Haunted Woods and Swamp Hag, which hurt players on their own turns: whose card
    it was. Give it if the user said so; if only one opponent has one in play, it is filled in.
    """
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        action, zone = normalize_action(action_type), normalize_zone(from_zone)
        refuse_one_sided_pass([action], correction)
        refuse_unpaired_exchange([(action, quantity)], correction)
        destination = normalize_zone(to_zone, "to_zone")
        check_quantities("Event", {card_identifier: quantity}, minimum=1)
        check_extra_turn(extra_turn)
        player_id = check_turn(cur, game_id, player_identifier, turn_number, correction)
        active_id = check_turn(cur, game_id, active_player, turn_number, correction) if active_player else player_id
        card_id = resolve_card_id(cur, card_identifier)
        check_platinum_colony(cur, game_id, [card_id])
        cause_id = resolve_card_id(cur, cause) if cause else None
        owner_id = check_turn(cur, game_id, cause_player, turn_number, correction) if cause_player else None
        events, hits = check_attack_owners(cur, game_id, player_id, active_id, turn_number,
                                           [(action, card_id, quantity, zone, cause_id, destination, owner_id,
                                             find_token(cur, action, card_id, cause_id, token))])
        insert_events(cur, game_id, player_id, turn_number, events, repeat, active_id, extra_turn)
        owners = fill_attack_owners(cur, game_id, player_id, active_id, turn_number, extra_turn, hits)
        sun_tokens = describe_sun_tokens(cur, game_id, {card_id: quantity}) if action == "PLAY" else ""
        mat = describe_mat_problem(cur, game_id, player_id) if action == "CALL" else ""
        conn.commit()
        return (f"Successfully logged {action} for {player_id}, "
                f"{describe_turn(turn_number, player_id, active_id, extra_turn)}.{owners}{sun_tokens}{mat}")
    except Exception as e:
        conn.rollback()
        return f"Failed to log event: {e}"
    finally:
        cur.close()
        conn.close()

@mcp.tool()
def log_ordered_events(game_id: str, player_identifier: str, turn_number: int,
                       events: list[RecordedEvent], repeat: bool = False,
                       correction: bool = False, active_player: str | None = None,
                       extra_turn: int = 0) -> str:
    """Appends reported events in exactly the supplied order, atomically.

    Use for interleaved PLAY/DRAW sequences, treasures, BUY, TRASH, REVEAL and
    CLEANUP. No treasure or cleanup inference and no game-rule checking. Do not
    also submit the same events through log_complete_turn. Appends to existing events; cannot insert before earlier events.
    A batch identical to the turn's latest events is refused as a likely resend; set
    repeat=True only if it really happened again. Finished games are refused; set
    correction=True only if the user is correcting one. Starting hands are logged separately.

    player_identifier is who the event happened to. When it happened on someone else's
    turn (a Curse from their Witch, a discard to their Militia), set active_player to the
    player whose turn it was, and use that turn's turn_number and extra_turn. Omit it for
    a player's own turn. extra_turn is 0 normally, 1 for an extra turn taken after it.

    Each event can also have from_zone, to_zone and cause. All are optional: give them only if the
    user said so or it is clear, and do not ask for them. For Throne Room on Smithy, record
    PLAY Smithy from HAND and later PLAY Smithy from IN_PLAY, both with cause Throne Room.
    King's Court is the same with two plays from IN_PLAY; Tiara and Practice are like Throne Room.
    When Flagship or Daimyo repeats a card, only the second play has it as the cause.
    Split cards that came from different places into separate events. Loot comes from
    NON_SUPPLY. TRASH from SUPPLY means the player never gained the card (Lurker); if it was
    gained and then trashed (Watchtower), record GAIN, then TRASH from DISCARD.
    Give to_zone only when a card ends up somewhere unusual, e.g. GAIN to HAND because of
    Artisan. For a card put on the bottom of the deck, record TOPDECK to DECK_BOTTOM.

    Duration cards: when one is not discarded in Clean-up, record STAY_IN_PLAY for it at the end of
    that turn, and for a Throne Room that played it. Record it again each turn it stays. For a
    Duration played on someone else's turn (Pirate), record it right after the PLAY. Record what it
    does on the later turn with that turn's number and cause set to the Duration, e.g. DRAW because
    of Wharf. The starting hand is the hand before those effects.
    Mats and set-aside cards: record SET_ASIDE with the cause, e.g. Island: SET_ASIDE Island from
    IN_PLAY and Province from HAND, both because of Island; Native Village: SET_ASIDE from DECK. These
    cards still belong to the player and count in final decks. Blockade gains its card: record one GAIN with
    to_zone SET_ASIDE because of Blockade, not a SET_ASIDE. When they go to the hand (Native
    Village, Haven, Blockade), record DRAW from SET_ASIDE.

    An opponent's Corsair, Blockade, Frigate, Haunted Woods or Swamp Hag hurts players on their own turns: record
    TRASH of the Silver or Gold from IN_PLAY because of Corsair, GAIN of the Curse because of Blockade or Swamp Hag,
    DISCARD from HAND because of Frigate, or TOPDECK from HAND because of Haunted Woods. Set cause_player to whose card
    it was if the user said so; if only one opponent has one in play, it is filled in.

    Shadow cards (Alley, Fishmonger, Ninja, Ronin, Tanuki) can be played from the deck: record PLAY from
    DECK, with no DRAW.

    Plunder: Loot is a GAIN from NON_SUPPLY because of the card that gave it. For what a Trait does, the
    cause is the Trait. Cards set aside by Hasty, Patient, Prepare or Deliver go to SET_ASIDE, then PLAY,
    DISCARD or DRAW from SET_ASIDE because of it. Following a Reckless card twice is one PLAY; when it is
    discarded from play, record RETURN from IN_PLAY because of Reckless. For Inherited, record on turn 1 for
    each player a GAIN of the card and a RETURN of the Copper or Estate it replaced, because of Inherited. For Throne Room on one, the first play is from DECK and the second from IN_PLAY.
    Riverboat: on the next turn, record PLAY of the set-aside card from SET_ASIDE, with cause Riverboat.
    Events: record BUY of the Event, then what it did with the Event as the cause. For Foresight, record
    SET_ASIDE from DECK, and DRAW from SET_ASIDE after the CLEANUP. Debt is not recorded.
    Adventures. Reserve cards (Guide, Duplicate, Coin of the Realm and so on): record the PLAY, then SET_ASIDE from
    IN_PLAY with the card itself as the cause, which puts it on the Tavern mat. When it is called, record CALL, then
    what it did with it as the cause. A Copper put on the mat by Miser is SET_ASIDE from HAND because of Miser, and a
    Wine Merchant that leaves the mat is DISCARD from SET_ASIDE because of Wine Merchant. For a card replayed by Royal
    Carriage, only the second play has it as the cause.
    Page and Peasant: an exchange is not a gain. Record RETURN of the old card from IN_PLAY, then EXCHANGE of the new
    one from NON_SUPPLY, both because of the old card, in the same call.
    Tokens: when one is put on a pile, record TOKEN with that pile as the card and Teacher or the Event as the cause; for
    Teacher, say which one with token. What a token on a pile does has the card that put it there as the cause, e.g.
    DRAW because of Pathfinding. When a player takes a -1 Card or -$1 token, record TOKEN for that player with the card
    that did it, e.g. Relic, as both the card and the cause.
    Inheritance: TOKEN with the chosen card because of Inheritance. An Estate played as it is PLAY Estate, then PLAY of that
    card from SET_ASIDE because of Inheritance; only the Estate is discarded or stays in play.
    Hireling and Champion stay in play for good, so record STAY_IN_PLAY every turn. Save: SET_ASIDE from HAND, and DRAW from
    SET_ASIDE after the CLEANUP. Mission gives an extra turn, like Outpost.

    Omens remove Sun tokens (two if the Omen's pile is Reckless); the result says how many are left and when the Prophecy becomes active.
    """
    if not events:
        return "No events supplied; nothing recorded."
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            check_extra_turn(extra_turn)
            actions = [normalize_action(event.action_type) for event in events]
            refuse_one_sided_pass(actions, correction)
            refuse_unpaired_exchange([(action, event.quantity) for action, event in zip(actions, events)], correction)
            zones = [normalize_zone(event.from_zone) for event in events]
            destinations = [normalize_zone(event.to_zone, "to_zone") for event in events]
            player_id = check_turn(cur, game_id, player_identifier, turn_number, correction)
            active_id = check_turn(cur, game_id, active_player, turn_number, correction) if active_player else player_id
            prepared = [(action, resolve_card_id(cur, event.card_identifier), event.quantity, zone,
                         resolve_card_id(cur, event.cause) if event.cause else None, destination,
                         check_turn(cur, game_id, event.cause_player, turn_number, correction) if event.cause_player else None)
                        for action, zone, destination, event in zip(actions, zones, destinations, events)]
            prepared = [(*row, find_token(cur, row[0], row[1], row[4], event.token)) for row, event in zip(prepared, events)]
            check_platinum_colony(cur, game_id, [card_id for _, card_id, *_ in prepared])
            prepared, hits = check_attack_owners(cur, game_id, player_id, active_id, turn_number, prepared)
            insert_events(cur, game_id, player_id, turn_number, prepared, repeat, active_id, extra_turn)
            owners = fill_attack_owners(cur, game_id, player_id, active_id, turn_number, extra_turn, hits)
            plays = {}
            for action, card_id, quantity, *_ in prepared:
                if action == "PLAY":
                    plays[card_id] = plays.get(card_id, 0) + quantity
            sun_tokens = describe_sun_tokens(cur, game_id, plays) if plays else ""
            mat = describe_mat_problem(cur, game_id, player_id) if "CALL" in actions else ""
        conn.commit()
        return (f"Recorded {len(events)} ordered events for {player_id} in {game_id}, "
                f"{describe_turn(turn_number, player_id, active_id, extra_turn)}.{owners}{sun_tokens}{mat}")
    except Exception as e:
        conn.rollback()
        return f"Failed to log ordered events: {e}"
    finally:
        conn.close()


@mcp.tool()
def set_attack_owner(game_id: str, event_id: int, owner: str | None) -> str:
    """Records or corrects whose Corsair, Blockade or other lasting attack hurt a player, for one already recorded event.

    event_id is the number in brackets in get_turn_log. The event must be the TRASH because of
    Corsair, the Curse GAIN because of Blockade or Swamp Hag or the TOPDECK because of Haunted Woods, on the hurt
    player's own turn, or a DISCARD because of Frigate. Use only what the
    user said; owner null clears it. Works for finished games too, and changes nothing else.
    """
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT e.player_id, e.active_player_id, e.action_type, c.name, e.to_zone, cause.name
                FROM gameevents e JOIN cards c ON c.card_id = e.card_id LEFT JOIN cards cause ON cause.card_id = e.cause_card_id
                WHERE e.game_id = %s AND e.event_id = %s FOR UPDATE OF e;
            """, (game_id, event_id))
            row = cur.fetchone()
            if not row:
                raise ValueError(f"Event {event_id} was not found in {game_id}.")
            player_id, active_id, action, card, to_zone, cause = row
            if not is_lasting_hit(cause, action, card, to_zone, player_id == active_id):
                raise ValueError(f"Event {event_id} is {action} {card} for {player_id}, not something an opponent's "
                                 f"{LASTING_ATTACK_NAMES} did.")
            owner_id = resolve_player_id(cur, owner) if owner else None
            if owner_id:
                cur.execute("SELECT 1 FROM gameplayers WHERE game_id = %s AND player_id = %s;", (game_id, owner_id))
                if not cur.fetchone():
                    raise ValueError(f"'{owner}' is not a player in {game_id}.")
                if owner_id == player_id:
                    raise ValueError(f"{player_id} cannot be hurt by their own {cause}.")
            cur.execute("UPDATE gameevents SET cause_player_id = %s WHERE event_id = %s;", (owner_id, event_id))
        conn.commit()
        return (f"Updated {game_id}: {action} {card} for {player_id} was because of {owner_id}'s {cause}." if owner_id
                else f"Updated {game_id}: whose {cause} caused {action} {card} for {player_id} is not recorded.")
    except Exception as e:
        conn.rollback()
        return f"Failed to set the owner: {e}"
    finally:
        conn.close()


def match_passes(seating: list[str], passes: dict[str, str | None]) -> list[tuple[str, str, str]]:
    """Returns (passer, recipient, card) for each pass to the next player who has cards in hand."""
    passers = [player_id for player_id in seating if passes[player_id] is not None]
    if len(passers) < 2:
        return []  # The only player with cards has nobody to pass to.
    return [(player_id, passers[(place + 1) % len(passers)], passes[player_id]) for place, player_id in enumerate(passers)]


@mcp.tool()
def log_masquerade(game_id: str, active_player: str, turn_number: int, passes: dict[str, str | None],
                   repeat: bool = False, correction: bool = False, extra_turn: int = 0) -> str:
    """Records the passing step of Masquerade: everyone passes a card to their left at once.

    active_player is who played Masquerade. passes gives the card each player passed, for
    every player in the game, e.g. {"Chris": "Estate", "Mom": "Curse", "Dad": null}. Use null only
    for a player with no cards in hand; they are skipped, and neither pass nor receive. If a
    passed card is unknown, ask. Who receives each card is worked out from the seating order.

    This records only the passing. Record the rest with log_ordered_events, in this order: PLAY
    Masquerade and the 2 cards drawn, then this tool, then TRASH from HAND if the active player
    trashed a card. Passed cards are not gained, so never log them as GAIN or TRASH.

    A result identical to the latest events is refused as a likely resend; set repeat=True only if
    it really happened again. Set correction=True only if the user is correcting a finished game.
    """
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            check_extra_turn(extra_turn)
            active_id = check_turn(cur, game_id, active_player, turn_number, correction)
            cards = {}
            for player, card in passes.items():
                player_id = resolve_player_id(cur, player)
                if player_id in cards:
                    raise ValueError(f"Multiple identifiers refer to {player_id}.")
                cards[player_id] = resolve_card_id(cur, card) if card is not None else None
            cur.execute("SELECT player_id, seat_order FROM gameplayers WHERE game_id = %s ORDER BY seat_order;", (game_id,))
            seats = cur.fetchall()
            seating = [row[0] for row in seats]
            if set(cards) != set(seating):
                raise ValueError(f"Say what every player passed, using null for an empty hand. Players: {', '.join(seating)}.")
            if any(row[1] is None for row in seats):
                raise ValueError(f"{game_id} has no recorded seating order, so it is not known who received each card.")
            matched = match_passes(seating, cards)
            if not matched:
                conn.rollback()
                return "Nothing recorded: fewer than two players had cards in hand, so no cards were passed."
            check_platinum_colony(cur, game_id, [card_id for *_, card_id in matched])
            cause = resolve_card_id(cur, "Masquerade")
            events = [(passer, "PASS", card_id, 1, "HAND", cause, None, None, None) for passer, _, card_id in matched]
            events += [(recipient, "RECEIVE", card_id, 1, None, cause, "HAND", None, None) for _, recipient, card_id in matched]
            insert_player_events(cur, game_id, turn_number, events, repeat, active_id, extra_turn)
            cur.execute("SELECT card_id, name FROM cards WHERE card_id = ANY(%s);", ([card_id for *_, card_id in matched],))
            names = {row[0]: row[1] for row in cur.fetchall()}
        conn.commit()
        summary = ", ".join(f"{passer} passed {names.get(card_id, card_id)} to {recipient}"
                            for passer, recipient, card_id in matched)
        return f"Recorded Masquerade in {game_id}, {describe_turn(turn_number, active_id, active_id, extra_turn)}: {summary}."
    except Exception as e:
        conn.rollback()
        return f"Failed to log Masquerade: {e}"
    finally:
        conn.close()


def find_registered_player(cur, identifier: str) -> str | None:
    """Returns an existing player's ID matched by ID, alias or first name, else None."""
    cur.execute("SELECT player_id FROM players WHERE LOWER(player_id) = LOWER(%s);", (identifier,))
    row = cur.fetchone()
    if row:
        return row[0]
    player_id = resolve_player_id(cur, identifier)
    # resolve_player_id echoes unrecognized input back, so confirm the player exists.
    cur.execute("SELECT player_id FROM players WHERE player_id = %s;", (player_id,))
    row = cur.fetchone()
    return row[0] if row else None


@mcp.tool()
def start_smart_game(player_names: list[str], uses_platinum_colony: bool,
                     expansion_set: str = "Base 2E", notes: str = "",
                     new_players: list[str] | None = None, test_game: bool = False) -> str:
    """Starts a new game for registered players, matched by alias, first name or ID.

    List player_names in turn order, starting with whoever goes first; it is saved as the
    seat order. Ask the user if they have not said who goes first. expansion_set should
    match the cards' expansion name, e.g. "Base 2E".

    uses_platinum_colony says whether Platinum and Colony are in this game. They are
    optional in any game but always come as a pair. Never assume: if the user has not
    said, ask "Are you playing with Platinum and Colony?" before calling this.

    If any name is not recognized, nothing is created and the known players are
    returned. Ask the user whether each unrecognized name is a typo or nickname for
    an existing player, or someone new. Only after the user confirms a person is
    new, call again listing that name in both player_names and new_players. Never
    fill in new_players without the user's confirmation.

    Set test_game to true only if the user says this is a test game. Statistics leave test
    games out. set_test_game can change this later.
    """
    conn = None
    try:
        names = [name.strip() for name in player_names]
        confirmed = {name.strip().casefold() for name in new_players or []}
        if not all(names):
            raise ValueError("Player names must not be blank.")
        extra = confirmed - {name.casefold() for name in names}
        if extra:
            raise ValueError(f"new_players must also appear in player_names: {', '.join(sorted(extra))}.")

        conn = get_db_connection()
        with conn.cursor() as cur:
            # Resolve the whole roster before writing anything.
            roster = {}
            to_register = []
            unknown = []
            for name in names:
                player_id = find_registered_player(cur, name)
                if player_id is None:
                    if name.casefold() not in confirmed:
                        unknown.append(name)
                        continue
                    player_id = f"P_{name.upper().replace(' ', '_')}"
                    to_register.append((player_id, name))
                if player_id in roster:
                    raise ValueError(f"'{roster[player_id]}' and '{name}' are the same player ({player_id}).")
                roster[player_id] = name

            if unknown:
                cur.execute("""
                    SELECT p.player_id, p.first_name, STRING_AGG(a.alias, ', ' ORDER BY a.alias)
                    FROM players p LEFT JOIN player_aliases a ON a.player_id = p.player_id
                    GROUP BY p.player_id, p.first_name ORDER BY p.player_id;
                """)
                known = "\n".join(
                    f"  - {first_name} ({player_id})" + (f", also known as: {aliases}" if aliases else "")
                    for player_id, first_name, aliases in cur.fetchall())
                conn.rollback()
                return (f"No game started: unrecognized player(s): {', '.join(unknown)}.\n"
                        f"Registered players:\n{known}\n"
                        "Ask the user whether each is an existing player or someone new. Use the existing "
                        "name, or list a confirmed new person in new_players.")

            cur.execute("SELECT game_id FROM games WHERE game_id LIKE 'G-%%' ORDER BY CAST(SUBSTRING(game_id FROM 3) AS INTEGER) DESC LIMIT 1;")
            row = cur.fetchone()
            new_game_id = f"G-{int(row[0].split('-')[1]) + 1}" if row else "G-100"
            cur.execute("INSERT INTO games (game_id, expansion_set, notes, uses_platinum_colony, is_test) VALUES (%s, %s, %s, %s, %s);",
                        (new_game_id, expansion_set, notes, uses_platinum_colony, test_game))
            for player_id, name in to_register:
                cur.execute("INSERT INTO players (player_id, first_name) VALUES (%s, %s);", (player_id, name))
            for seat, player_id in enumerate(roster, start=1):
                cur.execute("INSERT INTO gameplayers (game_id, player_id, seat_order) VALUES (%s, %s, %s);",
                            (new_game_id, player_id, seat))
        conn.commit()
        registered = f" Registered new player(s): {', '.join(name for _, name in to_register)}." if to_register else ""
        return (f"Successfully started game {new_game_id}. Turn order: {', '.join(roster.values())}. "
                f"{describe_platinum_colony(uses_platinum_colony)}{f' {TEST_GAME_TEXT}' if test_game else ''}{registered}")
    except Exception as e:
        if conn is not None:
            conn.rollback()
        return f"Error: {e}"
    finally:
        if conn is not None:
            conn.close()

KINGDOM_SIZE = 10
# Values of cards.rules_text.
NEVER_IN_KINGDOM = ("Basic Supply", "Basic Prosperity Supply", "Loot", "Traveller")
LANDSCAPES = ("Event", "Trait", "Prophecy")

def check_kingdom(cur, game_id: str) -> str:
    """Describes anything unusual about the recorded setup, or returns ""."""
    cur.execute("""
        SELECT c.name, c.rules_text, c.is_attack, k.role FROM gamekingdomcards k
        JOIN cards c ON c.card_id = k.card_id WHERE k.game_id = %s;
    """, (game_id,))
    rows = cur.fetchall()
    piles = {role: [row for row in rows if row['rules_text'] not in LANDSCAPES and row['role'] == role]
             for role in (None, 'RIVERBOAT', 'DIVINE_WIND')}
    names = {row['name'] for role in (None, 'DIVINE_WIND') for row in piles[role]}
    prophecies = sorted(row['name'] for row in rows if row['rules_text'] == 'Prophecy')
    # The card set aside for Riverboat can be an Omen itself.
    omens = sorted((names | {row['name'] for row in piles['RIVERBOAT']}) & set(OMENS))
    army = "Approaching Army" in prophecies
    size = KINGDOM_SIZE + army
    problems = []
    if len(piles[None]) != size:
        problems.append(f"the game now has {len(piles[None])} Kingdom cards, not counting Events, Traits and "
                        f"Prophecies. " + (f"With Approaching Army it should have {size}" if army
                                           else f"Most games have {size}"))
    if army and not any(row['is_attack'] for row in piles[None]):
        problems.append("Approaching Army adds an Attack pile, but no Attack is recorded")
    if piles['DIVINE_WIND'] and len(piles['DIVINE_WIND']) != KINGDOM_SIZE:
        problems.append(f"{len(piles['DIVINE_WIND'])} Divine Wind piles are recorded instead of {KINGDOM_SIZE}")
    if len(prophecies) > 1:
        problems.append(f"a game has one Prophecy, but these are recorded: {', '.join(prophecies)}")
    if omens and not prophecies:
        problems.append(f"{', '.join(omens)} needs a Prophecy, but none is recorded")
    if prophecies and not omens:
        problems.append(f"{', '.join(prophecies)} is recorded, but no Omen that would bring it about")
    if "Riverboat" in names and not piles['RIVERBOAT']:
        problems.append("the card set aside for Riverboat is not recorded")
    if piles['RIVERBOAT'] and "Riverboat" not in names:
        problems.append("a card is set aside for Riverboat, but Riverboat is not in the Kingdom")
    warning = f" WARNING: {'; '.join(problems)}. Check with the user." if problems else ""
    unplaced = [trait for trait, pile in find_trait_piles(cur, game_id).items() if pile is None]
    if unplaced:
        warning += (f" NOTE: which pile {' and '.join(unplaced)} {'is' if len(unplaced) == 1 else 'are'} on is not "
                    "recorded. Ask the user and add it with trait_piles.")
    start = count_starting_sun_tokens(cur, game_id)
    if omens and len(prophecies) == 1 and start and not piles['DIVINE_WIND']:
        warning += f" {prophecies[0]} starts with {start} Sun tokens."
    return warning

@mcp.tool()
def set_kingdom_cards(game_id: str, kingdom_cards: list[str], replace: bool = False,
                      riverboat_card: str | None = None, divine_wind: bool = False,
                      trait_piles: dict[str, str] | None = None) -> str:
    """Logs the 10 Kingdom cards, plus any Events, Traits and Prophecies in the game.

    For Traits, say which pile each is on with trait_piles, e.g. {"Cheap": "Smithy"}; ask if the user
    has not said. To add or correct only that, leave kingdom_cards empty. replace=True forgets the
    recorded Trait piles, so give them again. An Omen on the Reckless pile removes two Sun tokens per play.
    Leave out basic cards such as Copper and Province. Platinum and Colony are set with
    start_smart_game or set_platinum_colony. Adds to the cards already recorded; set
    replace=True to correct the list by recording only these. Warns, without refusing,
    if the setup looks unusual, e.g. not 10 Kingdom cards: ask the user whether that is right.

    Rising Sun: a game with an Omen (Kitsune, Mountain Shrine, Poet, River Shrine, Rustic
    Village, Tea House) has one Prophecy; include it. Approaching Army adds an 11th Kingdom
    pile, an Attack. For Riverboat, give the unused card set aside for it as riverboat_card,
    not in kingdom_cards. If Divine Wind becomes active during the game, record the ten new
    piles with divine_wind=True; the original piles stay recorded, and replace=True then
    replaces only the new ones.
    """
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            card_ids = [resolve_card_id(cur, card_name) for card_name in kingdom_cards]
            riverboat_id = resolve_card_id(cur, riverboat_card) if riverboat_card else None
            if riverboat_id:
                card_ids.append(riverboat_id)
            trait_ids = {resolve_card_id(cur, trait): resolve_card_id(cur, pile)
                         for trait, pile in (trait_piles or {}).items()}
            if not card_ids and not trait_ids:
                raise ValueError("No cards supplied.")
            if find_platinum_colony(cur, card_ids):
                raise ValueError("Platinum and Colony are not Kingdom cards. Leave them out of this list and use "
                                 "set_platinum_colony to say whether the game includes them.")
            if divine_wind and riverboat_id:
                raise ValueError("Record the card set aside for Riverboat in a separate call, without divine_wind.")
            if divine_wind and trait_ids:
                raise ValueError("Record Trait piles in a separate call, without divine_wind.")
            if divine_wind and "Divine Wind" not in find_prophecies(cur, game_id):
                raise ValueError(f"Divine Wind is not the Prophecy recorded for {game_id}. Check with the user, and "
                                 "record it first if it is.")
            if replace:
                cur.execute("""
                    DELETE FROM gamekingdomcards WHERE game_id = %s AND (role IS NOT DISTINCT FROM 'DIVINE_WIND') = %s;
                """, (game_id, divine_wind))
            cur.execute("SELECT card_id FROM gamekingdomcards WHERE game_id = %s;", (game_id,))
            recorded = [row[0] for row in cur.fetchall()]
            card_ids += [trait_id for trait_id in trait_ids if trait_id not in recorded and trait_id not in card_ids]
            cur.execute("SELECT card_id, name, rules_text FROM cards WHERE card_id = ANY(%s);",
                        ([*recorded, *card_ids, *trait_ids.values()],))
            cards = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
            wrong = sorted({cards[card_id][0] for card_id in card_ids if cards[card_id][1] in NEVER_IN_KINGDOM})
            if wrong:
                raise ValueError(f"Not Kingdom cards: {', '.join(wrong)}. Leave out basic cards, Loot and the "
                                 "cards Page and Peasant are exchanged for.")
            if riverboat_id and cards[riverboat_id][1] in LANDSCAPES:
                raise ValueError(f"{cards[riverboat_id][0]} cannot be set aside for Riverboat; it is not an Action card.")
            repeated = sorted({cards[card_id][0] for card_id in card_ids
                               if card_id in recorded or card_ids.count(card_id) > 1})
            if repeated:
                raise ValueError(f"Listed twice or already recorded: {', '.join(repeated)}. List only new cards, or "
                                 "set replace=True with the full list.")
            for trait_id, pile_id in trait_ids.items():
                trait, pile = cards[trait_id], cards[pile_id]
                if trait[1] != "Trait":
                    raise ValueError(f"{trait[0]} is not a Trait. Give trait_piles as Trait to card, e.g. "
                                     '{"Cheap": "Smithy"}.')
                if pile[1] in LANDSCAPES or pile_id == riverboat_id or pile_id not in (*recorded, *card_ids):
                    raise ValueError(f"{trait[0]} cannot be on {pile[0]}, which is not a Kingdom pile recorded for {game_id}.")
            for valid_id in card_ids:
                role = "RIVERBOAT" if valid_id == riverboat_id else "DIVINE_WIND" if divine_wind else None
                cur.execute("INSERT INTO gamekingdomcards (game_id, card_id, role) VALUES (%s, %s, %s);",
                            (game_id, valid_id, role))
            for trait_id, pile_id in trait_ids.items():
                cur.execute("UPDATE gamekingdomcards SET trait_pile_card_id = %s WHERE game_id = %s AND card_id = %s;",
                            (pile_id, game_id, trait_id))
            warning = check_kingdom(cur, game_id)
        conn.commit()
        placed = "".join(f" {cards[trait_id][0]} is on {cards[pile_id][0]}." for trait_id, pile_id in trait_ids.items())
        return f"Successfully logged {len(card_ids)} kingdom cards for {game_id}.{placed}{warning}"
    except Exception as e:
        conn.rollback()
        return f"Error: {e}"
    finally:
        conn.close()

@mcp.tool()
def get_prophecy_status(game_id: str) -> str:
    """Shows a game's Prophecy: Sun tokens left, who removed them, and when it became active.

    Counted from the recorded plays of Omens, so a missed or duplicated play makes it wrong.
    If it differs from the tokens on the table, check the recorded Omen plays with the user.
    """
    def analyze(cur, _):
        cur.execute("SELECT 1 FROM games WHERE game_id = %s;", (game_id,))
        if not cur.fetchone():
            return f"Game {game_id} was not found."
        prophecies, start = find_prophecies(cur, game_id), count_starting_sun_tokens(cur, game_id)
        cur.execute(f"""
            SELECT e.player_id, p.first_name, e.turn_number, e.extra_turn, e.active_player_id, c.name, e.quantity,
                   {FOLLOWED_SQL} AS removes
            FROM gameevents e JOIN cards c ON c.card_id = e.card_id JOIN players p ON p.player_id = e.player_id
            WHERE e.game_id = %s AND e.action_type = 'PLAY' AND c.name = ANY(%s) ORDER BY e.event_id;
        """, (game_id, list(OMENS)))
        plays = cur.fetchall()
        if len(prophecies) != 1:
            recorded = f"{len(prophecies)} Prophecies recorded" if prophecies else "no Prophecy recorded"
            return f"{game_id} has {recorded} and {sum(play['quantity'] for play in plays)} Omen plays."
        prophecy, removed, by_player, active = prophecies[0], 0, {}, None
        for play in plays:
            # Omens still being played after the last token do nothing to the Prophecy.
            taken = play['removes'] if start is None else min(play['removes'], start - removed)
            removed += taken
            who = f"{play['first_name']} ({play['player_id']})"
            if taken:
                by_player[who] = by_player.get(who, 0) + taken
            if active is None and removed == start:
                turn = describe_turn(play['turn_number'], play['player_id'], play['active_player_id'], play['extra_turn'])
                active = f"{who} removed the last Sun token with {play['name']} on {turn}"
        lines = [f"Prophecy in {game_id}: {prophecy}."]
        if start is None:
            lines.append(f"{removed} Sun tokens removed. The starting number is only known for 2 to 6 players.")
        elif active:
            lines.append(f"Active: {active}. {describe_prophecy_recording(cur, game_id, prophecy)}")
        else:
            lines.append(f"Not active yet: {start - removed} of {start} Sun tokens left.")
        if by_player:
            lines.append("Sun tokens removed: " + ", ".join(f"{who} {count}" for who, count in by_player.items()) + ".")
        traits = find_trait_piles(cur, game_id)
        if "Reckless" in traits and traits["Reckless"] is None:
            lines.append("Which pile Reckless is on is not recorded. If it is on an Omen, this count is too low: ask the "
                         "user and add it with set_kingdom_cards and trait_piles.")
        elif traits.get("Reckless") in OMENS:
            lines.append(f"{traits['Reckless']} is on the Reckless pile, so each play of it removes two.")
        return "\n".join(lines)
    return run_analysis(None, analyze)

def count_tavern_mats(cur, game_id: str) -> dict[str, dict[str, int]]:
    """Cards on each player's Tavern mat by name. Below zero if more were called than were recorded as put there."""
    cur.execute("""
        SELECT e.player_id, c.name, SUM(CASE WHEN e.action_type = 'SET_ASIDE' THEN e.quantity ELSE -e.quantity END)
        FROM gameevents e JOIN cards c ON c.card_id = e.card_id LEFT JOIN cards cause ON cause.card_id = e.cause_card_id
        WHERE e.game_id = %s AND (
            c.name = ANY(%s) AND (
                e.action_type = 'CALL'
                OR (e.action_type = 'SET_ASIDE' AND (cause.name = c.name OR cause.name IS NULL AND e.from_zone = 'IN_PLAY'))
                OR (e.action_type IN ('DISCARD', 'TRASH', 'RETURN') AND e.from_zone = 'SET_ASIDE'
                    AND COALESCE(cause.name, c.name) = c.name))
            OR c.name = 'Copper' AND cause.name = 'Miser' AND e.action_type = 'SET_ASIDE')
        GROUP BY 1, 2 ORDER BY 1, 2;
    """, (game_id, list(RESERVE_CARDS)))
    mats = {}
    for player_id, name, count in cur.fetchall():
        mats.setdefault(player_id, {})[name] = int(count)
    return mats

def describe_mat_problem(cur, game_id: str, player_id: str) -> str:
    """Says if a player has called cards that were never recorded as put on their Tavern mat, or returns ""."""
    wrong = [name for name, count in count_tavern_mats(cur, game_id).get(player_id, {}).items() if count < 0]
    return (f" NOTE: more {' and '.join(wrong)} called than recorded on {player_id}'s Tavern mat. Check with the user; the "
            "SET_ASIDE after an earlier PLAY may be missing.") if wrong else ""

@mcp.tool()
def get_mats_and_tokens(game_id: str) -> str:
    """Shows each player's Tavern mat, tokens on piles and Journey token in a game with Adventures cards.

    Worked out from the recorded events, so something that was not recorded makes it wrong. If it differs from the
    table, check the log with the user. The -1 Card and -$1 tokens are not shown, since using them up is not recorded.
    """
    def analyze(cur, _):
        cur.execute("""
            SELECT gp.player_id, p.first_name FROM gameplayers gp JOIN players p ON p.player_id = gp.player_id
            WHERE gp.game_id = %s ORDER BY gp.seat_order, gp.player_id;
        """, (game_id,))
        players = cur.fetchall()
        if not players:
            return f"Game {game_id} was not found."
        mats = count_tavern_mats(cur, game_id)
        cur.execute("""
            SELECT DISTINCT ON (e.player_id, e.token) e.player_id, e.token, c.name FROM gameevents e
            JOIN cards c ON c.card_id = e.card_id WHERE e.game_id = %s AND e.token <> ALL(%s)
            ORDER BY e.player_id, e.token, e.event_id DESC;
        """, (game_id, list(PLAYER_TOKENS)))
        tokens = {}
        for player_id, token, pile in cur.fetchall():
            tokens.setdefault(player_id, {})[token] = pile
        cur.execute(f"""
            SELECT e.player_id, SUM({FOLLOWED_SQL}) FROM gameevents e JOIN cards c ON c.card_id = e.card_id
            WHERE e.game_id = %s AND c.name = ANY(%s) AND e.action_type = CASE WHEN c.rules_text = 'Event' THEN 'BUY' ELSE 'PLAY' END
            GROUP BY 1;
        """, (game_id, list(JOURNEY_CARDS)))
        turned = dict(cur.fetchall())
        lines = [f"Tavern mats and tokens in {game_id}, from the recorded events:"]
        for player_id, name in players:
            mat = ", ".join(f"{count}x {card}" for card, count in mats.get(player_id, {}).items() if count > 0)
            piles = "; ".join(f"{TOKENS[token]} on {tokens[player_id][token]}" for token in TOKENS
                              if token in tokens.get(player_id, {}))
            details = [f"Tavern mat: {mat or 'empty'}", f"tokens: {piles or 'none on piles'}"]
            if player_id in turned:
                details.append(f"Journey token: face {'down' if int(turned[player_id]) % 2 else 'up'}")
            lines.append(f"  - {name} ({player_id}): {'. '.join(d[0].upper() + d[1:] for d in details)}.")
            problem = describe_mat_problem(cur, game_id, player_id)
            if problem:
                lines.append(f"   {problem}")
        return "\n".join(lines)
    return run_analysis(None, analyze)

@mcp.tool()
def set_platinum_colony(game_id: str, uses_platinum_colony: bool) -> str:
    """Corrects whether a game includes Platinum and Colony, which always come as a pair.

    New games get this from start_smart_game. Use this to fix a mistake or fill in an older
    game, and only with what the user has said. Refuses "not in use" if either is recorded.
    """
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE games SET uses_platinum_colony = %s WHERE game_id = %s;", (uses_platinum_colony, game_id))
            if cur.rowcount != 1:
                raise ValueError(f"Game {game_id} was not found.")
            if not uses_platinum_colony:
                cur.execute("""
                    SELECT card_id FROM gameevents WHERE game_id = %(game)s AND card_id IS NOT NULL
                    UNION SELECT card_id FROM turnstartinghands WHERE game_id = %(game)s
                    UNION SELECT card_id FROM finaldeckcomposition WHERE game_id = %(game)s;
                """, {'game': game_id})
                found = find_platinum_colony(cur, [row[0] for row in cur.fetchall()])
                if found:
                    raise ValueError(f"{' and '.join(found)} already recorded in {game_id}. If that was a mistake, "
                                     "correct those records first.")
        conn.commit()
        return f"Updated {game_id}. {describe_platinum_colony(uses_platinum_colony)}"
    except Exception as e:
        conn.rollback()
        return f"Error: {e}"
    finally:
        conn.close()

@mcp.tool()
def set_test_game(game_ids: list[str], is_test: bool) -> str:
    """Marks existing games as test games, or with is_test false, as normal games again.

    Statistics leave test games out; tools about one game still work normally. Only use this for
    games the user has named: never decide from the notes that a game is a test. All the games are
    changed together. If any ID is not found, nothing is changed.
    """
    conn = None
    try:
        ids = list(dict.fromkeys(game_id.strip() for game_id in game_ids))
        if not ids or not all(ids):
            raise ValueError("Give at least one game ID, and no blank ones.")
        conn = get_db_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT game_id, is_test FROM games WHERE game_id = ANY(%s) ORDER BY game_id FOR UPDATE;", (ids,))
            current = dict(cur.fetchall())
            missing = [game_id for game_id in ids if game_id not in current]
            if missing:
                raise ValueError(f"Not found: {', '.join(missing)}.")
            changed = [game_id for game_id in ids if current[game_id] != is_test]
            if changed:
                cur.execute("UPDATE games SET is_test = %s WHERE game_id = ANY(%s);", (is_test, changed))
        conn.commit()
        kind = "test" if is_test else "normal"
        already = [game_id for game_id in ids if game_id not in changed]
        lines = [f"Marked {len(changed)} game(s) as {kind} games: {', '.join(changed)}."] if changed else []
        if already:
            lines.append(f"Already {kind} games: {', '.join(already)}.")
        return "\n".join(lines)
    except Exception as e:
        if conn is not None:
            conn.rollback()
        return f"No changes made: {e}"
    finally:
        if conn is not None:
            conn.close()

@mcp.tool()
def log_starting_hand(game_id: str, player_identifier: str, turn_number: int, hand: dict[str, int],
                      correction: bool = False, extra_turn: int = 0) -> str:
    """Logs the hand using the card resolver for every card in the dict.

    Finished games are refused; set correction=True only if the user is correcting one.
    For an extra turn keep the same turn_number and set extra_turn=1 (2 for a second one).
    An empty hand ({}) saves nothing, but a normal turn still counts, and an extra turn from Journey,
    Mission or Outpost still shows in the turn log.
    """
    conn = get_db_connection()
    try:
        check_quantities("Starting hand", hand)
        check_extra_turn(extra_turn)
        with conn.cursor() as cur:
            player_id = check_turn(cur, game_id, player_identifier, turn_number, correction)
            cards = [(resolve_card_id(cur, card_name), quantity) for card_name, quantity in hand.items()]
            check_platinum_colony(cur, game_id, [card_id for card_id, quantity in cards if quantity])
            for card_id, quantity in cards:
                if quantity == 0:
                    continue
                cur.execute("INSERT INTO turnstartinghands (game_id, player_id, turn_number, card_id, quantity, extra_turn) VALUES (%s, %s, %s, %s, %s, %s);",
                            (game_id, player_id, turn_number, card_id, quantity, extra_turn))
        conn.commit()
        if not any(quantity for _, quantity in cards):
            return f"Successfully checked starting hand: {describe_empty_hand(player_id, extra_turn)}"
        return f"Successfully logged starting hand for {player_id}."
    except Exception as e:
        conn.rollback()
        return f"Failed to log starting hand: {e}"
    finally:
        conn.close()

@mcp.tool()
def register_cards(cards: dict[str, str], expansion_set: str) -> str:
    """Registers explicitly supplied coded IDs mapped to names, e.g. {"B027": "Copper"}.

    IDs must be letters followed by digits. Never invent IDs or use names as IDs.
    Use existing cards for game logging; registration is only for adding catalog
    entries. Rejects a different ID for the same name/expansion and conflicting
    metadata for an existing ID. Identical registrations are skipped, atomically.
    This does not populate costs or other card metadata.
    """
    conn = None
    try:
        expansion = expansion_set.strip()
        if not expansion:
            raise ValueError("Expansion must not be blank.")
        prepared = {}
        names = set()
        for supplied_id, supplied_name in cards.items():
            card_id = supplied_id.strip().upper()
            name = supplied_name.strip()
            if not re.fullmatch(r"[A-Z]+[0-9]+", card_id):
                raise ValueError(f"Invalid card ID '{supplied_id}': use letters followed by digits, e.g. B027.")
            if not name:
                raise ValueError("Card name must not be blank.")
            if card_id in prepared or name.casefold() in names:
                raise ValueError("Duplicate ID or name in registration batch.")
            prepared[card_id] = name
            names.add(name.casefold())
        if not prepared:
            return "No cards supplied; nothing registered."
        conn = get_db_connection()
        inserted = skipped = 0
        with conn.cursor() as cur:
            # Serialize catalog writes so concurrent registrations cannot both pass
            # the duplicate check. No schema migration is required.
            cur.execute("LOCK TABLE cards IN SHARE ROW EXCLUSIVE MODE;")
            for card_id, name in prepared.items():
                cur.execute("""
                    SELECT card_id, name, expansion FROM cards
                    WHERE LOWER(card_id) = LOWER(%s)
                       OR (LOWER(name) = LOWER(%s) AND LOWER(expansion) = LOWER(%s));
                """, (card_id, name, expansion))
                matches = cur.fetchall()
                if matches:
                    identical = (len(matches) == 1
                                 and matches[0][0].casefold() == card_id.casefold()
                                 and matches[0][1].casefold() == name.casefold()
                                 and (matches[0][2] or '').casefold() == expansion.casefold())
                    if not identical:
                        raise ValueError(f"Card '{card_id}' / '{name}' conflicts with an existing ID or name/expansion. No cards were registered.")
                    skipped += 1
                    continue
                cur.execute("INSERT INTO cards (card_id, name, expansion) VALUES (%s, %s, %s);",
                            (card_id, name, expansion))
                inserted += 1
        conn.commit()
        return f"Registered {inserted} cards; skipped {skipped} identical existing cards."
    except Exception as e:
        if conn is not None:
            conn.rollback()
        return f"Failed to register cards: {e}"
    finally:
        if conn is not None:
            conn.close()

@mcp.tool()
def remove_game_event(game_id: str, player_identifier: str, turn_number: int,
                      action_type: str, card_identifier: str, quantity: int,
                      extra_turn: int | None = None, event_id: int | None = None) -> str:
    """Removes one incorrectly recorded event matching all supplied fields exactly.

    Inspect get_turn_log first. Use only to correct a reported recording mistake,
    never to enforce game rules. Refuses ambiguous matches; does not change hands
    or other events. Set extra_turn (0 for the normal turn) if the same event exists on
    both a normal and an extra turn. If several identical events match, nothing is removed;
    pass event_id, the number in brackets in get_turn_log, to pick one (e.g. one of King's
    Court's three plays). The other fields must still match that event. This permanently
    removes the row (no audit history).
    """
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            player_id = resolve_player_id(cur, player_identifier)
            card_id = resolve_card_id(cur, card_identifier)
            cur.execute("""
                SELECT event_id FROM gameevents
                WHERE game_id = %s AND player_id = %s AND turn_number = %s
                  AND action_type = %s AND card_id = %s AND quantity = %s
                  AND extra_turn = COALESCE(%s, extra_turn) AND event_id = COALESCE(%s, event_id)
                ORDER BY event_id FOR UPDATE;
            """, (game_id, player_id, turn_number, action_type.strip().upper(), card_id, quantity,
                  extra_turn, event_id))
            matches = [row[0] for row in cur.fetchall()]
            if len(matches) != 1:
                conn.rollback()
                which = (f" ({', '.join(map(str, matches))}). Call again with the event_id of the one to remove"
                         if matches else "")
                return f"No changes made: expected one matching event, found {len(matches)}{which}."
            cur.execute("DELETE FROM gameevents WHERE event_id = %s;", (matches[0],))
            if cur.rowcount != 1:
                raise ValueError("Event changed before removal; retry after inspecting the log.")
        conn.commit()
        return f"Removed one {action_type.strip().upper()} event for {player_id} in {game_id}, Turn {turn_number}."
    except Exception as e:
        conn.rollback()
        return f"Failed to remove event: {e}"
    finally:
        conn.close()


RECORDED_TURNS = """
    SELECT player_id, turn_number FROM turnstartinghands
    WHERE game_id = %(game)s AND extra_turn = 0
    UNION
    SELECT active_player_id, turn_number FROM gameevents
    WHERE game_id = %(game)s AND extra_turn = 0 AND active_player_id IS NOT NULL
"""

def count_turns(recorded: dict[str, set[int]], seats: dict[str, int | None]) -> dict[str, int]:
    """Counts turns from the recorded turn numbers and the seating order.

    A turn that starts with an empty hand can leave nothing to record, but it still counts. Play goes
    around the table, so everyone up to the seat of the last recorded turn had that turn too, and
    the others had one fewer. Players without any recorded turn are left out, since their turns were
    probably not logged. Without a full seating order, only recorded turns are counted.
    """
    if not recorded or any(seats.get(player_id) is None for player_id in {*seats, *recorded}):
        return {player_id: len(turns) for player_id, turns in recorded.items()}
    last_turn, last_seat = max((turn, seats[player_id]) for player_id, turns in recorded.items() for turn in turns)
    return {player_id: last_turn - (seats[player_id] > last_seat) for player_id in recorded}

def count_recorded_turns(cur, game_id: str) -> dict[str, int]:
    """Counts each player's turns from the log, leaving out extra turns."""
    cur.execute(f"SELECT player_id, turn_number FROM ({RECORDED_TURNS}) turns;", {'game': game_id})
    recorded = {}
    for player_id, turn_number in cur.fetchall():
        recorded.setdefault(player_id, set()).add(turn_number)
    cur.execute("SELECT player_id, seat_order FROM gameplayers WHERE game_id = %s;", (game_id,))
    return count_turns(recorded, dict(cur.fetchall()))

def find_empty_turns(cur, game_id: str, turn_number: int) -> list[str]:
    """Players whose normal turn has passed without anything recorded, in seating order."""
    cur.execute(f"""
        WITH recorded AS (
            SELECT t.player_id, t.turn_number, gp.seat_order FROM ({RECORDED_TURNS}) t
            JOIN gameplayers gp ON gp.game_id = %(game)s AND gp.player_id = t.player_id
        )
        SELECT gp.player_id FROM gameplayers gp
        WHERE gp.game_id = %(game)s
          AND (%(turn)s, gp.seat_order) < (SELECT turn_number, seat_order FROM recorded
                                           WHERE seat_order IS NOT NULL ORDER BY 1 DESC, 2 DESC LIMIT 1)
          AND NOT EXISTS (SELECT 1 FROM recorded r WHERE r.player_id = gp.player_id AND r.turn_number = %(turn)s)
        ORDER BY gp.seat_order;
    """, {'game': game_id, 'turn': turn_number})
    return [row[0] for row in cur.fetchall()]

def find_empty_extra_turns(cur, game_id: str, turn_number: int) -> list[str]:
    """Players whose extra turn after this turn has passed without anything recorded, in seating order."""
    cur.execute(f"""
        SELECT gp.player_id FROM ({UNRECORDED_EXTRA_TURNS}) t
        JOIN gameplayers gp ON gp.game_id = %(game)s AND gp.player_id = t.player_id
        WHERE t.turn_number = %(turn)s
          AND NOT EXISTS (SELECT 1 FROM turnstartinghands h WHERE h.game_id = %(game)s AND h.extra_turn > 0
                            AND h.turn_number = t.turn_number AND h.player_id = t.player_id)
          AND EXISTS (
            SELECT 1 FROM gameevents later JOIN gameplayers lp ON lp.game_id = later.game_id AND lp.player_id = later.active_player_id
            WHERE later.game_id = %(game)s AND (later.turn_number, lp.seat_order) > (t.turn_number, gp.seat_order))
        ORDER BY gp.seat_order;
    """, {'game': game_id, 'turn': turn_number})
    return [row[0] for row in cur.fetchall()]

def describe_empty_hand(player_id: str, extra_turn: int = 0) -> str:
    if extra_turn:
        return (f"{player_id} had no cards in hand, so there was nothing to save. Once a later turn is recorded, the turn "
                "log shows this extra turn from the Journey, Mission or Outpost that gave it.")
    return (f"{player_id} had no cards in hand, so there was nothing to save. The turn still counts: turns are worked "
            "out from the seating order once a later turn is recorded.")

def check_tiebreaks(scores: dict[str, int], ranks: dict[str, int], turns: dict[str, int]) -> None:
    """Among equal scores, fewer turns places higher and equal turns share the place.

    Players whose turn count is unknown are left as reported.
    """
    tied = [(a, b) for a in sorted(scores) for b in sorted(scores)
            if a < b and scores[a] == scores[b] and a in turns and b in turns]
    for a, b in tied:
        if turns[a] > turns[b]:
            a, b = b, a
        counts = f"{a} and {b} tied on {scores[a]} VP with {turns[a]} and {turns[b]} turns"
        fix = "Check with the user; if those turn counts are wrong, supply turns_taken."
        if turns[a] == turns[b] and ranks[a] != ranks[b]:
            raise ValueError(f"{counts}, so they share the same placement. {fix}")
        if turns[a] < turns[b] and ranks[a] >= ranks[b]:
            raise ValueError(f"{counts}, so {a} places higher. {fix}")

STARTING_DECK = {"Copper": 7, "Estate": 3}

# How each event changes the deck of the player it happened to.
DECK_CHANGES_SQL = """
    SELECT e.event_id, e.player_id, e.card_id,
           CASE WHEN e.action_type IN ('BUY', 'GAIN', 'RECEIVE', 'EXCHANGE') THEN e.quantity ELSE -e.quantity END AS change
    FROM gameevents e JOIN cards c ON c.card_id = e.card_id
    WHERE e.game_id = %(game)s AND c.rules_text IS DISTINCT FROM 'Event'
      AND e.action_type IN ('BUY', 'GAIN', 'RECEIVE', 'EXCHANGE', 'TRASH', 'RETURN', 'PASS')
      AND NOT (e.action_type = 'TRASH' AND e.from_zone IS NOT DISTINCT FROM 'SUPPLY')
"""

def calculate_final_decks(cur, game_id: str, roster: set[str]) -> dict[str, dict[str, int]]:
    """Works out decks from a 7 Copper, 3 Estate start plus recorded gains, minus losses.

    Events are bought but never enter a deck, so they are left out. So are cards trashed
    straight from the Supply (e.g. by Lurker), which the player never owned.
    """
    start = {resolve_card_id(cur, name): quantity for name, quantity in STARTING_DECK.items()}
    decks = {player_id: dict(start) for player_id in roster}
    cur.execute(f"""
        SELECT player_id, card_id, SUM(change) FROM ({DECK_CHANGES_SQL}) changes GROUP BY player_id, card_id;
    """, {'game': game_id})
    for player_id, card_id, change in cur.fetchall():
        if player_id in decks:
            decks[player_id][card_id] = decks[player_id].get(card_id, 0) + int(change)
    return decks

FIXED_VP = {"Estate": 1, "Duchy": 3, "Province": 6, "Colony": 10, "Curse": -1,
            "Harem": 2, "Island": 2, "Mill": 1, "Nobles": 2}
VARIABLE_VP = ("Gardens", "Duke", "Distant Lands")

def score_deck(cards: dict[str, int]) -> int:
    """Victory points from a final deck, given card names and quantities, without any for Distant Lands."""
    points = sum(FIXED_VP.get(name, 0) * quantity for name, quantity in cards.items())
    points += cards.get("Gardens", 0) * (sum(cards.values()) // 10)
    return points + cards.get("Duke", 0) * cards.get("Duchy", 0)

def find_score_problems(cur, game_id: str, scores: dict[str, int], saved: dict[str, dict[str, int]],
                        calculated: dict[str, dict[str, int]]) -> list[tuple[str, int | None, str]]:
    """Scores that differ from the final deck plus victory tokens: (player ID, expected score, description).

    The expected score is None if it cannot be worked out.
    """
    decks = {**calculated, **saved}
    cur.execute("SELECT card_id, name, is_victory FROM cards WHERE card_id = ANY(%s);",
                (list({card_id for deck in decks.values() for card_id in deck}),))
    cards = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
    cur.execute("""
        SELECT player_id, SUM(quantity) FROM gameevents
        WHERE game_id = %s AND action_type = 'VP_TOKEN' GROUP BY player_id;
    """, (game_id,))
    tokens = {row[0]: int(row[1]) for row in cur.fetchall()}
    mats = count_tavern_mats(cur, game_id) if any(name == "Distant Lands" for name, _ in cards.values()) else {}
    problems = []
    for player_id, deck in sorted(decks.items()):
        named = {cards[card_id][0]: quantity for card_id, quantity in deck.items()}
        unknown = sorted(name for name, is_victory in (cards[card_id] for card_id in deck)
                         if is_victory and name not in FIXED_VP and name not in VARIABLE_VP)
        if unknown:
            problems.append((player_id, None, f"not checked, because the value of {', '.join(unknown)} is not known"))
            continue
        distant = DISTANT_LANDS_VP * min(named.get("Distant Lands", 0), mats.get(player_id, {}).get("Distant Lands", 0))
        expected = score_deck(named) + distant + tokens.get(player_id, 0)
        if expected != scores[player_id]:
            source = "saved final deck" if player_id in saved else "deck calculated from the log"
            problems.append((player_id, expected,
                             f"reported {scores[player_id]} VP, but the {source} gives {score_deck(named)}"
                             + (f", Distant Lands recorded on the Tavern mat {'adds' if distant else 'add'} {distant}"
                                if named.get("Distant Lands") else "")
                             + f" and recorded victory tokens add {tokens.get(player_id, 0)}, for {expected}"))
    return problems

def check_scores(cur, game_id: str, scores: dict[str, int], saved: dict[str, dict[str, int]],
                 calculated: dict[str, dict[str, int]]) -> str:
    """Describes scores that differ from the final deck plus victory tokens, or returns ""."""
    problems = find_score_problems(cur, game_id, scores, saved, calculated)
    if not problems:
        return ""
    return ("\nWARNING: the scores were recorded as reported, but these do not add up. Check the score, final deck and "
            "victory tokens with the user:\n" + "\n".join(f"  - {player_id}: {text}" for player_id, _, text in problems))

def describe_decks(cur, decks: dict[str, dict[str, int]]) -> str:
    cur.execute("SELECT card_id, name FROM cards WHERE card_id = ANY(%s);",
                (list({card_id for deck in decks.values() for card_id in deck}),))
    names = {row[0]: row[1] for row in cur.fetchall()}
    return "\n".join(
        f"  - {player_id}: " + ", ".join(f"{quantity} {names.get(card_id, card_id)}"
                                         for card_id, quantity in sorted(deck.items()) if quantity)
        for player_id, deck in sorted(decks.items()))


@mcp.tool()
def finish_game(game_id: str, winner_identifier: str | None,
                final_scores: dict[str, int], placements: dict[str, int],
                turns_taken: dict[str, int] | None = None,
                final_decks: dict[str, dict[str, int]] | None = None) -> str:
    """Records reported final scores, placements and winner atomically.

    Supply every registered player in final_scores and placements, using names, aliases
    or IDs as keys. Does not replace reported scores, but rejects placements that contradict
    them. On equal scores, the player with fewer turns places higher; with equal
    turns they share the placement. Extra turns (e.g. from Outpost) do not count. For a shared win, give each winner placement 1 and
    set winner_identifier to null. Turns are counted from the log and the seating order, so a turn
    with an empty hand counts even though nothing was saved for it; supply turns_taken,
    without extra turns, for every player if the end of the log is incomplete.

    final_decks maps players to their final cards, e.g. {"Chris": {"Copper": 7}}. While a
    player has none saved, the result lists a deck calculated from the log, which is NOT
    saved: ask the user to confirm it, then call again with final_decks. Can be called
    again with complete corrected results; identical calls do not add rows.

    Warns if a score differs from the player's final deck plus VP_TOKEN events. The score
    is still recorded as reported, so ask the user which is right.
    """
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            # As in check_turn, do not leave the game locked if the connection is lost.
            cur.execute("""
                SELECT game_id, set_config('idle_in_transaction_session_timeout', %s, true)
                FROM games WHERE game_id = %s FOR UPDATE;
            """, (f"{DB_TIMEOUT_SECONDS}s", game_id))
            if not cur.fetchone():
                raise ValueError(f"Game {game_id} was not found.")
            cur.execute("SELECT player_id FROM gameplayers WHERE game_id = %s FOR UPDATE;", (game_id,))
            roster = {row[0] for row in cur.fetchall()}

            def by_player_id(values):
                resolved = {}
                for identifier, value in values.items():
                    player_id = resolve_player_id(cur, identifier)
                    if player_id in resolved:
                        raise ValueError(f"Multiple identifiers refer to {player_id}.")
                    resolved[player_id] = value
                return resolved

            for value in [*final_scores.values(), *placements.values(), *(turns_taken or {}).values()]:
                if type(value) is not int:
                    raise ValueError("Scores, placements and turns must be integers.")
            scores, ranks = by_player_id(final_scores), by_player_id(placements)
            if not roster or set(scores) != roster or set(ranks) != roster:
                raise ValueError("Provide scores and placements for exactly all players in this game.")
            if any(rank < 1 for rank in ranks.values()):
                raise ValueError("Placements must be positive integers.")
            turns = by_player_id(turns_taken or {})
            if turns and (set(turns) != roster or min(turns.values()) < 0):
                raise ValueError("turns_taken must give a turn count of 0 or more for exactly all players in this game.")

            winners = {player_id for player_id, rank in ranks.items() if rank == 1}
            winner_id = resolve_player_id(cur, winner_identifier) if winner_identifier else None
            if winner_id and winners != {winner_id}:
                raise ValueError("Reported winner must be the only player with placement 1. For a shared win, "
                                 "set winner_identifier to null.")
            if not winner_id and len(winners) < 2:
                raise ValueError("Name the winner, or give every player who shared the win placement 1.")
            by_rank = sorted(roster, key=lambda player_id: (ranks[player_id], -scores[player_id]))
            for better, worse in zip(by_rank, by_rank[1:]):
                if scores[better] < scores[worse]:
                    raise ValueError(f"{worse} ({scores[worse]} VP) is placed below {better} ({scores[better]} VP) "
                                     "despite scoring more. Check the scores and placements with the user.")
            if len({scores[player_id] for player_id in winners}) > 1:
                raise ValueError("Players can only share a win with equal scores.")
            if len(set(scores.values())) < len(scores):
                check_tiebreaks(scores, ranks, turns or count_recorded_turns(cur, game_id))

            decks = {}
            for player_id, cards in by_player_id(final_decks or {}).items():
                if player_id not in roster:
                    raise ValueError(f"'{player_id}' in final_decks is not a player in {game_id}.")
                check_quantities("Final deck", cards, minimum=1)
                deck = decks[player_id] = {}
                for card_name, quantity in cards.items():
                    card_id = resolve_card_id(cur, card_name)
                    deck[card_id] = deck.get(card_id, 0) + quantity
                check_platinum_colony(cur, game_id, deck)

            for player_id in sorted(roster):
                # A call without turns_taken keeps a count reported earlier.
                cur.execute("""
                    UPDATE gameplayers SET score = %s, placement = %s, turns_taken = COALESCE(%s, turns_taken)
                    WHERE game_id = %s AND player_id = %s;
                """, (scores[player_id], ranks[player_id], turns.get(player_id), game_id, player_id))
            for player_id, deck in decks.items():
                cur.execute("DELETE FROM finaldeckcomposition WHERE game_id = %s AND player_id = %s;", (game_id, player_id))
                for card_id, quantity in deck.items():
                    cur.execute("INSERT INTO finaldeckcomposition (game_id, player_id, card_id, count) VALUES (%s, %s, %s, %s);",
                                (game_id, player_id, card_id, quantity))
            winning_score = scores[min(winners)]
            cur.execute("UPDATE games SET winner_id = %s, winning_score = %s WHERE game_id = %s;",
                        (winner_id, winning_score, game_id))

            unconfirmed, calculated, saved = "", {}, {}
            cur.execute("SELECT player_id, card_id, count FROM finaldeckcomposition WHERE game_id = %s;", (game_id,))
            for player_id, card_id, quantity in cur.fetchall():
                saved.setdefault(player_id, {})[card_id] = quantity
            missing = roster - set(saved)
            if missing:
                calculated = calculate_final_decks(cur, game_id, missing)
                unconfirmed = ("\nNo final deck is saved for the players below. These are calculated from the log "
                               "and not saved; they miss anything unrecorded. Confirm "
                               f"with the user, then call again with final_decks:\n{describe_decks(cur, calculated)}")
            score_warning = check_scores(cur, game_id, scores, saved, calculated)
        conn.commit()
        result = f"winner {winner_id}" if winner_id else f"shared win for {', '.join(sorted(winners))}"
        return f"Recorded final results for {game_id}: {result}, {winning_score} VP.{score_warning}{unconfirmed}"
    except Exception as e:
        conn.rollback()
        return f"Failed to finish game: {e}"
    finally:
        conn.close()


# ==========================================
# CHECKING A RECORDED GAME
# ==========================================

# These can play a card that the player does not own, or that stays where it is.
BORROWING_CARDS = ("Band of Misfits", "Captain", "Inheritance", "Necromancer", "Overlord", "Riverboat", "Way of the Mouse")
# Cards from other expansions that play a card again, besides REPEAT_CARDS.
REPLAYING_CARDS = (*REPEAT_CARDS, "Citadel", "Crown", "Ghost", "Mastermind", "Procession",
                   "Scepter", "Specialist")
# These trash straight from the Supply, so the player may never have owned the card.
SUPPLY_TRASHING_CARDS = ("Lurker", "Salt the Earth")
# Decks are calculated from 7 Copper and 3 Estate, so these other starting cards cannot be checked.
OTHER_STARTING_CARDS = ("Cursed Gold", "Goat", "Haunted Mirror", "Hovel", "Lucky Coin", "Magic Lamp", "Necropolis",
                        "Overgrown Estate", "Pasture", "Pouch")
# These are always discarded on their owner's next turn, so they stay longer only if played again.
ONE_TURN_DURATIONS = ("Amulet", "Astrolabe", "Blockade", "Bridge Troll", "Caravan", "Caravan Guard", "Contract", "Corsair",
                      "Dungeon", "Fishing Village", "Frigate", "Gear", "Grotto", "Haunted Woods", "Haven", "Highwayman", "Lighthouse", "Merchant Ship", "Monkey", "Pirate", "Rope", "Sailor",
                      "Sea Witch", "Stowaway", "Swamp Hag", "Tactician", "Tide Pools", "Wharf")
# These stay in play only together with a Duration they played.
STAYS_WITH_ANOTHER_CARD = ("Disciple", "Royal Carriage", "Throne Room", "King's Court", "King's Cache", "Tiara")
TOKEN_CARDS = ("Bishop", "Goons", "Investment", "Monument", "Collection")
BASIC_CARDS = ("Copper", "Silver", "Gold", "Platinum", "Estate", "Duchy", "Province", "Colony", "Curse")
LIKELY, WORTH_CHECKING, UNCLEAR = "Likely mistake", "Worth checking", "The log cannot tell"

def pile_size(event: dict, players: int) -> int | None:
    """How many copies of this event's card there are to gain, or None if that is not known."""
    name = event['card']
    if event['kind'] == "Loot":
        return 2
    if event['kind'] == "Traveller":
        return 5
    if players not in SUN_TOKENS or event['kind'] in LANDSCAPES:
        return None
    victory, sets = 8 if players == 2 else 12, 2 if players > 4 else 1  # large games add a second set of Treasures
    sizes = {"Copper": 60 * sets - 7 * players, "Silver": 40 * sets, "Gold": 30 * sets, "Platinum": 12,
             "Province": {5: 15, 6: 18}.get(players, victory), "Curse": 10 * (players - 1), "Port": 12, "Rats": 20}
    if name in sizes:
        return sizes[name]
    if event['is_victory'] or name in FIXED_VP or name in VARIABLE_VP:
        return victory
    # Without a recorded type it could be a Victory card, whose pile can be larger.
    return 10 if event['is_action'] or event['is_treasure'] else 12

def turns_out_of_order(positions: list[tuple]) -> list[int]:
    """Indexes to leave out so that the rest are in increasing order, as few as possible."""
    best = []  # for each index, the longest increasing run that ends there
    for i, position in enumerate(positions):
        best.append(max((best[j] for j in range(i) if positions[j] < position), key=len, default=[]) + [i])
    kept = set(max(best, key=len, default=[]))
    return [i for i in range(len(positions)) if i not in kept]

class GameCheck:
    """Goes through one game's events and collects what looks wrong. Reads only what it is given.

    events are dicts in event_id order; seats maps each player to their seat, or None if not recorded.
    """
    def __init__(self, events: list[dict], names: dict[str, str], seats: dict[str, int | None], kingdom: list[dict]):
        self.events, self.names, self.seats, self.kingdom = events, names, seats, kingdom
        self.findings = {LIKELY: [], WORTH_CHECKING: [], UNCLEAR: []}
        self.missing = {}  # player -> turn numbers with nothing recorded
        self.unsure = {}  # (player, card) -> copies that may not really have left the deck
        self.traits = {row['name']: row['trait_pile'] for row in kingdom if row['rules_text'] == "Trait"}
        self.inherited = {event['player_id'] for event in events if event['cause'] == "Inherited"}
        self.seated = bool(seats) and all(seats.values())
        first = {}
        for event in events:
            # Older rows do not say whose turn it was; take it as the player's own.
            event['active'] = event['active_player_id'] or event['player_id']
            event['turn'] = (event['turn_number'], event['active'], event['extra_turn'])
            first.setdefault(event['turn'][:2], event['event_id'])
        self.positions, latest = {}, ()
        for event in events:
            turn, active, extra = event['turn']
            seat = self.seats.get(active) if self.seated else None
            position = self.positions.setdefault(event['turn'], (turn, seat or first[turn, active], extra))
            event['late'] = position < latest  # added after a later turn was recorded, so its place in its turn is unknown
            latest = max(latest, position)
        self.turns = sorted(self.positions, key=self.positions.get)
        self.starting = {}  # turn -> every player's deck when it began

    def who(self, player_id: str) -> str:
        return f"{self.names.get(player_id, player_id)} ({player_id})"

    def report(self, group: str, text: str, event: dict | None = None, player_id: str | None = None, when: str = "") -> None:
        if event:
            whose = self.who(event['active']) if event['active'] != event['player_id'] else event['player_id']
            text = (f"{describe_turn(event['turn_number'], event['player_id'], whose, event['extra_turn'])}, "
                    f"{self.who(event['player_id'])}, event_id {event['event_id']} "
                    f"({event['action_type']} {event['quantity']}x {event['card']}): {text}")
        elif player_id:
            text = f"{when}, {self.who(player_id)}: {text}"
        if text not in self.findings[group]:
            self.findings[group].append(text)

    # ---- Copies a player could own ----

    def check_ownership(self, starting_deck: dict[str, int]) -> None:
        """Follows every deck in turn order. Only the first problem with a player's copies of a card is reported."""
        self.owned = {player_id: dict(starting_deck) for player_id in self.seats}
        self.had = {player_id: set() for player_id in self.seats}  # cards each player has played, bought or gained
        self.settled = set()
        by_turn = {}
        for event in self.events:
            if event['card'] and event['player_id'] in self.owned:
                by_turn.setdefault(event['turn'], []).append(event)
        for turn in self.turns:
            self.starting[turn] = {player_id: dict(deck) for player_id, deck in self.owned.items()}
            events = by_turn.get(turn, [])
            # Events added later could have happened at any point in the turn, so give them the benefit of the doubt.
            events.sort(key=lambda event: (0 if event['change'] > 0 else 2) if event['late'] else 1)
            self.available, self.plays, self.borrowed = {}, {}, set()  # by (player, card), for this turn
            self.supply_trashers = any(e['action_type'] == "PLAY" and e['card'] in SUPPLY_TRASHING_CARDS for e in events)
            for place, event in enumerate(events):
                self.follow(event, events[place + 1:])

    def follow(self, event: dict, rest: list[dict]) -> None:
        player_id, card, action, quantity = event['player_id'], event['card'], event['action_type'], event['quantity']
        key, deck, zone = (player_id, card), self.owned[event['player_id']], event['from_zone']
        self.available.setdefault(key, self.starting[event['turn']][player_id].get(card, 0))
        have = deck.get(card, 0)
        if action in ("PLAY", "BUY", "GAIN", "EXCHANGE", "STAY_IN_PLAY"):
            self.had[player_id].add(card)
        if event['cause'] == "Inheritance" and action == "TOKEN":
            self.had[player_id].add("Inheritance")
        if action == "PLAY":
            self.check_play(event, rest)
        elif action in ("TRASH", "DISCARD", "PASS") and zone not in ("SUPPLY", "NON_SUPPLY", "TRASH"):
            maybe_supply = action == "TRASH" and zone is None and (
                self.supply_trashers or event['cause'] in SUPPLY_TRASHING_CARDS)
            if quantity > have:
                if maybe_supply:
                    self.shortage(event, have, rest, UNCLEAR, "It may have been trashed straight from the Supply, but "
                                                              "from_zone was not recorded.")
                else:
                    # The same copy can be discarded, drawn and discarded again within one turn.
                    self.shortage(event, have, rest, WORTH_CHECKING if action == "DISCARD" and have else LIKELY)
            if maybe_supply:
                self.unsure[key] = self.unsure.get(key, 0) + quantity
        if event['change'] > 0:
            self.available[key] += event['change']
        elif zone in (None, "IN_PLAY") and action in ("TOPDECK", "RETURN", "DISCARD", "SET_ASIDE"):
            self.available[key] += quantity  # it may have left play, been drawn and been played again
        deck[card] = max(0, have + event['change'])

    def check_play(self, event: dict, rest: list[dict]) -> None:
        player_id, card, zone, cause = event['player_id'], event['card'], event['from_zone'], event['cause']
        key = (player_id, card)
        if zone in ("SUPPLY", "NON_SUPPLY", "TRASH") or cause in BORROWING_CARDS:
            self.borrowed.add(key)
            return
        if key in self.borrowed and zone in (None, "IN_PLAY"):
            return
        available = self.available[key]
        if not available:
            set_aside = any(row['name'] == card and row['role'] == "RIVERBOAT" for row in self.kingdom)
            if zone in (None, "IN_PLAY", "SET_ASIDE") and (set_aside or self.had[player_id].intersection(BORROWING_CARDS)):
                self.shortage(event, 0, rest, UNCLEAR, "Another card may have played it without them owning it, but no "
                                                       "cause was recorded.")
            else:
                self.shortage(event, 0, rest, LIKELY)
            return
        replayed = cause in REPLAYING_CARDS
        if zone == "IN_PLAY" or (replayed and zone is None):
            return
        certain, blank = self.plays.get(key, (0, 0))
        if zone is None or (replayed and event['quantity'] > 1):
            blank += event['quantity']
        else:
            certain += event['quantity']
        self.plays[key] = (certain, blank)
        if certain > available:
            self.shortage(event, available, rest, LIKELY, f"That makes {certain} different copies played this turn.")
        elif certain + blank > available:
            if self.had[player_id].intersection(REPLAYING_CARDS):
                self.report(UNCLEAR, f"{self.names.get(player_id, player_id)} could own at most {available}, so this may be a "
                                     f"card played again, but no cause was recorded.", event)
                self.plays[key] = (0, 0)
            else:
                self.shortage(event, available, rest, WORTH_CHECKING, f"That makes {certain + blank} plays this turn.")

    def shortage(self, event: dict, have: int, rest: list[dict], group: str, why: str = "") -> None:
        player_id, card = key = (event['player_id'], event['card'])
        if key in self.settled or card in OTHER_STARTING_CARDS:
            return
        self.settled.add(key)
        later = {e['action_type'] for e in rest if e['change'] > 0 and (e['player_id'], e['card']) == key}
        if group != UNCLEAR:
            if self.unsure.get(key, 0) and event['quantity'] <= have + self.unsure[key]:
                group, why = UNCLEAR, "An earlier TRASH may have been straight from the Supply, but from_zone was not recorded."
            elif self.maybe_inherited(player_id, card):
                group, why = UNCLEAR, "Inherited may have put it in their starting deck, but that was not recorded."
            elif later - {"BUY"}:
                group, why = UNCLEAR, "They gained one this turn, but it was recorded after this, so the order is not clear."
            elif later:
                group, why = WORTH_CHECKING, "They bought one this turn, but it was recorded after this."
            elif any(turn <= event['turn_number'] for turn in self.missing.get(player_id, ())):
                group, why = UNCLEAR, "Some of their earlier turns are not in the log, so they may have gained it then."
        if group != UNCLEAR:
            why = f"{why} Either this is wrong or a gain is missing.".strip()
        self.report(group, f"{self.names.get(player_id, player_id)} could own {'at most ' if have else ''}{have or 'none'} "
                           f"by then. {why}", event)

    def maybe_inherited(self, player_id: str, card: str) -> bool:
        return ("Inherited" in self.traits and player_id not in self.inherited
                and self.traits["Inherited"] in (None, card))

    # ---- Piles and the Kingdom ----

    def in_play_order(self) -> list[dict]:
        return sorted((event for event in self.events if event['card']),
                      key=lambda event: (self.positions[event['turn']], event['event_id']))

    def check_piles(self) -> None:
        piles = {row['name'] for row in self.kingdom}
        taken, blank, trashed, reported = {}, {}, {}, set()
        for event in self.in_play_order():
            card, action, zone, quantity = event['card'], event['action_type'], event['from_zone'], event['quantity']
            if action == "RETURN":
                taken[card] = taken.get(card, 0) - quantity
            if action == "TRASH":
                trashed[card] = trashed.get(card, 0) + quantity
            loot = event['kind'] == "Loot"
            from_pile = (action in ("BUY", "EXCHANGE") or (action == "TRASH" and zone == "SUPPLY")
                         or (action == "GAIN" and event['cause'] != "Inherited"
                             and zone in ((None, "NON_SUPPLY") if loot else (None, "SUPPLY"))))
            if not from_pile or not (loot or action in ("BUY", "EXCHANGE") or card in piles or card in BASIC_CARDS):
                continue
            taken[card] = taken.get(card, 0) + quantity
            if action == "GAIN" and zone is None:
                blank[card] = blank.get(card, 0) + quantity
            size = pile_size(event, len(self.seats))
            if size is None or taken[card] <= size or card in reported:
                continue
            reported.add(card)
            text = f"that makes {taken[card]} {card} taken from a pile of {size}."
            if taken[card] - size <= min(blank.get(card, 0), trashed.get(card, 0)):
                self.report(UNCLEAR, f"{text} Some may have been gained from the trash, but from_zone was not recorded.", event)
            else:
                # The number of Treasures depends on how many sets are used.
                self.report(WORTH_CHECKING if card in ("Copper", "Silver", "Gold") else LIKELY,
                            f"{text} One of the gains may be recorded twice.", event)

    def check_kingdom(self) -> None:
        piles = {row['name'] for row in self.kingdom if row['role'] != "RIVERBOAT"}
        landscapes = {row['name'] for row in self.kingdom if row['rules_text'] in LANDSCAPES}
        first = {}
        for event in self.in_play_order():
            if (event['action_type'] == "BUY" or (event['action_type'] == "GAIN" and event['from_zone'] in (None, "SUPPLY")
                                                  and event['cause'] != "Inherited")) \
                    and event['card'] not in piles and event['card'] not in BASIC_CARDS and event['kind'] not in NEVER_IN_KINGDOM:
                first.setdefault(event['card'], event)
        if not first:
            return
        original = sum(row['role'] is None and row['name'] not in landscapes for row in self.kingdom)
        new = sum(row['role'] == "DIVINE_WIND" for row in self.kingdom)
        problem = ""
        if original < KINGDOM_SIZE + ("Approaching Army" in landscapes):
            problem = f"only {original} Kingdom cards are recorded" if original else "the Kingdom is not recorded"
        elif "Divine Wind" in landscapes and new < KINGDOM_SIZE:
            problem = f"only {new} of the ten new piles from Divine Wind are recorded"
        cards = [card for card, event in first.items() if event['kind'] != "Event"]
        if problem and cards:
            self.report(UNCLEAR, f"Whether {', '.join(sorted(cards))} {'was' if len(cards) == 1 else 'were'} in the game, "
                                 f"because {problem}. Add the rest with set_kingdom_cards.")
        for card, event in first.items():
            if event['kind'] == "Event":
                self.report(WORTH_CHECKING, f"the Event {card} is not recorded for this game. Add it with set_kingdom_cards "
                                            "if it was there.", event)
            elif not problem:
                certain = event['action_type'] == "BUY" or event['from_zone'] == "SUPPLY"
                self.report(LIKELY if certain else WORTH_CHECKING,
                            f"{card} is not in the recorded Kingdom. Either the card or the Kingdom is wrong.", event)

    def check_mats(self, mats: dict[str, dict[str, int]]) -> None:
        """mats comes from count_tavern_mats."""
        for player_id, cards in mats.items():
            for card, count in cards.items():
                if count < 0:
                    call = [e for e in self.events if (e['player_id'], e['card'], e['action_type']) == (player_id, card, "CALL")]
                    self.report(WORTH_CHECKING, f"{-count} more {card} called than recorded on their Tavern mat. The SET_ASIDE "
                                                "after an earlier PLAY may be missing.", call[-1] if call else None,
                                player_id=player_id, when="Tavern mat")

    # ---- Turns ----

    def find_missing_turns(self, cur, game_id: str) -> None:
        """Needs to run before check_ownership, which uses the missing turns."""
        if any(event['active_player_id'] is None for event in self.events):
            self.report(UNCLEAR, "Whether turns are missing or out of order, because some events do not say whose turn it was.")
            return
        if not self.seated:
            self.report(UNCLEAR, "Whether turns are missing or out of order, because the seating order is not recorded.")
            return
        for turn in range(1, max(turn for turn, *_ in self.turns) + 1):
            for player_id in find_empty_turns(cur, game_id, turn):
                self.missing.setdefault(player_id, []).append(turn)
        for turn in sorted({event['turn_number'] for event in self.events if event['extra_turn'] == 0
                            and (event['card'], event['action_type']) in EXTRA_TURN_GIVERS}):
            for player_id in find_empty_extra_turns(cur, game_id, turn):
                self.report(UNCLEAR, "nothing is recorded for the extra turn from Journey, Mission or Outpost. They may have had no "
                                     "cards in hand.", player_id=player_id, when=f"Turn {turn}")

    def check_turns(self) -> None:
        """Needs to run after check_ownership, which works out how many cards each player had."""
        for player_id, turns in self.missing.items():
            explained = [turn for turn in turns if self.hand_may_be_empty(player_id, turn)]
            for group, some in ((UNCLEAR, explained), (WORTH_CHECKING, [turn for turn in turns if turn not in explained])):
                if some:
                    after = next((e['event_id'] for e in self.in_play_order()
                                  if self.positions[e['turn']] > (some[0], self.seats[player_id], 0)), None)
                    self.report(group, "nothing is recorded for " + ("this turn" if len(some) == 1 else "these turns")
                                + ". Either it was not logged or they had no cards in hand."
                                + (f" Play went on with event_id {after}." if after else ""),
                                player_id=player_id, when=f"Turn{'s' if len(some) > 1 else ''} {', '.join(map(str, some))}")
        if not self.seated or any(event['active_player_id'] is None for event in self.events):
            return
        first = {}
        for event in self.events:
            first.setdefault(event['turn'], event)
        order = list(first)
        wrong = {}
        positions = [self.positions[turn] for turn in order]
        for i in turns_out_of_order(positions):
            before = [j for j in range(i) if positions[j] > positions[i]]
            j = before[-1] if before else next(j for j in range(i + 1, len(order)) if positions[j] < positions[i])
            wrong.setdefault(order[i][1], []).append((order[i], order[j], "after" if before else "before"))
        for player_id, turns in wrong.items():
            (number, _, extra), (other, other_player, other_extra), side = turns[0]
            more = (f" The same goes for {', '.join(describe_turn(t[0], player_id, None, t[2]) for t, *_ in turns[1:])}."
                    if turns[1:] else "")
            self.report(WORTH_CHECKING, f"this turn, from event_id {first[turns[0][0]]['event_id']}, was recorded "
                        f"{side} {describe_turn(other, other_player, None, other_extra)} of "
                        f"{self.who(other_player)}, which does not fit the seating order. If it was only entered later, nothing is "
                        f"wrong; otherwise the turn number, player or active player is.{more}",
                        player_id=player_id, when=describe_turn(number, player_id, None, extra))

    def hand_may_be_empty(self, player_id: str, turn: int) -> bool:
        """Whether a small deck or other players' cards could have left this player without a hand."""
        position = (turn, self.seats[player_id], 0)
        before = [t for t in self.turns if self.positions[t] < position]
        after = [t for t in self.turns if self.positions[t] > position]
        deck = self.starting[after[0]][player_id] if after else self.owned[player_id]
        return sum(deck.values()) <= 5 or any(
            e['player_id'] == player_id and e['active'] != player_id and e['turn'] in before
            and self.positions[e['turn']] > (turn - 1, self.seats[player_id], 0)
            and e['action_type'] in ("DISCARD", "TRASH", "TOPDECK", "SET_ASIDE", "PASS") for e in self.events)

    # ---- Cards in play ----

    def check_in_play(self, cur, game_id: str, hands: dict[tuple, dict[str, int]]) -> None:
        """hands has the recorded starting hands by turn."""
        if not self.seated:
            if any(event['action_type'] == "STAY_IN_PLAY" for event in self.events):
                self.report(UNCLEAR, "Which cards were still in play, because the seating order is not recorded.")
            return
        journeys = {e['turn'] for e in self.events if (e['card'], e['action_type']) == ("Journey", "BUY")}
        reported = set()

        def report(group, text, stay):
            if (stay['player_id'], stay['card']) not in reported:
                reported.add((stay['player_id'], stay['card']))
                self.report(group, text, stay)
        heirs = {e['player_id'] for e in self.events if e['cause'] == "Inheritance"}  # their Estates can be Durations
        for event in self.events:
            if (event['action_type'] == "STAY_IN_PLAY" and event['card'] in BASIC_CARDS and event['turn'] not in journeys
                    and not (event['card'] == "Estate" and event['player_id'] in heirs)):
                report(LIKELY, f"{event['card']} is always discarded in Clean-up, but this keeps it in play.", event)
        for turn in self.turns:
            number, player_id, extra = turn
            position = self.positions[turn]
            earlier = [t for t in self.turns if t[1] == player_id and self.positions[t] < position]
            since = self.positions[earlier[-1]] if earlier else (0,)
            recent = [e for e in self.events if e['player_id'] == player_id and e['card']
                      and since <= self.positions[e['turn']] < position]
            stays = {e['card']: e for e in recent if e['action_type'] == "STAY_IN_PLAY"}
            if not stays or player_id not in self.seats:
                continue
            shown = count_cards_left_in_play(cur, game_id, player_id, number, extra)
            deck, hand = self.starting[turn][player_id], hands.get(turn, {})
            here = describe_turn(number, player_id, None, extra)
            for card, count in shown.items():
                stay = stays.get(card)
                # Only where it is certain how many copies they owned.
                if (stay is None or (player_id, card) in {*self.settled, *self.unsure} or self.maybe_inherited(player_id, card)
                        or any(missing <= number for missing in self.missing.get(player_id, ()))):
                    continue
                owned = deck.get(card, 0)
                if count > owned:
                    lost = [e for e in recent if e['card'] == card and e['change'] < 0 and e['event_id'] > stay['event_id']]
                    if any(e['from_zone'] is None for e in lost):
                        report(UNCLEAR, f"{count} still shown in play on {here}, but event_id {lost[-1]['event_id']} may have "
                                        "taken it from play. Its from_zone was not recorded.", stay)
                    else:
                        report(WORTH_CHECKING, f"{count} still shown in play on {here}, but they owned {owned or 'none'} by "
                                               "then.", stay)
                elif count + hand.get(card, 0) > owned >= hand.get(card, 0):
                    report(WORTH_CHECKING, f"{count} still shown in play on {here}, but {hand[card]} more "
                                           f"{'was' if hand[card] == 1 else 'were'} in that turn's starting hand and they owned "
                                           f"only {owned}.", stay)
            if shown and all(card in STAYS_WITH_ANOTHER_CARD for card in shown) and earlier and earlier[-1] not in journeys:
                stay = stays.get(next(iter(shown)))
                if stay and set(stays) <= set(STAYS_WITH_ANOTHER_CARD):
                    report(WORTH_CHECKING, "it stays in play only with a Duration it played, but no other card is recorded as "
                                           "staying in play.", stay)
                elif stay:
                    report(UNCLEAR, f"it is still shown in play on {here} without any card it could have played. It may have "
                                    "left, but the cause of that card's plays was not recorded.", stay)
            if turn in journeys:
                continue  # nothing is discarded in this turn's Clean-up
            for card in set(shown).intersection(ONE_TURN_DURATIONS):
                kept = [e for e in self.events if e['turn'] == turn and e['player_id'] == player_id
                        and (e['card'], e['action_type']) == (card, "STAY_IN_PLAY")]
                played = sum(e['quantity'] for e in self.events if e['player_id'] == player_id and e['action_type'] == "PLAY"
                             and e['card'] == card and since < self.positions[e['turn']] <= position)
                if sum(e['quantity'] for e in kept) > played:
                    report(WORTH_CHECKING, f"{card} was already in play when {here} began and should have been discarded in "
                                           "that turn's Clean-up, unless it was played again.", kept[-1])

    # ---- Final results ----

    def check_results(self, scores: dict[str, int], saved: dict[str, dict[str, int]], calculated: dict[str, dict[str, int]],
                      problems: list[tuple[str, int | None, str]]) -> None:
        """Decks are keyed by card name. problems comes from find_score_problems."""
        recorded = {event['player_id'] for event in self.events}
        for player_id, deck in sorted(saved.items()):
            if player_id not in calculated:
                continue
            log = calculated[player_id]
            differences, unclear = [], []
            for card in sorted({*deck, *log}):
                more = deck.get(card, 0) - log.get(card, 0)
                if not more:
                    continue
                actions = ("BUY", "GAIN", "RECEIVE") if more < 0 else ("TRASH", "RETURN", "PASS")
                ids = [str(e['event_id']) for e in self.events if e['player_id'] == player_id and e['card'] == card
                       and e['change'] and e['action_type'] in actions]
                text = f"{abs(more)} {'more' if more > 0 else 'fewer'} {card}" + (
                    f" (see event_id {', '.join(ids)})" if ids else "")
                excused = (0 < more <= self.unsure.get((player_id, card), 0) or card in OTHER_STARTING_CARDS
                           or self.maybe_inherited(player_id, card) or ("Inherited" in self.traits and card in STARTING_DECK
                                                                        and player_id not in self.inherited))
                (unclear if excused else differences).append(text)
            if player_id not in recorded:
                if differences:
                    self.report(UNCLEAR, "nothing is recorded for them, so the final deck was not compared.",
                                player_id=player_id, when="Final deck")
                continue
            if differences:
                gaps = " Some of their turns are not in the log, which may explain it." if player_id in self.missing else ""
                self.report(WORTH_CHECKING if gaps else LIKELY, "compared with the log, the saved final deck has "
                            f"{'; '.join(differences)}.{gaps}", player_id=player_id, when="Final deck")
            if unclear:
                self.report(UNCLEAR, f"compared with the log, the saved final deck has {'; '.join(unclear)}. Details left out "
                                     "of the log may explain it.", player_id=player_id, when="Final deck")
        for player_id, expected, text in problems:
            tokens = [e for e in self.events if e['player_id'] == player_id and e['action_type'] == "VP_TOKEN"]
            used = self.had.get(player_id, set()).intersection(TOKEN_CARDS)
            group, note = LIKELY, ""
            if expected is None:
                group = UNCLEAR
            elif player_id not in saved and "Inherited" in self.traits and player_id not in self.inherited:
                group, note = UNCLEAR, " The card they started with because of Inherited was not recorded."
            elif player_id not in recorded and player_id not in saved:
                group, note = UNCLEAR, " Nothing is recorded for them."
            elif used and not tokens and scores[player_id] > expected:
                group, note = UNCLEAR, f" They had {', '.join(sorted(used))}, but no victory tokens were recorded."
            elif player_id in self.missing and player_id not in saved:
                group, note = WORTH_CHECKING, " Some of their turns are not in the log, which may explain it."
            self.report(group, f"{text}.{note}", player_id=player_id, when="Final score")

    def summary(self, game_id: str) -> str:
        likely, worth = len(self.findings[LIKELY]), len(self.findings[WORTH_CHECKING])
        if likely or worth:
            lines = [f"Checked {len(self.events)} events in {game_id}: {likely} likely mistake{'s' if likely != 1 else ''}, "
                     f"{worth} worth checking."]
        else:
            lines = [f"Nothing wrong was found in {game_id} ({len(self.events)} events checked)."]
        for group, found in self.findings.items():
            if found:
                lines += [f"\n{group}{' (not counted as mistakes)' if group == UNCLEAR else ''}:",
                          *(f"  - {text}" for text in found)]
        return "\n".join(lines)


@mcp.tool()
def check_game(game_id: str) -> str:
    """Looks for signs that a game was recorded wrongly. Changes nothing. Use it after a game is recorded.

    Reports a player playing, trashing, discarding or passing more copies of a card than they could own by then,
    more copies gained than a pile holds, turns missing or out of seating order, cards still shown in play that should
    have left, cards bought or gained that are not in the recorded Kingdom, and saved scores or decks that do
    not match the log.

    Results are grouped as Likely mistake and Worth checking, with the turn, player and event_id. The third group lists
    what the log cannot tell, mostly because details were left blank: these are not mistakes, so do not present them
    as such. Go through the findings with the user before changing anything. Then fix wrong events with
    remove_game_event and its event_id, and record missing ones. Only the first problem with a player's copies of a
    card is reported, so run this again after fixing. Finding nothing does not prove that everything is right.
    """
    def analyze(cur, _):
        cur.execute("SELECT winning_score FROM games WHERE game_id = %s;", (game_id,))
        game = cur.fetchone()
        if not game:
            return f"Game {game_id} was not found."
        cur.execute("""
            SELECT gp.player_id, p.first_name, gp.seat_order, gp.score FROM gameplayers gp
            JOIN players p ON p.player_id = gp.player_id WHERE gp.game_id = %s ORDER BY gp.seat_order, gp.player_id;
        """, (game_id,))
        roster = cur.fetchall()
        cur.execute("""
            SELECT c.name, c.rules_text, k.role, pile.name AS trait_pile FROM gamekingdomcards k
            JOIN cards c ON c.card_id = k.card_id LEFT JOIN cards pile ON pile.card_id = k.trait_pile_card_id
            WHERE k.game_id = %s;
        """, (game_id,))
        kingdom = cur.fetchall()
        cur.execute(f"""
            SELECT e.event_id, e.player_id, e.active_player_id, e.turn_number, e.extra_turn, e.action_type, e.quantity,
                   e.from_zone, c.name AS card, c.rules_text AS kind, c.is_action, c.is_treasure, c.is_victory,
                   cause.name AS cause, COALESCE(deck.change, 0) AS change
            FROM gameevents e LEFT JOIN cards c ON c.card_id = e.card_id
            LEFT JOIN cards cause ON cause.card_id = e.cause_card_id
            LEFT JOIN ({DECK_CHANGES_SQL}) deck ON deck.event_id = e.event_id
            WHERE e.game_id = %(game)s ORDER BY e.event_id;
        """, {'game': game_id})
        events = [dict(row) for row in cur.fetchall()]
        if not events:
            return f"No events are recorded for {game_id}, so there is nothing to check."
        cur.execute("""
            SELECT h.turn_number, h.player_id, h.extra_turn, c.name, h.quantity FROM turnstartinghands h
            JOIN cards c ON c.card_id = h.card_id WHERE h.game_id = %s;
        """, (game_id,))
        hands = {}
        for turn, player_id, extra, name, quantity in cur.fetchall():
            hand = hands.setdefault((turn, player_id, extra), {})
            hand[name] = hand.get(name, 0) + quantity

        check = GameCheck(events, {row['player_id']: row['first_name'] for row in roster},
                          {row['player_id']: row['seat_order'] for row in roster}, kingdom)
        check.find_missing_turns(cur, game_id)
        check.check_ownership(STARTING_DECK)
        check.check_piles()
        check.check_turns()
        check.check_in_play(cur, game_id, hands)
        check.check_kingdom()
        if any(event['action_type'] == "CALL" for event in events):
            check.check_mats(count_tavern_mats(cur, game_id))
        if game['winning_score'] is None:
            return f"{check.summary(game_id)}\n\nThe game has no final results yet, so scores and decks were not checked."

        players = {row['player_id'] for row in roster}
        cur.execute("SELECT player_id, card_id, count FROM finaldeckcomposition WHERE game_id = %s;", (game_id,))
        saved = {}
        for player_id, card_id, quantity in cur.fetchall():
            saved.setdefault(player_id, {})[card_id] = quantity
        calculated = calculate_final_decks(cur, game_id, players)
        cur.execute("SELECT card_id, name FROM cards WHERE card_id = ANY(%s);",
                    (list({card_id for decks in (saved, calculated) for deck in decks.values() for card_id in deck}),))
        card_names = dict(cur.fetchall())

        def by_name(decks):
            named = {player_id: {} for player_id in decks}
            for player_id, deck in decks.items():
                for card_id, quantity in deck.items():
                    name = card_names.get(card_id, card_id)
                    named[player_id][name] = named[player_id].get(name, 0) + quantity
            return named
        scores = {row['player_id']: row['score'] for row in roster if row['score'] is not None}
        problems = find_score_problems(cur, game_id, scores, {p: deck for p, deck in saved.items() if p in scores},
                                       {p: deck for p, deck in calculated.items() if p in scores and p not in saved})
        check.check_results(scores, by_name(saved), by_name(calculated), problems)
        return check.summary(game_id)
    return run_analysis(None, analyze)


@mcp.tool()
def add_game_note(game_id: str, note: str) -> str:
    """Appends a game note, e.g. 'Turns 1-2 observed; Turns 3-10 simulated'.

    Notes label context only and do not affect statistics. To leave a whole game out of
    statistics, the user can have it marked with set_test_game. Do not replace existing
    notes or invent provenance.
    """
    if not note.strip():
        return "No changes made: note must not be blank."
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE games SET notes = CONCAT_WS(E'\\n', NULLIF(notes, ''), %s)
                WHERE game_id = %s;
            """, (note.strip(), game_id))
            if cur.rowcount != 1:
                raise ValueError(f"Game {game_id} was not found.")
        conn.commit()
        return f"Added note to {game_id}. Notes do not affect statistics; only marking a test game with set_test_game does."
    except Exception as e:
        conn.rollback()
        return f"Failed to add note: {e}"
    finally:
        conn.close()


@mcp.tool()
def get_game_notes(game_id: str) -> str:
    """Retrieves whether a game is a test game, whether it uses Platinum and Colony, which piles its Traits
    are on, and its context notes.

    Notes include any simulation labels. Consult before interpreting a game's history; absence of a simulation note
    does not prove events were observed. Notes do not affect statistics, but statistics leave test games out.
    """
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT notes, uses_platinum_colony, is_test FROM games WHERE game_id = %s;", (game_id,))
            row = cur.fetchone()
            traits = find_trait_piles(cur, game_id) if row else {}
        if not row:
            return f"Game {game_id} was not found."
        piles = "".join(f"\n{trait} is on {pile or 'a pile that was not recorded'}." for trait, pile in traits.items())
        test = f"{TEST_GAME_TEXT}\n" if row[2] else ""
        return f"{test}{describe_platinum_colony(row[1])}{piles}\n{row[0] or 'No notes recorded.'}"
    finally:
        conn.close()


if __name__ == "__main__":
    mcp.run(transport="stdio")