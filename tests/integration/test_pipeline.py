import time
from collections.abc import Callable
from typing import Any

import httpx
from confluent_kafka import Producer

from app.config import settings
from app.db import ClickHouse
from app.kafka import Batches, Row, append_message, send_batches
from app.system.time import wait_for


def test_counts_and_sharding(api_client: httpx.Client, db: ClickHouse) -> None:
    response = api_client.get("/ping")
    assert (response.status_code, response.content) == (200, b"")
    for table, count in {
        "dim_realty_dist": 1000,
        "dim_users_dist": 1000,
        "dim_gauges_dist": 1100,
        "dim_tariffs_dist FINAL": 2,
        "fact_invoice_dist": 36000,
        "fact_gauge_bindings_dist FINAL": 1000,
    }.items():
        assert db.rows(f"SELECT count() AS n FROM {table}")[0]["n"] == count, table
    assert (
        db.rows(
            "SELECT _shard_num AS shard, count() AS n "
            "FROM cluster('energosbyt', currentDatabase(), fact_invoice) "
            "WHERE (realty_id - 1) % 3 != _shard_num - 1 GROUP BY shard"
        )
        == []
    )


def test_kafka_replication_correction_and_payments(
    api_client: httpx.Client,
    db: ClickHouse,
    clean_fixture: Callable[[str, str, int], None],
    create_realty: Callable[[int], None],
    reading_date: str,
) -> None:
    identifier = time.time_ns() // 3 * 3 + 2
    for table in ("fact_meter_readings", "fact_payments"):
        clean_fixture(table, "realty_id", identifier)
    create_realty(identifier)
    db.execute(
        "SYSTEM SYNC REPLICA ON CLUSTER energosbyt "
        f"{db.database}.dim_realty LIGHTWEIGHT"
    )

    producer = Producer(
        {"bootstrap.servers": f"{settings.kafka_host}:{settings.kafka_port}"}
    )
    batches: Batches = {}
    reading: Row = {
        "realty_id": identifier,
        "user_id": 1,
        "tariff_id": 1,
        "gauge_id": 1,
        "reading_date": reading_date,
        "night_kw": 301,
    }
    payment: Row = {
        "realty_id": identifier,
        "user_id": 1,
        "invoice_deadline": "2026-11-10",
    }
    for kw, hour in ((1250, 20), (1255, 21)):
        append_message(
            batches,
            "gauges",
            dict(reading, day_kw=kw, created_at=f"{reading_date} {hour}:00:00"),
        )
    for price, day in ((25000, 5), (21500, 8)):
        append_message(
            batches,
            "payments",
            dict(payment, price=price, created_at=f"2026-11-0{day} 12:00:00"),
        )
    send_batches(producer, batches)

    def replica_rows(table: str, column: str) -> list[dict[str, Any]]:
        return db.rows(
            f"SELECT hostName() AS host, {column} AS value "
            f"FROM clusterAllReplicas('energosbyt', currentDatabase(), {table}) "
            "WHERE realty_id = {id:UInt64} GROUP BY host ORDER BY host "
            "SETTINGS final = 1",
            {"id": identifier},
        )

    replicas = ("energosbyt_ch3", "energosbyt_ch4")
    wait_for(
        lambda: (
            replica_rows("fact_meter_readings", "sum(day_kw)")
            == [{"host": host, "value": 1255} for host in replicas]
            and replica_rows("fact_payments", "sum(price)")
            == [{"host": host, "value": 46500} for host in replicas]
        ),
        "Both replicas of shard 2 did not receive the Kafka messages.",
        timeout=settings.http_timeout,
    )

    response = api_client.get(
        f"/realty/{identifier}/readings",
        params={"date_from": reading_date, "date_to": reading_date},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 1
    assert body["readings"][0]["day_kw"] == 1255

    response = api_client.get(f"/realty/{identifier}/payments", params={"limit": 1})
    assert response.status_code == 200
    assert response.json() == {
        "payments": [
            {
                "price": 21500,
                "invoice_deadline": "2026-11-10",
                "created_at": "2026-11-08 12:00:00",
            }
        ],
        "count": 2,
    }
