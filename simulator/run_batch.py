"""Plays one batch of simulated games and records them through the tracker's own tools.

    venv/bin/python simulator/run_batch.py 3            # batch 3 of 10: games 41 to 60
    venv/bin/python simulator/run_batch.py 3 --dry-run  # play them, record nothing

Every game has all five players and uses Platinum and Colony, and is marked as a test game. Batches can run at the same time. Running a batch again
records only the games that are missing, and nothing is ever deleted.
"""
import argparse
import importlib.util
import os
import random
import re
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import psycopg2
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).parent))

# Change this to play a new set of games. Ones recorded under another number are left alone.
SERIES_SEED = 20270102
BATCHES = 10
PAUSES = (1, 3, 8, 20)
oracle = None


class Problem(Exception):
    pass


def find_env_file() -> Path:
    """This checkout's .env, or the main checkout's: a git worktree does not get a copy."""
    found = [ROOT / '.env']
    git = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', '--path-format=absolute', '--git-common-dir'],
                         capture_output=True, text=True)
    if git.returncode == 0:
        found.append(Path(git.stdout.strip()).parent / '.env')
    for path in found:
        if path.is_file():
            return path
    raise Problem('No .env file was found. Pass one with --env.')


def read_database_url(env_file: Path) -> str:
    # Never the shell's DATABASE_URL, which may name another database.
    url = dotenv_values(env_file).get('DATABASE_URL') if env_file.is_file() else None
    if not url:
        raise Problem(f'{env_file} has no DATABASE_URL.')
    return url


def load_oracle(url: str):
    """Loads the tracker, keeping one database connection open per process."""
    global oracle
    spec = importlib.util.spec_from_file_location('mcp_oracle', ROOT / 'mcp' / 'mcp_oracle.py')
    oracle = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(oracle)
    oracle.DATABASE_URL = url
    connect, kept = oracle.get_db_connection, {}

    class Kept:
        """Hands the connection back instead of closing it, without anything left uncommitted."""
        def __init__(self, conn):
            self.conn = conn

        def __getattr__(self, name):
            return getattr(self.conn, name)

        def __enter__(self):
            return self.conn.__enter__()

        def __exit__(self, *details):
            return self.conn.__exit__(*details)

        def close(self):
            try:
                self.conn.rollback()
                # The report tools make their connection read-only.
                self.conn.set_session(isolation_level='DEFAULT', readonly=False, autocommit=False)
            except psycopg2.Error:
                self.conn.close()

    def get_connection():
        if 'conn' not in kept or kept['conn'].closed:
            for pause in (*PAUSES, None):
                try:
                    kept['conn'] = connect()
                    break
                except psycopg2.OperationalError:
                    if pause is None:
                        raise
                    time.sleep(pause + random.random())
        return Kept(kept['conn'])

    oracle.get_db_connection = get_connection


def call(tool: str, **arguments) -> str:
    function = getattr(oracle, tool)
    return getattr(function, 'fn', function)(**arguments)


def query(sql: str, values=()) -> list:
    conn = oracle.get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, values)
            return [tuple(row) for row in cur.fetchall()]
    finally:
        conn.close()


def get_label(number: int) -> str:
    return f'Adventures series {SERIES_SEED}, game {number}.'


def find_recorded(number: int) -> tuple[str | None, list[str]]:
    """The finished game with this number, if any, and the IDs of unfinished tries."""
    rows = query("""
        SELECT g.game_id, EXISTS (SELECT 1 FROM gameplayers p WHERE p.game_id = g.game_id AND p.score IS NOT NULL)
        FROM games g WHERE g.is_test AND STRPOS(g.notes, %s) = 1 ORDER BY g.game_id;
    """, (get_label(number),))
    return next((game_id for game_id, done in rows if done), None), [game_id for game_id, done in rows if not done]


def start_game(start: dict) -> str:
    for _ in range(40):
        reply = call('start_smart_game', **start)
        found = re.match(r'Successfully started game (G-\d+)', reply)
        if found:
            return found.group(1)
        # Two batches asked for the same game number: nothing was written, so ask again.
        if 'duplicate key' not in reply:
            break
        time.sleep(random.random())
    raise Problem(f'The game did not start: {reply}')


def check(game_id: str, game: dict) -> list[str]:
    """Compares what was recorded with what really happened in the simulated game."""
    problems, truth = [], game['truth']
    names = dict(query('SELECT card_id, name FROM cards;'))
    decks = {player: Counter({'Copper': 7, 'Estate': 3}) for player in truth['mats']}
    for player, card, change in query(
            f'SELECT player_id, card_id, SUM(change) FROM ({oracle.DECK_CHANGES_SQL}) changes GROUP BY 1, 2;', {'game': game_id}):
        decks[player][names[card]] += int(change)
    for player, deck in decks.items():
        if {c: n for c, n in deck.items() if n} != {c: n for c, n in game['finish']['final_decks'][player].items() if n}:
            problems.append(f'{player}: the cards recorded do not add up to the final deck.')

    conn = oracle.get_db_connection()
    try:
        with conn.cursor() as cur:
            mats = oracle.count_tavern_mats(cur, game_id)
            for player, mat in truth['mats'].items():
                if {c: n for c, n in mats.get(player, {}).items() if n} != mat:
                    problems.append(f'{player}: the Tavern mat is wrong.')
            for turn, player, extra, cards in truth['starts']:
                if oracle.count_cards_left_in_play(cur, game_id, player, turn, extra) != cards:
                    problems.append(f'{player} turn {turn}: the cards left in play are wrong.')
    finally:
        conn.close()

    lines = call('get_mats_and_tokens', game_id=game_id).splitlines()
    for player, tokens in truth['tokens'].items():
        line = next((line for line in lines if f'({player}):' in line), '')
        if any(f'{oracle.TOKENS[token]} on {pile}' not in line for token, pile in tokens.items()):
            problems.append(f'{player}: the tokens are wrong.')
        if ('face down' in line) == truth['journey'][player]:
            problems.append(f'{player}: the Journey token is wrong.')

    report = call('check_game', game_id=game_id)
    if 'Nothing wrong' not in report:
        found = [line for line in report.split('The log cannot tell')[0].splitlines() if line.startswith('  - ')]
        problems += [f'check_game: {line[4:]}' for line in found] or ([] if 'The log cannot tell' in report else [report[:300]])
    return problems


