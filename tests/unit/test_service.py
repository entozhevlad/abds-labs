from threading import Lock
from unittest.mock import Mock

import pytest
from dependency_injector import providers

from app.containers import Container
from app.services.energosbyt import EnergosbytService
from app.system.exceptions import ApiError


def test_count_is_independent_of_page() -> None:
    db = Mock()
    db.rows.side_effect = [[{"id": 2}], [{"count": 32}], []]
    service = EnergosbytService(db, Lock())

    assert service.get_payments(2, 0, 3) == {"payments": [], "count": 32}
    existence, count, page = [call.args[0] for call in db.rows.call_args_list]
    assert "dim_realty_dist" in existence
    assert "fact_payments_dist" in count
    assert "LIMIT" not in count
    assert "ORDER BY created_at DESC" in page


def test_missing_realty_fails_before_reading_payments() -> None:
    db = Mock()
    db.rows.return_value = []
    service = EnergosbytService(db, Lock())

    with pytest.raises(ApiError) as error:
        service.get_payments(2, 10, 0)

    assert error.value.status == 404
    db.rows.assert_called_once()


def test_update_inserts_new_version_without_mutation() -> None:
    db = Mock()
    db.rows.return_value = [
        {
            "id": 1,
            "fio": "Старое имя",
            "phone": "111",
            "phone_prev": "",
            "created_at": "2026-01-01 00:00:00",
            "updated_at": "2099-01-01 00:00:00",
        }
    ]
    service = EnergosbytService(db, Lock())

    service.update_user(1, {"fio": "Новое имя", "phone": "222"})

    db.execute.assert_not_called()
    db.insert.assert_called_once()
    table, rows = db.insert.call_args.args
    assert table == "dim_users_dist"
    assert rows == [
        {
            "id": 1,
            "fio": "Новое имя",
            "phone": "222",
            "phone_prev": "111",
            "created_at": "2026-01-01 00:00:00",
            "updated_at": "2099-01-01 00:00:01",
        }
    ]


def test_shared_lock_and_database_override() -> None:
    container = Container()
    fake_db = Mock()
    with container.database.override(providers.Object(fake_db)):
        first, second = container.service(), container.service()
        assert first.db is fake_db
        assert first.write_lock is second.write_lock
    assert first is not second
    assert container.write_lock() is not Container().write_lock()
