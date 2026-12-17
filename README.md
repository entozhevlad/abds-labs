# ЭнергоСбыт

[![CI](https://github.com/entozhevlad/abds-labs/actions/workflows/energosbyt.lab.yml/badge.svg)](https://github.com/entozhevlad/abds-labs/actions/workflows/energosbyt.lab.yml)

Backend-сервис вымышленной ЖКХ-компании для практики по курсу
«Архитектура систем обработки больших данных».

Сервис ведёт учёт показаний, счетов и платежей за электроэнергию. API работает
на Python 3.12 и FastAPI, данные хранятся в ClickHouse, показания и платежи
поступают через Kafka. Зависимостями управляет uv.

## Запуск

Нужны Docker Compose v2 и Make. Настройки находятся в `.env.local`.

```sh
make run
make setup           # создать схему и загрузить тестовые данные
make streamer-start  # начать отправку показаний и платежей
```

- [Swagger](http://localhost:8081/docs) и [коллекция Postman](api/energosbyt.postman_collection.json).
- [Дашборд потребления и платежей](http://localhost:3000) (`admin` / `admin`).

```sh
make streamer-stop
make stop
```

Чтобы заново загрузить тестовые данные, выполните `make teardown && make setup`
на запущенном кластере.

## Схема ClickHouse

| Таблица | Движок в работе 1 | Локальный движок в работе 2 | `ORDER BY` | `PARTITION BY` |
| --- | --- | --- | --- | --- |
| `dim_realty`, `dim_gauges` | `MergeTree` | `ReplicatedMergeTree` | `id` | — |
| `dim_users` | `ReplacingMergeTree` | `ReplicatedReplacingMergeTree` | `id` | — |
| `dim_tariffs` | `ReplacingMergeTree` | `ReplicatedReplacingMergeTree` | `(id, valid_from)` | — |
| `fact_gauge_bindings` | `VersionedCollapsingMergeTree` | `ReplicatedVersionedCollapsingMergeTree` | `(realty_id, gauge_id)` | — |
| `fact_meter_readings` | `ReplacingMergeTree` | `ReplicatedReplacingMergeTree` | `(realty_id, reading_date)` | `toYYYYMM(reading_date)` |
| `fact_invoice` | `MergeTree` | `ReplicatedMergeTree` | `(realty_id, created_at)` | `toYYYYMM(created_at)` |
| `fact_payments` | — | `ReplicatedMergeTree` | `(realty_id, created_at, invoice_deadline)` | `toYYYYMM(invoice_deadline)` |

- Справочники читаются по `id`. Для собственника остаётся последняя версия по
  `updated_at`, а `valid_from` позволяет хранить историю тарифа с тем же `id`.
  Справочники и привязки небольшие, поэтому для них достаточно одной партиции.
- Привязка и её аннулирование имеют одинаковые объект, счётчик и версию.
  Для показаний ключ `(realty_id, reading_date)` позволяет оставить запись с
  последним `created_at` за день, даже если изменился счётчик или собственник.
- Показания и счета сортируются по объекту и дате. Месячные партиции сокращают
  чтение за период. Платежи сортируются по объекту и дате оплаты для выдачи в API.
  Партиция по месяцу срока оплаты относит платёж к периоду его счёта.

В кластере `Distributed`-таблицы распределяют справочники по `(id - 1) % 3`,
так что версии одного `id` лежат вместе. Факты распределяются по
`(realty_id - 1) % 3`. Продюсер Kafka использует то же правило, поэтому записи
одного объекта и их корректировки попадают в один шард.

## Проверка

```sh
make test   # модульные тесты
make check  # все тесты на запущенном кластере после make setup
```

[Проверки через SQL и Kafka](docs/scd.md) · [Правила работы с репозиторием](CONTRIBUTING.md)
