import json
import sqlite3
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "sampark.db"


def get_connection():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    return connection


def _ensure_experiment_step_columns(connection):
    columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(experiment_steps)")
    }
    migrations = {
        "packets_sent": "INTEGER NOT NULL DEFAULT 0",
        "packets_received": "INTEGER NOT NULL DEFAULT 0",
        "valid_responses": "INTEGER NOT NULL DEFAULT 0",
        "timeouts": "INTEGER NOT NULL DEFAULT 0",
        "connection_errors": "INTEGER NOT NULL DEFAULT 0",
        "invalid_responses": "INTEGER NOT NULL DEFAULT 0",
        "dropped_packets": "INTEGER NOT NULL DEFAULT 0",
        "error_count": "INTEGER NOT NULL DEFAULT 0",
    }
    for name, column_type in migrations.items():
        if name not in columns:
            connection.execute(
                f"ALTER TABLE experiment_steps ADD COLUMN {name} {column_type}"
            )


def init_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with get_connection() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS experiments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL,
                progress INTEGER NOT NULL DEFAULT 0,
                client_count INTEGER NOT NULL,
                requests_per_client INTEGER NOT NULL,
                payload_size INTEGER NOT NULL,
                protocol TEXT NOT NULL,
                traffic_condition TEXT NOT NULL,
                delay_ms INTEGER NOT NULL DEFAULT 0,
                packet_drop_percent INTEGER NOT NULL DEFAULT 0,
                rate_limit_per_second INTEGER NOT NULL DEFAULT 0,
                max_response_ms INTEGER NOT NULL DEFAULT 250,
                min_success_percent INTEGER NOT NULL DEFAULT 95,
                result_json TEXT,
                error TEXT
            );

            CREATE TABLE IF NOT EXISTS experiment_steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                experiment_id INTEGER NOT NULL,
                client_count INTEGER NOT NULL,
                average_response_ms REAL,
                throughput_per_user_mbps REAL,
                packet_delivery_ratio_percent REAL,
                service_success_percent REAL,
                requests_sent INTEGER NOT NULL,
                requests_received INTEGER NOT NULL,
                duration_seconds REAL NOT NULL,
                passed INTEGER NOT NULL DEFAULT 0,
                packets_sent INTEGER NOT NULL DEFAULT 0,
                packets_received INTEGER NOT NULL DEFAULT 0,
                valid_responses INTEGER NOT NULL DEFAULT 0,
                timeouts INTEGER NOT NULL DEFAULT 0,
                connection_errors INTEGER NOT NULL DEFAULT 0,
                invalid_responses INTEGER NOT NULL DEFAULT 0,
                dropped_packets INTEGER NOT NULL DEFAULT 0,
                error_count INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (experiment_id) REFERENCES experiments(id)
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                display_name TEXT NOT NULL,
                message TEXT NOT NULL,
                request_id TEXT NOT NULL,
                response TEXT NOT NULL
            );
            """
        )
        _ensure_experiment_step_columns(connection)


def create_experiment(config, created_at):
    with get_connection() as connection:
        cursor = connection.execute(
            """
            INSERT INTO experiments (
                created_at, status, progress, client_count, requests_per_client,
                payload_size, protocol, traffic_condition, delay_ms,
                packet_drop_percent, rate_limit_per_second, max_response_ms,
                min_success_percent
            ) VALUES (?, 'queued', 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                created_at,
                config["client_count"],
                config["requests_per_client"],
                config["payload_size"],
                config["protocol"],
                config["traffic_condition"],
                config["delay_ms"],
                config["packet_drop_percent"],
                config["rate_limit_per_second"],
                config["max_response_ms"],
                config["min_success_percent"],
            ),
        )
        return cursor.lastrowid


def update_experiment(experiment_id, status, progress, result=None, error=None):
    result_json = json.dumps(result) if result is not None else None
    with get_connection() as connection:
        connection.execute(
            """
            UPDATE experiments
            SET status = ?, progress = ?, result_json = COALESCE(?, result_json), error = ?
            WHERE id = ?
            """,
            (status, progress, result_json, error, experiment_id),
        )


def save_experiment_steps(experiment_id, steps):
    with get_connection() as connection:
        connection.executemany(
            """
            INSERT INTO experiment_steps (
                experiment_id, client_count, average_response_ms,
                throughput_per_user_mbps, packet_delivery_ratio_percent,
                service_success_percent, requests_sent, requests_received,
                duration_seconds, passed, packets_sent, packets_received,
                valid_responses, timeouts, connection_errors,
                invalid_responses, dropped_packets, error_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    experiment_id,
                    step["client_count"],
                    step["average_response_ms"],
                    step["throughput_per_user_mbps"],
                    step["packet_delivery_ratio_percent"],
                    step["service_success_percent"],
                    step["requests_sent"],
                    step["requests_received"],
                    step["duration_seconds"],
                    1 if step["passed"] else 0,
                    step["packets_sent"],
                    step["packets_received"],
                    step["valid_responses"],
                    step["timeouts"],
                    step["connection_errors"],
                    step["invalid_responses"],
                    step["dropped_packets"],
                    step["error_count"],
                )
                for step in steps
            ],
        )


def save_message(created_at, display_name, message, request_id, response):
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO messages (created_at, display_name, message, request_id, response)
            VALUES (?, ?, ?, ?, ?)
            """,
            (created_at, display_name, message, request_id, response),
        )


def get_experiment(experiment_id):
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM experiments WHERE id = ?", (experiment_id,)
        ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["result"] = json.loads(result["result_json"]) if result["result_json"] else None
        result.pop("result_json", None)
        steps = connection.execute(
            """
            SELECT * FROM experiment_steps
            WHERE experiment_id = ?
            ORDER BY client_count
            """,
            (experiment_id,),
        ).fetchall()
        result["steps"] = [dict(step) for step in steps]
        return result


def list_experiments(limit=50):
    with get_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM experiments
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        experiments = []
        for row in rows:
            item = dict(row)
            item["result"] = json.loads(item["result_json"]) if item["result_json"] else None
            item.pop("result_json", None)
            experiments.append(item)
        return experiments


def get_dashboard_summary():
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM experiments ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return {"latest": None, "experiment_count": 0}
        latest = dict(row)
        latest["result"] = json.loads(latest["result_json"]) if latest["result_json"] else None
        latest.pop("result_json", None)
        count = connection.execute("SELECT COUNT(*) FROM experiments").fetchone()[0]
        return {"latest": latest, "experiment_count": count}
