import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import httpx
import pytest
from dependency_injector import providers
from fastapi.testclient import TestClient

from app.config import settings
from app.containers import Container
from app.db import ClickHouse
from app.main import create_app


@pytest.fixture
def api_service() -> Mock:
    return Mock()


@pytest.fixture
def app_client(api_service: Mock) -> Iterator[TestClient]:
    container = Container()
    with (
        container.service.override(providers.Object(api_service)),
        TestClient(
            create_app(container),
            headers={"Content-Type": "application/json"},
            follow_redirects=False,
        ) as client,
    ):
        yield client


def test_dependency_override_and_response_filter(
    app_client: TestClient, api_service: Mock
) -> None:
    api_service.get_user.return_value = {
        "id": 1,
        "fio": "Name",
        "phone": "123",
        "phone_prev": "",
        "created_at": "private",
    }

    response = app_client.get("/users/1")

    assert response.status_code == 200
    assert "created_at" not in response.json()
    api_service.get_user.assert_called_once_with(1)


@pytest.mark.parametrize(
    ("method", "path", "body", "error"),
    [
        ("POST", "/realty/1/gauges", b'{"gauge_id":true}', 'invalid "gauge_id" field'),
        ("PATCH", "/users/1", b'{"phone":null}', 'invalid "phone" field'),
        ("PATCH", "/users/1", b'{"fio":"  "}', 'invalid "fio" field'),
        ("PATCH", "/users/1", b'{"fio":123}', 'invalid "fio" field'),
        ("PATCH", "/users/1", b'{"other":"x"}', 'invalid "other" field'),
        ("PATCH", "/users/1", b"{}", 'invalid "fio" field'),
        ("PATCH", "/users/1", b"{", "invalid JSON body"),
        ("PATCH", "/users/1", b"[]", "invalid JSON body"),
        ("GET", "/tariffs", None, 'invalid "date" parameter'),
        (
            "GET",
            "/tariffs?date=2025-01-01&date=2026-01-01",
            None,
            'invalid "date" parameter',
        ),
        ("GET", "/realty/1/invoices?limit=1.5", None, 'invalid "limit" parameter'),
        ("GET", "/realty/1/payments?offset=-1", None, 'invalid "offset" parameter'),
        (
            "GET",
            f"/realty/1/payments?offset={2**64}",
            None,
            'invalid "offset" parameter',
        ),
        (
            "GET",
            "/realty/1/readings?date_from=2026-01-02&date_to=2026-01-01",
            None,
            'invalid "date_from" parameter',
        ),
    ],
)
def test_validation_contract(
    app_client: TestClient,
    api_service: Mock,
    method: str,
    path: str,
    body: bytes | None,
    error: str,
) -> None:
    response = app_client.request(method, path, content=body)

    assert response.status_code == 400
    assert response.json() == {"message": error}
    assert api_service.mock_calls == []


@pytest.mark.parametrize(
    "day", ["", "2026-2-01", "2026-02-29", "2026-10-01 12:00:00", "1800-01-01"]
)
def test_rejects_invalid_reading_dates(
    app_client: TestClient, api_service: Mock, reading_date: str, day: str
) -> None:
    response = app_client.get(
        "/realty/1/readings", params={"date_from": day, "date_to": reading_date}
    )

    assert response.status_code == 400
    assert response.json() == {"message": 'invalid "date_from" parameter'}
    assert api_service.mock_calls == []


@pytest.mark.parametrize("value", [-1, True, 1.5, "1", None, 2**32])
def test_rejects_invalid_reading_values(
    app_client: TestClient, api_service: Mock, reading_date: str, value: object
) -> None:
    response = app_client.post(
        "/realty/1/readings",
        json={
            "user_id": 1,
            "tariff_id": 1,
            "gauge_id": 2,
            "reading_date": reading_date,
            "day_kw": value,
            "night_kw": 300,
        },
    )

    assert response.status_code == 400
    assert response.json() == {"message": 'invalid "day_kw" field'}
    assert api_service.mock_calls == []


def test_historical_tariff_date_is_valid(
    app_client: TestClient, api_service: Mock
) -> None:
    api_service.get_tariff.return_value = {
        "id": 1,
        "name": "Test",
        "price_day_kwph": 1,
        "price_night_kwph": 1,
        "valid_from": "1900-01-01 00:00:00",
        "valid_to": "1901-01-01 00:00:00",
    }

    assert app_client.get("/tariffs", params={"date": "1900-01-01"}).status_code == 200
    api_service.get_tariff.assert_called_once_with("1900-01-01")


def test_payments_pagination_defaults_and_zero_limit(
    app_client: TestClient, api_service: Mock
) -> None:
    api_service.get_payments.return_value = {"payments": [], "count": 32}
    path = "/realty/2/payments"

    response = app_client.get(path)
    assert response.status_code == 200
    assert response.json() == {"payments": [], "count": 32}
    api_service.get_payments.assert_called_once_with(2, 10, 0)

    offset = 2**64 - 1
    response = app_client.get(path, params={"limit": 0, "offset": offset})
    assert response.status_code == 200
    assert response.json() == {"payments": [], "count": 32}
    api_service.get_payments.assert_called_with(2, 0, offset)


def test_body_limit(app_client: TestClient) -> None:
    response = app_client.patch(
        "/users/1", content=b"x" * (settings.max_request_bytes + 1)
    )

    assert response.status_code == 400
    assert response.json() == {"message": "invalid JSON body"}