def record(number: int, game: dict) -> str:
    first_names = dict(query('SELECT player_id, first_name FROM players;'))
    notes = re.sub(r'\bP00\d\b', lambda found: first_names.get(found.group(), found.group()), game['start']['notes'])
    game_id = start_game({**game['start'], 'notes': f'{get_label(number)} {notes}'})
    try:
        reply = call('set_kingdom_cards', game_id=game_id, **game['setup'])
        if 'Success' not in reply or 'WARNING' in reply:
            raise Problem(reply)
        for tool, arguments in game['calls']:
            arguments = {**arguments, 'game_id': game_id}
            if tool == 'log_ordered_events':
                arguments['events'] = [oracle.RecordedEvent(**event) for event in arguments['events']]
            reply = call(tool, **arguments)
            if not reply.startswith(('Success', 'Recorded')):
                raise Problem(f'{tool}, turn {arguments.get("turn_number")}: {reply}')
        reply = call('finish_game', game_id=game_id, **game['finish'])
        if not reply.startswith(('Success', 'Recorded')) or 'WARNING' in reply:
            raise Problem(reply)
        problems = check(game_id, game)
    except (Problem, psycopg2.Error) as error:
        raise Problem(f'{game_id}: {error}') from error
    if problems:
        raise Problem(f'{game_id} was recorded, but: ' + ' '.join(problems[:5]))
    return game_id


def play(number: int, kingdom: dict) -> dict:
    """Plays one game. A Kingdom where nobody can ever end the game is swapped for another, always the same one."""
    import adventures
    for spare in range(6):
        if spare:
            kingdom = adventures.deal(SERIES_SEED + 10_000 * spare + number, 1)[0]
        game = adventures.play((number - 1, kingdom, SERIES_SEED + number - 1))
        if game:
            return game
    raise Problem('The simulated game never ended.')


def run_game(job: tuple) -> tuple[int, bool, str]:
    number, kingdom, url = job
    try:
        if url:
            if oracle is None:
                load_oracle(url)
            done, unfinished = find_recorded(number)
        game = play(number, kingdom)
        details = f"{game['t']} turns, {game['why']}"
        if not url:
            return number, True, f'played, not recorded: {details}'
        if done:
            problems = check(done, game)
            return number, not problems, f'already recorded as {done}' + (f", but: {' '.join(problems[:5])}" if problems else '')
        game_id = record(number, game)
        left = f" (unfinished earlier tries: {', '.join(unfinished)})" if unfinished else ''
        return number, True, f'recorded as {game_id}: {details}{left}'
    except Exception as error:
        return number, False, f'{type(error).__name__}: {error}'.replace(url or '\0', '[database]')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('batch', type=int, choices=range(1, BATCHES + 1), metavar=f'BATCH (1 to {BATCHES})')
    parser.add_argument('--games', type=int, default=20, help='games per batch; keep it the same for every batch')
    parser.add_argument('--workers', type=int, default=4, help='games recorded at the same time')
    parser.add_argument('--env', type=Path, help='the .env file that holds DATABASE_URL')
    parser.add_argument('--dry-run', action='store_true', help='play the games without recording them')
    options = parser.parse_args()
    url = None
    if not options.dry_run:
        url = read_database_url(options.env or find_env_file())
        load_oracle(url)
        ready = query("""SELECT (SELECT COUNT(*) FROM information_schema.columns
                                 WHERE table_schema = 'public' AND table_name = 'gameevents' AND column_name = 'token'),
                                (SELECT COUNT(*) FROM cards WHERE expansion = 'Adventures');""")[0]
        if ready != (1, 58):
            raise Problem('The database does not have Adventures yet: run migrations/010_adventures.sql first. Nothing was recorded.')

    import adventures
    first = (options.batch - 1) * options.games + 1
    kingdoms = adventures.deal(SERIES_SEED, BATCHES * options.games)
    jobs = [(number, kingdoms[number - 1], url) for number in range(first, first + options.games)]
    good = 0
    with ProcessPoolExecutor(options.workers) as pool:
        for number, ok, message in pool.map(run_game, jobs):
            good += ok
            print(f"{'ok  ' if ok else 'FAIL'} game {number}: {message}", flush=True)
    print(f'Batch {options.batch}: {good} of {options.games} games are fine.')
    return 0 if good == options.games else 1


if __name__ == '__main__':
    # The same seed must always play the same game, and Python shuffles set order between runs.
    if os.environ.get('PYTHONHASHSEED') != '0':
        os.execve(sys.executable, [sys.executable, *sys.argv], {**os.environ, 'PYTHONHASHSEED': '0'})
    try:
        sys.exit(main())
    except (Problem, psycopg2.Error) as error:
        print(f'Stopped: {error}', file=sys.stderr)
        sys.exit(2)
