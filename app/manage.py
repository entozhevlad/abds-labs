import argparse
import time
from dataclasses import replace
from pathlib import Path
from string import Template

from app.config import settings
from app.db import ClickHouse
from app.generate import TABLES, generate
from app.kafka import admin, create_topics, delete_topics_and_groups, drain
from app.system.time import wait_for

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def run_sql(db: ClickHouse, sql: str, params: dict[str, object] | None = None) -> None:
    for statement in sql.split(";"):
        if statement.strip():
            db.execute(statement, params)


def schema(db: ClickHouse) -> None:
    db.execute(
        f"CREATE DATABASE IF NOT EXISTS {db.database} ON CLUSTER energosbyt",
        database=False,
    )
    run_sql(db, (SQL_DIR / "schema.sql").read_text())


def first_replicas(db: ClickHouse) -> list[tuple[int, ClickHouse]]:
    return [
        (
            row["shard_num"],
            ClickHouse(replace(db.config, clickhouse_host=row["host_name"])),
        )
        for row in db.rows(
            "SELECT shard_num, host_name FROM system.clusters "
            "WHERE cluster = 'energosbyt' AND replica_num = 1 ORDER BY shard_num"
        )
    ]


def kafka_schema(db: ClickHouse) -> None:
    create_topics(admin())
    sql = Template((SQL_DIR / "kafka-schema.sql").read_text())
    broker = f"{settings.kafka_internal_host}:{settings.kafka_internal_port}"
    for shard, node in first_replicas(db):
        run_sql(node, sql.substitute(shard=shard), {"broker": broker})


def load(db: ClickHouse) -> None:
    paths = [(table, settings.data_dir / f"{table}.csv") for table in TABLES]
    for table, path in paths:
        if not path.is_file():
            raise RuntimeError(f"Missing {path}; run make gen")
        rows = db.rows(
            "SELECT count() AS count "
            f"FROM clusterAllReplicas('energosbyt', currentDatabase(), {table})"
        )
        if rows[0]["count"]:
            raise RuntimeError(
                "Database is not empty. Run make teardown before make setup/load."
            )
    for table, path in paths:
        with path.open("rb") as source:
            while chunk := source.readlines(settings.load_chunk_bytes):
                db.execute(
                    f"INSERT INTO {table}_dist "
                    "SETTINGS distributed_foreground_insert=1 FORMAT CSV",
                    data=b"".join(chunk),
                )
        print(f"Loaded {table}", flush=True)

    for table in TABLES:
        db.execute(
            "SYSTEM SYNC REPLICA ON CLUSTER energosbyt "
            f"{db.database}.{table} LIGHTWEIGHT"
        )


def teardown(db: ClickHouse) -> None:
    if db.execute(f"EXISTS DATABASE {db.database}", database=False).strip() == "1":
        for shard, node in first_replicas(db):
            for name in (
                "mv_kafka_to_meter_readings",
                "mv_kafka_to_payments",
                "kafka_gauge_readings",
                "kafka_payments",
            ):
                node.execute(f"DROP TABLE IF EXISTS {name}_shard{shard} SYNC")
    db.execute(
        f"DROP DATABASE IF EXISTS {db.database} ON CLUSTER energosbyt SYNC",
        database=False,
    )

    def ddl_finished() -> bool:
        pending = db.execute(
            "SELECT count() FROM system.distributed_ddl_queue "
            "WHERE cluster = 'energosbyt' "
            "AND status NOT IN ('Finished', 'Removing')",
            database=False,
        )
        return pending.strip() == "0"

    wait_for(
        ddl_finished,
        "Distributed DDL is still running.",
        timeout=settings.http_timeout,
    )
    delete_topics_and_groups(admin())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=(
            "gen",
            "schema",
            "kafka-schema",
            "load",
            "setup",
            "teardown",
            "drain",
            "demo-orphan",
            "demo-fix",
        ),
    )
    command = parser.parse_args().command
    started = time.monotonic()
    if command == "gen":
        generate()
    elif command == "drain":
        drain(admin())
    else:
        db = ClickHouse(replace(settings, http_timeout=settings.maintenance_timeout))
        if command == "setup":
            schema(db)
            kafka_schema(db)
            generate()
            load(db)
        elif command == "demo-orphan":
            db.execute(
                "INSERT INTO fact_payments_dist "
                "SETTINGS distributed_foreground_insert=1, insert_quorum=2 "
                "VALUES (1, 1, 100, '2023-12-09', '2023-12-09 12:00:00')"
            )
        elif command == "demo-fix":
            db.execute(
                "ALTER TABLE fact_payments ON CLUSTER energosbyt DELETE "
                "WHERE (realty_id, user_id, price, invoice_deadline, created_at) = "
                "(1, 1, 100, toDate('2023-12-09'), toDateTime('2023-12-09 12:00:00')) "
                "SETTINGS mutations_sync=2"
            )
        elif command == "load":
            schema(db)
            load(db)
        else:
            commands = {
                "schema": schema,
                "kafka-schema": kafka_schema,
                "teardown": teardown,
            }
            commands[command](db)
    print(f"{command}: {time.monotonic() - started:.2f}s", flush=True)


if __name__ == "__main__":
    main()
