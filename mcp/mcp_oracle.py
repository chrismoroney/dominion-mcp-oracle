from fastmcp import FastMCP
import psycopg2
from psycopg2.extras import DictCursor
import os
import re
from pydantic import BaseModel, Field

# Initialize FastMCP Server
mcp = FastMCP("Dominion Oracle")

# Securely grab your Neon connection string from environment variables
DATABASE_URL = os.environ.get("DATABASE_URL")

def get_db_connection():
    return psycopg2.connect(DATABASE_URL, cursor_factory=DictCursor)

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

def resolve_card_id(cur, card_identifier: str) -> str:
    """Resolve an explicit coded ID first, otherwise an unambiguous card name.

    Legacy rows with name-based IDs are never selected. Ambiguous names require
    an explicit card ID instead of silently choosing one expansion's card.
    """
    identifier = card_identifier.strip()
    cur.execute("""
        SELECT card_id FROM cards
        WHERE card_id ~ '^[A-Za-z]+[0-9]+$' AND LOWER(card_id) = LOWER(%s);
    """, (identifier,))
    rows = cur.fetchall()
    if not rows:
        cur.execute("""
            SELECT card_id FROM cards
            WHERE card_id ~ '^[A-Za-z]+[0-9]+$' AND LOWER(name) = LOWER(%s);
        """, (identifier,))
        rows = cur.fetchall()
    if not rows:
        raise ValueError(f"Card '{identifier}' has no registered coded ID. Register it with its official ID; do not invent one.")
    if len(rows) > 1:
        raise ValueError(f"Card '{identifier}' is ambiguous; supply an explicit card ID.")
    return rows[0][0]

# ==========================================
# READ TOOLS (Analytics)
# ==========================================

@mcp.tool()
def get_player_stats(player_identifier: str) -> str:
    """Retrieves stats for games with recorded placements. Includes simulated games;
    check game notes for provenance. Accepts player name, alias or ID.
    """
    conn = get_db_connection()
    cur = conn.cursor()
    actual_player_id = resolve_player_id(cur, player_identifier)
    
    query = "SELECT COUNT(*) as games_played, COUNT(CASE WHEN placement = 1 THEN 1 END) as wins, AVG(score) as avg_score FROM gameplayers WHERE player_id = %s AND placement IS NOT NULL;"
    cur.execute(query, (actual_player_id,))
    row = cur.fetchone()
    cur.close()
    conn.close()
    
    if not row or row['games_played'] == 0:
        return f"No data found for player {actual_player_id}."
        
    win_rate = (row['wins'] / row['games_played']) * 100
    return f"Player {actual_player_id} Stats:\n- Games Played: {row['games_played']}\n- Wins: {row['wins']} ({win_rate:.1f}% Win Rate)\n- Avg Score: {format(row['avg_score'], '.1f') if row['avg_score'] is not None else 'unknown'} VP"

class RecordedEvent(BaseModel):
    """A reported event, not a rules-validated move."""
    action_type: str = Field(min_length=1)
    card_identifier: str = Field(min_length=1)
    quantity: int = Field(gt=0)


def has_recorded_order(cur) -> bool:
    cur.execute("""
        SELECT EXISTS (
            SELECT 1 FROM pg_attribute
            WHERE attrelid = 'gameevents'::regclass
              AND attname = 'recorded_order' AND NOT attisdropped
        );
    """)
    return bool(cur.fetchone()[0])


@mcp.tool()
def get_turn_log(game_id: str, turn_number: int) -> str:
    """Retrieves events in insertion sequence after the event-order migration.

    Existing rows numbered by the migration are not verified chronological history.
    Sequence reflects supplied order, never a rules-based reordering of actions.
    """
    conn = get_db_connection()
    cur = conn.cursor()
    ordered = has_recorded_order(cur)
    query = "SELECT player_id, action_type, card_id, quantity FROM gameevents WHERE game_id = %s AND turn_number = %s"
    if ordered:
        query += " ORDER BY recorded_order"
    query += ";"
    cur.execute(query, (game_id, turn_number))
    rows = cur.fetchall()
    cur.close()
    conn.close()
    
    if not rows:
        return f"No events found for {game_id} on Turn {turn_number}."
        
    log_output = f"--- Activity for {game_id}, Turn {turn_number} ---\n"
    if ordered:
        log_output += "Insertion order (pre-migration events may not be chronological).\n"
    else:
        log_output += "WARNING: order is unspecified. Apply migrations/001_game_event_order.sql.\n"
    current_player = None
    for row in rows:
        if row['player_id'] != current_player:
            current_player = row['player_id']
            log_output += f"\nPlayer {current_player}:\n"
        card_name = row['card_id'] if row['card_id'] else "Nothing"
        log_output += f"  - {row['action_type']}: {row['quantity']}x {card_name}\n"
    return log_output

