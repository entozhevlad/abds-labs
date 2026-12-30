# ЭнергоСбыт

[![CI](https://github.com/entozhevlad/abds-labs/actions/workflows/energosbyt.lab.yml/badge.svg)](https://github.com/entozhevlad/abds-labs/actions/workflows/energosbyt.lab.yml)

Backend-сервис вымышленной ЖКХ-компании для практики по курсу
«Архитектура систем обработки больших данных».

Сервис ведёт учёт показаний, счетов и платежей за электроэнергию. API работает
на Python 3.12 и FastAPI, данные хранятся в ClickHouse, показания и платежи
поступают через Kafka. Airflow ежемесячно собирает витрину начислений и платежей.
Зависимостями управляет uv.

## Запуск

Нужны Docker Compose v2 и Make. Настройки находятся в `.env.local`.

```sh
make run
make airflow-wait    # дождаться готовности Airflow
make setup           # создать схему и загрузить данные в пустой кластер
make streamer-start  # начать отправку показаний и платежей
```

Если счета уже загружены, вместо `make setup` выполните `make schema`: эта команда
добавит таблицы витрины и карантина.

- [Swagger](http://localhost:8082/docs) и [коллекция Postman](api/energosbyt.postman_collection.json).
- [Airflow](http://localhost:8081) (`admin` / `admin`). После первого запуска снимите паузу с DAG `energosbyt_billing`.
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

## Собираемость платежей

Airflow закрывает месяц 11-го числа в 03:00 по Москве. Например, к ноябрю
относятся счета со сроком оплаты в декабре. Платёж относится к счёту по паре
`(realty_id, invoice_deadline)`, даже если деньги пришли позже.

В `mart_billing` одна строка на объект и месяц. Партиция по
`toYYYYMM(billing_month)` позволяет целиком пересобрать один месяц, а сортировка
по `realty_id` ускоряет поиск объекта внутри партиции. В `bad_payments` лежат
платежи без подходящего счёта с отметкой времени карантина. Обе таблицы
реплицируются и распределяются по объектам по тому же правилу, что и счета.

| Действие в Airflow | Результат в Grid и ClickHouse |
| --- | --- |
| Trigger с логической датой `2023-12-15` | `publish` и `summary` зелёные. В партиции `202311` — 1 000 объектов и 146 228 200 коп. начислений, как в счетах за ноябрь. |
| Trigger с датами `2024-01-15` и `2024-02-15` | Добавляются партиции `202312` и `202401`. Начисления и платежи ноября сохраняются. |
| Clear всего ноябрьского прогона | Заново проходит `publish`. Число строк и суммы совпадают с первым прогоном при тех же входных данных. |
| `make demo-orphan`, затем Clear ноября | Проходят `quarantine` и `summary`. Платёж объекта 1 на 100 коп. со сроком 9 декабря попадает в `bad_payments_dist`. В ноябрьской витрине суммы прежние. `make demo-fix` удаляет тестовый платёж из факта. |
| Временно прибавить копейку к начислению в `refresh_billing_month` и повторить ноябрь | После двух повторных попыток `validate_billing` красная. В логе — 146 229 200 коп. в витрине при 146 228 200 коп. по счетам. Вернуть расчёт и выполнить Clear всего прогона. |

Итоги по всему кластеру можно сверить одним запросом:

```sql
SELECT billing_month, count() AS objects, sum(charged), sum(paid), sum(debt)
FROM energosbyt.mart_billing_dist
GROUP BY billing_month ORDER BY billing_month;
```

## Проверка

```sh
make test   # модульные тесты
make check  # все тесты на запущенном кластере после make setup
```

[Проверки через SQL и Kafka](docs/scd.md) · [Правила работы с репозиторием](CONTRIBUTING.md)