def test_empty_responses(app_client: TestClient, api_service: Mock) -> None:
    response = app_client.get("/ping")
    assert (response.status_code, response.content) == (200, b"")

    response = app_client.patch("/users/1", json={"fio": "New"})
    assert (response.status_code, response.content) == (204, b"")
    api_service.update_user.assert_called_once_with(1, {"fio": "New"})

    response = app_client.post("/realty/1/gauges", json={"gauge_id": 2})
    assert (response.status_code, response.content) == (201, b"")

    reading = {
        "user_id": 1,
        "tariff_id": 1,
        "gauge_id": 2,
        "reading_date": "2024-02-29",
        "day_kw": 2**32 - 1,
        "night_kw": 0,
    }
    response = app_client.post("/realty/1/readings", json=reading)
    assert (response.status_code, response.content) == (201, b"")
    api_service.create_reading.assert_called_once_with(1, reading)


def test_openapi_and_not_found(app_client: TestClient) -> None:
    response = app_client.get("/missing")
    assert response.status_code == 404
    assert response.json() == {"message": "Not found"}

    response = app_client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    operations = [
        operation for path in schema["paths"].values() for operation in path.values()
    ]
    assert len(operations) == 10
    assert all("422" not in operation["responses"] for operation in operations)
    assert "PaymentsResponse" in schema["components"]["schemas"]
    assert "CreateReadingRequest" in schema["components"]["schemas"]


def test_reads_realty_tariff_and_invoice_pages(api_client: httpx.Client) -> None:
    response = api_client.get("/realty/1")
    assert response.status_code == 200
    assert response.json()["id"] == 1

    response = api_client.get(
        "/tariffs", params={"date": settings.generator_start_date.isoformat()}
    )
    assert response.status_code == 200
    assert response.json()["price_day_kwph"] == settings.generator_old_day_price

    path = "/realty/1/invoices"
    first = api_client.get(path, params={"limit": 1})
    second = api_client.get(path, params={"limit": 1, "offset": 1})
    for response in (first, second):
        assert response.status_code == 200
        page = response.json()
        assert page["count"] == 36
        assert len(page["invoices"]) == 1
    assert (
        first.json()["invoices"][0]["created_at"]
        > second.json()["invoices"][0]["created_at"]
    )


def test_updates_owner_and_phone_history(
    api_client: httpx.Client,
    db: ClickHouse,
    clean_fixture: Callable[[str, str, int], None],
) -> None:
    identifier = time.time_ns() // 3 * 3 + 3
    clean_fixture("dim_users", "id", identifier)
    db.insert(
        "dim_users_dist",
        [
            {
                "id": identifier,
                "fio": "Integration test",
                "phone": "111",
                "phone_prev": "",
                "created_at": "2023-11-01 00:00:00",
                "updated_at": "2023-11-01 00:00:00",
            }
        ],
    )
    path = f"/users/{identifier}"
    name = "O'Нил \\ Иван"
    response = api_client.patch(path, json={"fio": name})
    assert (response.status_code, response.content) == (204, b"")
    for phone in ("222", "333", "333"):
        response = api_client.patch(path, json={"phone": phone})
        assert (response.status_code, response.content) == (204, b"")

    response = api_client.get(path)
    assert response.status_code == 200
    assert response.json() == {
        "id": identifier,
        "fio": name,
        "phone": "333",
        "phone_prev": "222",
    }


def test_replaces_gauge_concurrently(
    api_client: httpx.Client,
    db: ClickHouse,
    clean_fixture: Callable[[str, str, int], None],
    create_realty: Callable[[int], None],
) -> None:
    identifier = time.time_ns() // 3 * 3 + 3
    create_realty(identifier)
    clean_fixture("fact_gauge_bindings", "realty_id", identifier)
    path = f"/realty/{identifier}/gauges"

    def install(gauge_id: int) -> tuple[int, bytes]:
        response = api_client.post(path, json={"gauge_id": gauge_id})
        return response.status_code, response.content

    assert install(1) == (201, b"")
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(install, [2] * 4)) == [(201, b"")] * 4
    assert db.rows(
        "SELECT gauge_id, sign, version FROM fact_gauge_bindings_dist FINAL "
        "WHERE realty_id = {id:UInt64}",
        {"id": identifier},
    ) == [{"gauge_id": 2, "sign": 1, "version": 5}]


def test_accepts_and_corrects_meter_readings(
    api_client: httpx.Client,
    clean_fixture: Callable[[str, str, int], None],
    create_realty: Callable[[int], None],
    reading_date: str,
) -> None:
    identifier = time.time_ns() // 3 * 3 + 3
    create_realty(identifier)
    clean_fixture("fact_meter_readings", "realty_id", identifier)
    path = f"/realty/{identifier}/readings"
    reading = {
        "user_id": 1,
        "gauge_id": 2,
        "tariff_id": 1,
        "reading_date": reading_date,
        "day_kw": 1250,
        "night_kw": 300,
    }
    response = api_client.post(path, json=dict(reading, user_id=identifier + 1))
    assert response.status_code == 404
    assert response.json() == {"message": "Not found"}

    response = api_client.post(path, json=reading)
    assert (response.status_code, response.content) == (201, b"")
    reading["day_kw"] = 1255
    response = api_client.post(path, json=reading)
    assert (response.status_code, response.content) == (201, b"")

    response = api_client.get(
        path, params={"date_from": reading_date, "date_to": reading_date}
    )
    assert response.status_code == 200
    assert response.json() == {"readings": [reading], "count": 1}