# ==========================================
# WRITE TOOLS (Data Entry & Setup)
# ==========================================

@mcp.tool()
def log_complete_turn(game_id: str, player_identifier: str, turn_number: int, 
                      starting_hand: dict[str, int], played_cards: dict[str, int], 
                      buys: dict[str, int], mid_turn_draws: list[str] = None,
                      auto_cleanup: bool = True) -> str:
    """
    Orchestrates logging an entire active turn sequence for a player.
    Logs starting hand, explicit plays, intermediate card DRAWS from actions, buys, 
    and automatically calculates unplayed cards as CLEANUP events.
    
    Groups inserts: Action PLAYS -> DRAWs -> Treasure PLAYS -> BUYS -> CLEANUP.
    Set auto_cleanup=False for turns with trash/discard effects, then record actual
    CLEANUP and other events explicitly with log_game_event. This records reports;
    it does not validate Dominion rules.
    """
    conn = get_db_connection()
    cur = conn.cursor()
    
    try:
        actual_player_id = resolve_player_id(cur, player_identifier)
        
        # 1. Log the starting hand state
        for card_name, quantity in starting_hand.items():
            actual_card_id = resolve_card_id(cur, card_name)
            cur.execute("""
                INSERT INTO turnstartinghands (game_id, player_id, turn_number, card_id, quantity) 
                VALUES (%s, %s, %s, %s, %s);
            """, (game_id, actual_player_id, turn_number, actual_card_id, quantity))

        # Core Fix: Separate treasures from explicit action input payloads
        treasures_to_ignore = {"Copper", "Silver", "Gold"}
        filtered_played_cards = {k: v for k, v in played_cards.items() if k not in treasures_to_ignore}

        # 2. FIRST: Log explicit action card plays
        for card_name, quantity in filtered_played_cards.items():
            if quantity <= 0: continue
            actual_card_id = resolve_card_id(cur, card_name)
            cur.execute("""
                INSERT INTO gameevents (game_id, player_id, turn_number, action_type, card_id, quantity) 
                VALUES (%s, %s, %s, 'PLAY', %s, %s);
            """, (game_id, actual_player_id, turn_number, actual_card_id, quantity))

        # 3. SECOND: Log immediate mid-turn action card DRAWS chronologically right after actions
        leftovers = starting_hand.copy()
        if mid_turn_draws:
            for card_name in mid_turn_draws:
                actual_card_id = resolve_card_id(cur, card_name)
                cur.execute("""
                    INSERT INTO gameevents (game_id, player_id, turn_number, action_type, card_id, quantity) 
                    VALUES (%s, %s, %s, 'DRAW', %s, %s);
                """, (game_id, actual_player_id, turn_number, actual_card_id, 1))
                
                # Add newly drawn cards into hand inventory so math tracks their subsequent play or cleanup
                if card_name in leftovers:
                    leftovers[card_name] += 1
                else:
                    leftovers[card_name] = 1

        # Deduct used action cards from hand inventory tracking
        for card_name, played_qty in filtered_played_cards.items():
            if card_name in leftovers:
                leftovers[card_name] -= played_qty

        # Math prep: Look up total purchase cost from the DB schema
        total_coins_needed = 0
        for card_name, buy_qty in buys.items():
            actual_buy_card_id = resolve_card_id(cur, card_name)
            cur.execute("SELECT cost_coin FROM cards WHERE card_id = %s;", (actual_buy_card_id,))
            cost_row = cur.fetchone()
            card_cost = cost_row['cost_coin'] if cost_row and cost_row['cost_coin'] is not None else 0
            total_coins_needed += card_cost * buy_qty

        # Math prep: Offset cost by virtual coins generated from played action cards
        virtual_coins = 0
        cur.execute("""
            SELECT column_name FROM information_schema.columns 
            WHERE table_name='cards' AND column_name='plus_coin';
        """)
        has_plus_coin = cur.fetchone() is not None

        if has_plus_coin:
            for card_name, play_qty in filtered_played_cards.items():
                if play_qty <= 0: continue
                actual_play_id = resolve_card_id(cur, card_name)
                cur.execute("SELECT plus_coin FROM cards WHERE card_id = %s;", (actual_play_id,))
                coin_row = cur.fetchone()
                if coin_row and coin_row['plus_coin']:
                    virtual_coins += coin_row['plus_coin'] * play_qty

        total_coins_needed = max(0, total_coins_needed - virtual_coins)

        # 4. THIRD: Process and log physical Treasures needed to fund the balance
        treasure_values = {"Gold": 3, "Silver": 2, "Copper": 1}
        for t_card in ["Gold", "Silver", "Copper"]:
            if total_coins_needed <= 0: break
            if t_card in leftovers and leftovers[t_card] > 0:
                val = treasure_values[t_card]
                available = leftovers[t_card]
                
                needed = (total_coins_needed + val - 1) // val
                used = min(available, needed)
                
                if used > 0:
                    actual_t_id = resolve_card_id(cur, t_card)
                    cur.execute("""
                        INSERT INTO gameevents (game_id, player_id, turn_number, action_type, card_id, quantity) 
                        VALUES (%s, %s, %s, 'PLAY', %s, %s);
                    """, (game_id, actual_player_id, turn_number, actual_t_id, used))
                    
                    leftovers[t_card] -= used
                    total_coins_needed -= (used * val)

        # 5. FOURTH: Log purchases (BUY)
        for card_name, quantity in buys.items():
            if quantity <= 0: continue
            actual_card_id = resolve_card_id(cur, card_name)
            cur.execute("""
                INSERT INTO gameevents (game_id, player_id, turn_number, action_type, card_id, quantity) 
                VALUES (%s, %s, %s, 'BUY', %s, %s);
            """, (game_id, actual_player_id, turn_number, actual_card_id, quantity))

        # 6. FIFTH: Explicitly log whatever remains untouched as CLEANUP
        for card_name, remaining_qty in leftovers.items():
            if auto_cleanup and remaining_qty > 0:
                actual_card_id = resolve_card_id(cur, card_name)
                cur.execute("""
                    INSERT INTO gameevents (game_id, player_id, turn_number, action_type, card_id, quantity) 
                    VALUES (%s, %s, %s, 'CLEANUP', %s, %s);
                """, (game_id, actual_player_id, turn_number, actual_card_id, remaining_qty))

        conn.commit()
        return f"Successfully logged full Turn {turn_number} for {actual_player_id}."
        
    except Exception as e:
        conn.rollback()
        return f"Failed to log complete turn: {e}"
    finally:
        cur.close()
        conn.close()

