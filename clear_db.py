"""Permanently deletes the games you name, after showing them and asking you to confirm.

    python clear_db.py G-300 G-400     delete only these games
    python clear_db.py --all           delete every game

Players, aliases and cards are never deleted.
"""
import argparse
import os
import sys

# Child tables first, so foreign keys are satisfied.
TABLES = ["finaldeckcomposition", "turnstartinghands", "gameevents",
          "gamekingdomcards", "gameplayers", "games"]


def clear_games(conn, game_ids, confirm=input):
    """Deletes the given games (every game if None). Returns how many were deleted."""
    with conn.cursor() as cur:
        cur.execute("""
            SELECT g.game_id, g.date_played::date, COUNT(e.event_id), LEFT(COALESCE(g.notes, ''), 60)
            FROM games g LEFT JOIN gameevents e ON e.game_id = g.game_id
            WHERE %s::text[] IS NULL OR g.game_id = ANY(%s::text[])
            GROUP BY g.game_id ORDER BY g.date_played;
        """, (game_ids, game_ids))
        games = cur.fetchall()
        found = [game[0] for game in games]
        missing = sorted(set(game_ids or []) - set(found))
        if missing:
            print(f"Nothing deleted. Games not found: {', '.join(missing)}")
            return 0
        if not found:
            print("There are no games to delete.")
            return 0
        for game_id, played, events, notes in games:
            print(f"  {game_id}  {played}  {events} events  {notes}")
        phrase = f"delete {len(found)}"
        if confirm(f"This cannot be undone. Type '{phrase}' to delete the games above: ").strip() != phrase:
            print("Cancelled. Nothing was deleted.")
            return 0
        for table in TABLES:
            cur.execute(f"DELETE FROM {table} WHERE game_id = ANY(%s);", (found,))
    conn.commit()
    print(f"Deleted {len(found)} game(s).")
    return len(found)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("game_ids", nargs="*", metavar="GAME_ID")
    parser.add_argument("--all", action="store_true", help="delete every game")
    args = parser.parse_args()
    if bool(args.game_ids) == args.all:
        parser.error("name the games to delete, or use --all")

    import psycopg2
    from dotenv import load_dotenv
    load_dotenv(override=True)
    db_url = os.getenv("DATABASE_URL")
    if not db_url:
        sys.exit("DATABASE_URL not found in .env file.")
    conn = psycopg2.connect(db_url)
    try:
        clear_games(conn, None if args.all else args.game_ids)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
