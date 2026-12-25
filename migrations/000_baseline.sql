-- The schema as it was before migration 001. Only for creating a new, empty database:
-- apply every file in migrations/ in name order. An existing database already has this.
BEGIN;

CREATE TABLE players (
    player_id VARCHAR(20) PRIMARY KEY,
    first_name VARCHAR(50) NOT NULL,
    last_name VARCHAR(50),
    join_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE player_aliases (
    alias VARCHAR(50) PRIMARY KEY,
    player_id VARCHAR(20) REFERENCES players(player_id)
);

CREATE TABLE cards (
    card_id VARCHAR(20) PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    expansion VARCHAR(50) NOT NULL,
    cost_coin INTEGER DEFAULT 0,
    cost_potion INTEGER DEFAULT 0,
    cost_debt INTEGER DEFAULT 0,
    is_action BOOLEAN DEFAULT FALSE,
    is_treasure BOOLEAN DEFAULT FALSE,
    is_victory BOOLEAN DEFAULT FALSE,
    is_attack BOOLEAN DEFAULT FALSE,
    is_reaction BOOLEAN DEFAULT FALSE,
    rules_text TEXT,
    plus_coin INTEGER DEFAULT 0
);

CREATE TABLE games (
    game_id VARCHAR(20) PRIMARY KEY,
    date_played TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    expansion_set VARCHAR(100),
    winner_id VARCHAR(20),
    winning_score INTEGER,
    notes TEXT
);

CREATE TABLE gameplayers (
    game_id VARCHAR(20) REFERENCES games(game_id),
    player_id VARCHAR(20) REFERENCES players(player_id),
    placement INTEGER,
    score INTEGER DEFAULT 3,
    PRIMARY KEY (game_id, player_id)
);

CREATE TABLE gamekingdomcards (
    game_id VARCHAR(20) REFERENCES games(game_id),
    card_id VARCHAR(20) REFERENCES cards(card_id),
    PRIMARY KEY (game_id, card_id)
);

CREATE TABLE gameevents (
    event_id SERIAL PRIMARY KEY,
    game_id VARCHAR(20) REFERENCES games(game_id),
    player_id VARCHAR(20) REFERENCES players(player_id),
    turn_number INTEGER,
    action_type VARCHAR(20),
    card_id VARCHAR(20),
    quantity INTEGER DEFAULT 1
);

CREATE TABLE turnstartinghands (
    game_id VARCHAR(20) REFERENCES games(game_id),
    player_id VARCHAR(20) REFERENCES players(player_id),
    turn_number INTEGER,
    card_id VARCHAR(20) REFERENCES cards(card_id),
    quantity INTEGER,
    PRIMARY KEY (game_id, player_id, turn_number, card_id)
);

CREATE TABLE finaldeckcomposition (
    game_id VARCHAR(20),
    player_id VARCHAR(20),
    card_id VARCHAR(20),
    count INTEGER
);

COMMIT;