@mcp.tool()
def log_game_event(game_id: str, player_identifier: str, turn_number: int, action_type: str, card_identifier: str, quantity: int) -> str:
    """Logs an individual discrete game action (e.g. out-of-turn DISCARD events)."""
    conn = get_db_connection()
    cur = conn.cursor()
    actual_player_id = resolve_player_id(cur, player_identifier)
    try:
        actual_card_id = resolve_card_id(cur, card_identifier)
        normalized_action = action_type.strip().upper()
        
        cur.execute("INSERT INTO gameevents (game_id, player_id, turn_number, action_type, card_id, quantity) VALUES (%s, %s, %s, %s, %s, %s);", 
                    (game_id, actual_player_id, turn_number, normalized_action, actual_card_id, quantity))
        conn.commit()
        return f"Successfully logged {normalized_action} for {actual_player_id}."
    except Exception as e:
        conn.rollback()
        return f"Failed to log event: {e}"
    finally:
        cur.close()
        conn.close()

@mcp.tool()
def log_ordered_events(game_id: str, player_identifier: str, turn_number: int,
                       events: list[RecordedEvent]) -> str:
    """Appends reported events in exactly the supplied order, atomically.

    Use for interleaved PLAY/DRAW sequences, treasures, BUY, TRASH, REVEAL and
    CLEANUP. No treasure or cleanup inference and no game-rule checking. Do not
    also submit the same events through log_complete_turn. Requires the event-order
    migration. Appends to existing events; cannot insert before earlier events.
    Repeating a request inserts duplicates. Starting hands are logged separately.
    """
    if not events:
        return "No events supplied; nothing recorded."
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            if not has_recorded_order(cur):
                raise ValueError("Apply migrations/001_game_event_order.sql before using ordered events.")
            # Serializes batches from this tool for the same game and turn.
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s));", (f"{game_id}:{turn_number}",))
            player_id = resolve_player_id(cur, player_identifier)
            for event in events:
                card_id = resolve_card_id(cur, event.card_identifier)
                action = event.action_type.strip().upper()
                if not action:
                    raise ValueError("Action type must not be blank.")
                cur.execute("""
                    INSERT INTO gameevents
                        (game_id, player_id, turn_number, action_type, card_id, quantity)
                    VALUES (%s, %s, %s, %s, %s, %s);
                """, (game_id, player_id, turn_number, action, card_id, event.quantity))
        conn.commit()
        return f"Recorded {len(events)} ordered events for {player_id} in {game_id}, Turn {turn_number}."
    except Exception as e:
        conn.rollback()
        return f"Failed to log ordered events: {e}"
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
def start_smart_game(player_names: list[str], expansion_set: str = "Base", notes: str = "",
                     new_players: list[str] | None = None) -> str:
    """Starts a new game for registered players, matched by alias, first name or ID.

    If any name is not recognized, nothing is created and the known players are
    returned. Ask the user whether each unrecognized name is a typo or nickname for
    an existing player, or someone new. Only after the user confirms a person is
    new, call again listing that name in both player_names and new_players. Never
    fill in new_players without the user's confirmation.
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
            cur.execute("INSERT INTO games (game_id, expansion_set, notes) VALUES (%s, %s, %s);", (new_game_id, expansion_set, notes))
            for player_id, name in to_register:
                cur.execute("INSERT INTO players (player_id, first_name) VALUES (%s, %s);", (player_id, name))
            for player_id in roster:
                cur.execute("INSERT INTO gameplayers (game_id, player_id) VALUES (%s, %s);", (new_game_id, player_id))
        conn.commit()
        registered = f" Registered new player(s): {', '.join(name for _, name in to_register)}." if to_register else ""
        return f"Successfully started game {new_game_id}.{registered}"
    except Exception as e:
        if conn is not None:
            conn.rollback()
        return f"Error: {e}"
    finally:
        if conn is not None:
            conn.close()

@mcp.tool()
def set_kingdom_cards(game_id: str, kingdom_cards: list[str]) -> str:
    """Logs the 10 Kingdom cards using strict card_id validation."""
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            for card_name in kingdom_cards:
                valid_id = resolve_card_id(cur, card_name)
                cur.execute("INSERT INTO gamekingdomcards (game_id, card_id) VALUES (%s, %s);", (game_id, valid_id))
        conn.commit()
        return f"Successfully logged {len(kingdom_cards)} kingdom cards for {game_id}."
    except Exception as e:
        return f"Error: {e}"
    finally:
        if conn: conn.close()

@mcp.tool()
def log_starting_hand(game_id: str, player_identifier: str, turn_number: int, hand: dict) -> str:
    """Logs the hand using the card resolver for every card in the dict."""
    try:
        conn = get_db_connection()
        with conn.cursor() as cur:
            actual_player_id = resolve_player_id(cur, player_identifier)
            for card_name, quantity in hand.items():
                actual_card_id = resolve_card_id(cur, card_name)
                cur.execute("INSERT INTO turnstartinghands (game_id, player_id, turn_number, card_id, quantity) VALUES (%s, %s, %s, %s, %s);", 
                            (game_id, actual_player_id, turn_number, actual_card_id, quantity))
        conn.commit()
        return f"Successfully logged starting hand for {actual_player_id}."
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
                      action_type: str, card_identifier: str, quantity: int) -> str:
    """Removes one incorrectly recorded event matching all supplied fields exactly.

    Inspect get_turn_log first. Use only to correct a reported recording mistake,
    never to enforce game rules. Refuses ambiguous matches; does not change hands
    or other events. This permanently removes the row (no audit history).
    """
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            player_id = resolve_player_id(cur, player_identifier)
            card_id = resolve_card_id(cur, card_identifier)
            # ctid is used only within this locked transaction, never as a public ID.
            cur.execute("""
                SELECT ctid::text FROM gameevents
                WHERE game_id = %s AND player_id = %s AND turn_number = %s
                  AND action_type = %s AND card_id = %s AND quantity = %s
                FOR UPDATE;
            """, (game_id, player_id, turn_number, action_type.strip().upper(), card_id, quantity))
            matches = cur.fetchall()
            if len(matches) != 1:
                conn.rollback()
                return f"No changes made: expected one matching event, found {len(matches)}."
            cur.execute("DELETE FROM gameevents WHERE ctid = %s::tid;", (matches[0][0],))
            if cur.rowcount != 1:
                raise ValueError("Event changed before removal; retry after inspecting the log.")
        conn.commit()
        return f"Removed one {action_type.strip().upper()} event for {player_id} in {game_id}, Turn {turn_number}."
    except Exception as e:
        conn.rollback()
        return f"Failed to remove event: {e}"
    finally:
        conn.close()


@mcp.tool()
def finish_game(game_id: str, winner_identifier: str,
                final_scores: dict[str, int], placements: dict[str, int]) -> str:
    """Records reported final scores, placements and a single winner atomically.

    Supply every registered player in both dictionaries, using names, aliases or
    IDs as keys. Does not calculate scores or judge legality. Requires one player
    in first place because games.winner_id stores a single winner. Can be called
    again with complete corrected results; identical calls do not add rows.
    """
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT game_id FROM games WHERE game_id = %s FOR UPDATE;", (game_id,))
            if not cur.fetchone():
                raise ValueError(f"Game {game_id} was not found.")
            cur.execute("SELECT player_id FROM gameplayers WHERE game_id = %s FOR UPDATE;", (game_id,))
            roster = {row[0] for row in cur.fetchall()}
            scores = {}
            ranks = {}
            for values, resolved in ((final_scores, scores), (placements, ranks)):
                for identifier, value in values.items():
                    if type(value) is not int:
                        raise ValueError("Scores and placements must be integers.")
                    player_id = resolve_player_id(cur, identifier)
                    if player_id in resolved:
                        raise ValueError(f"Multiple identifiers refer to {player_id}.")
                    resolved[player_id] = value
            if not roster or set(scores) != roster or set(ranks) != roster:
                raise ValueError("Provide scores and placements for exactly all players in this game.")
            if any(rank < 1 for rank in ranks.values()):
                raise ValueError("Placements must be positive integers.")
            winner_id = resolve_player_id(cur, winner_identifier)
            if {pid for pid, rank in ranks.items() if rank == 1} != {winner_id}:
                raise ValueError("Reported winner must be the only player with placement 1; tied winners are not supported.")
            for player_id in sorted(roster):
                cur.execute("""
                    UPDATE gameplayers SET score = %s, placement = %s
                    WHERE game_id = %s AND player_id = %s;
                """, (scores[player_id], ranks[player_id], game_id, player_id))
            cur.execute("UPDATE games SET winner_id = %s, winning_score = %s WHERE game_id = %s;",
                        (winner_id, scores[winner_id], game_id))
        conn.commit()
        return f"Recorded final results for {game_id}: winner {winner_id}, {scores[winner_id]} VP."
    except Exception as e:
        conn.rollback()
        return f"Failed to finish game: {e}"
    finally:
        conn.close()


@mcp.tool()
def add_game_note(game_id: str, note: str) -> str:
    """Appends a game note, e.g. 'Turns 1-2 observed; Turns 3-10 simulated'.

    Notes label context only; simulated events are NOT automatically excluded
    from statistics. Do not replace existing notes or invent provenance.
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
        return f"Added note to {game_id}. Simulated events remain included in statistics."
    except Exception as e:
        conn.rollback()
        return f"Failed to add note: {e}"
    finally:
        conn.close()


@mcp.tool()
def get_game_notes(game_id: str) -> str:
    """Retrieves game context notes, including any recorded simulation labels.

    Consult before interpreting a game's history; absence of a simulation note
    does not prove events were observed. Notes do not filter statistics.
    """
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT notes FROM games WHERE game_id = %s;", (game_id,))
            row = cur.fetchone()
        return (row[0] or "No notes recorded.") if row else f"Game {game_id} was not found."
    finally:
        conn.close()


if __name__ == "__main__":
    mcp.run(transport="stdio")