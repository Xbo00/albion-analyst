BEGIN IMMEDIATE;
-- Se puede recoger mercado antes de descargar el catálogo.
CREATE TABLE IF NOT EXISTS items (
    item_id TEXT PRIMARY KEY, name_es TEXT NOT NULL, tier INTEGER, enchant INTEGER,
    category TEXT, weight REAL, item_value REAL
);
CREATE INDEX IF NOT EXISTS item_name ON items(name_es);
CREATE TABLE IF NOT EXISTS recipes (
    product_id TEXT NOT NULL, kind TEXT NOT NULL, category TEXT NOT NULL,
    ingredients TEXT NOT NULL, output_qty INTEGER NOT NULL CHECK(output_qty > 0),
    base_focus REAL, PRIMARY KEY(product_id,kind)
);
CREATE TABLE IF NOT EXISTS price_snapshots (
    item_id TEXT NOT NULL, city TEXT NOT NULL, quality INTEGER NOT NULL,
    captured_at TEXT NOT NULL,
    sell_price_min INTEGER, sell_price_min_date TEXT,
    sell_price_max INTEGER, sell_price_max_date TEXT,
    buy_price_min INTEGER, buy_price_min_date TEXT,
    buy_price_max INTEGER, buy_price_max_date TEXT,
    PRIMARY KEY(item_id,city,quality,captured_at)
);
CREATE INDEX IF NOT EXISTS latest_quote ON price_snapshots(quality,item_id,city,captured_at DESC);
CREATE TABLE IF NOT EXISTS history_daily (
    item_id TEXT NOT NULL, city TEXT NOT NULL, quality INTEGER NOT NULL,
    timestamp TEXT NOT NULL, avg_price REAL NOT NULL, item_count INTEGER NOT NULL,
    PRIMARY KEY(item_id,city,quality,timestamp)
);
CREATE INDEX IF NOT EXISTS daily_time ON history_daily(quality,timestamp);
CREATE TABLE IF NOT EXISTS history_hourly (
    item_id TEXT NOT NULL, city TEXT NOT NULL, quality INTEGER NOT NULL,
    timestamp TEXT NOT NULL, avg_price REAL NOT NULL, item_count INTEGER NOT NULL,
    PRIMARY KEY(item_id,city,quality,timestamp)
);
CREATE INDEX IF NOT EXISTS hourly_time ON history_hourly(quality,timestamp);
CREATE TABLE IF NOT EXISTS gold_history (
    timestamp TEXT PRIMARY KEY, price INTEGER NOT NULL CHECK(price>0)
);
CREATE TABLE IF NOT EXISTS collector_runs (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, started_at TEXT NOT NULL,
    finished_at TEXT, status TEXT NOT NULL, details TEXT
);
CREATE TABLE IF NOT EXISTS user_profile (
    name TEXT PRIMARY KEY, payload TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS unique_active ON user_profile(active) WHERE active=1;
PRAGMA user_version=1;
COMMIT;
