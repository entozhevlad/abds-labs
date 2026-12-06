import os
from collections.abc import Callable, Iterator
from functools import partial

import httpx
import pytest

from app.config import settings
from app.db import ClickHouse


@pytest.fixture(scope="session")
def db() -> ClickHouse:
    return ClickHouse()


@pytest.fixture(scope="session")
def reading_date() -> str:
    return "2026-10-01"


@pytest.fixture
def api_client() -> Iterator[httpx.Client]:
    host = os.getenv("CHECK_APP_HOST", "localhost")
    with httpx.Client(
        base_url=f"http://{host}:{settings.app_port}",
        timeout=settings.http_timeout,
        trust_env=False,
    ) as client:
        yield client


@pytest.fixture
def clean_fixture(
    db: ClickHouse, request: pytest.FixtureRequest
) -> Callable[[str, str, int], None]:
    def register(table: str, field: str, identifier: int) -> None:
        request.addfinalizer(
            partial(
                db.execute,
                f"ALTER TABLE {db.database}.{table} ON CLUSTER energosbyt DELETE "
                f"WHERE {field} = {{id:UInt64}} SETTINGS mutations_sync = 2",
                {"id": identifier},
            )
        )

    return register


@pytest.fixture
def create_realty(
    db: ClickHouse, clean_fixture: Callable[[str, str, int], None]
) -> Callable[[int], None]:
    def create(identifier: int) -> None:
        clean_fixture("dim_realty", "id", identifier)
        db.insert(
            "dim_realty_dist",
            [
                {
                    "id": identifier,
                    "address": "Integration test",
                    "square": 50,
                    "type": "flat",
                    "number": "1",
                    "rooms": 2,
                    "floor": 1,
                    "porch": 1,
                    "created_at": "2023-11-01 00:00:00",
                }
            ],
        )

    return create
