# Проверка данных

```sh
docker compose --env-file .env.local exec energosbyt_ch1 \
  clickhouse-client --database energosbyt
```

## SCD 1 и SCD 3

```sql
INSERT INTO dim_users_dist SETTINGS distributed_foreground_insert=1 VALUES
(9000000010, 'Старое имя', '+79111111111', '', '2026-10-01 00:00:00', '2026-10-01 00:00:00'),
(9000000010, 'Новое имя', '+79222222222', '+79111111111', '2026-10-01 00:00:00', '2026-10-02 00:00:00');

SYSTEM SYNC REPLICA ON CLUSTER energosbyt energosbyt.dim_users LIGHTWEIGHT;

SELECT id, fio, phone, phone_prev FROM dim_users_dist FINAL WHERE id = 9000000010;

ALTER TABLE energosbyt.dim_users ON CLUSTER energosbyt DELETE
WHERE id = 9000000010 SETTINGS mutations_sync = 2;
```

С `FINAL` видна одна актуальная строка с новым именем, последним телефоном и
предыдущим телефоном.

## SCD 2 и исторические счета

```sql
SELECT id, price_day_kwph, price_night_kwph, valid_from, valid_to
FROM dim_tariffs_dist FINAL ORDER BY valid_from;

SELECT i.created_at, i.price,
       toUInt64(i.day_kw) * t.price_day_kwph
       + toUInt64(i.night_kw) * t.price_night_kwph AS expected_price
FROM fact_invoice_dist AS i
GLOBAL INNER JOIN (SELECT * FROM dim_tariffs_dist FINAL) AS t ON i.tariff_id = t.id
WHERE i.realty_id = 1 AND i.created_at >= t.valid_from AND i.created_at < t.valid_to
ORDER BY i.created_at;
```

Каждый счёт рассчитан по версии тарифа, действовавшей на дату начисления.

## Привязка и корректировка показаний

```sql
SELECT gauge_id, sign, version FROM fact_gauge_bindings_dist FINAL WHERE realty_id = 10;
```

У объекта 10 остаётся новая привязка со счётчиком 1010 и версией 2.

## Kafka и восстановление реплики

После `make setup` и до запуска продюсера выполните команды ниже.
`ch1` и `ch2` должны показать по одному показанию со значением `1250`.

```sh
dc() { docker compose --env-file .env.local "$@"; }
ch() { dc exec -T "$1" clickhouse-client --database energosbyt --query "$2"; }
publish() {
  dc exec -T energosbyt_kafka kafka-console-producer \
    --bootstrap-server localhost:9092 --topic gauges_shard1
}

printf '%s\n' '{"realty_id":1,"user_id":1,"tariff_id":1,"gauge_id":1,"reading_date":"2026-10-01","day_kw":1250,"night_kw":300,"created_at":"2026-10-01 20:00:00"}' | publish
query="SELECT hostName() AS host, count() AS rows, max(day_kw) AS day_kw
       FROM clusterAllReplicas('energosbyt', energosbyt.fact_meter_readings)
       WHERE realty_id = 1 AND reading_date = '2026-10-01'
       GROUP BY host ORDER BY host SETTINGS final = 1"
ch energosbyt_ch1 "$query"

dc stop energosbyt_ch2
printf '%s\n' '{"realty_id":1,"user_id":1,"tariff_id":1,"gauge_id":1,"reading_date":"2026-10-01","day_kw":1255,"night_kw":301,"created_at":"2026-10-01 22:00:00"}' | publish
ch energosbyt_ch1 "SELECT day_kw, night_kw FROM fact_meter_readings FINAL
                  WHERE realty_id = 1 AND reading_date = '2026-10-01'"
curl -fsS 'http://localhost:8081/realty/1/readings?date_from=2026-10-01&date_to=2026-10-01'

dc up -d --wait --no-deps --no-build energosbyt_ch2
ch energosbyt_ch2 'SYSTEM SYNC REPLICA fact_meter_readings LIGHTWEIGHT'
ch energosbyt_ch1 "$query"
```

Пока `ch2` выключена, `ch1` принимает корректировку и API возвращает одно
показание со значением `1255`. После запуска `ch2` это же значение видно
на обеих репликах.

## Поток и дашборд

Для отдельного полного прогона выполните `make teardown && make setup`,
затем `make streamer-start`. Дождитесь сообщения `Stream completed` в
`dc logs -f streamer` и выполните `make streamer-stop`.

```sh
ch energosbyt_ch1 "SELECT hostName() AS host, count() AS rows
  FROM clusterAllReplicas('energosbyt', energosbyt.fact_meter_readings)
  GROUP BY host ORDER BY host
  SETTINGS final = 1, max_threads = 1, max_final_threads = 1"
ch energosbyt_ch1 'SELECT count() AS readings, uniqExact(toYYYYMM(reading_date)) AS months
  FROM fact_meter_readings_dist FINAL'
ch energosbyt_ch1 'SELECT (SELECT sum(price) FROM fact_payments_dist) AS paid,
  (SELECT sum(price) FROM fact_invoice_dist) AS charged'
ch energosbyt_ch1 'SELECT realty_id, invoice_deadline, count() AS payments
  FROM fact_payments_dist GROUP BY realty_id, invoice_deadline
  HAVING payments > 1 LIMIT 5'
curl -fsS 'http://localhost:8081/realty/1/payments?limit=1&offset=0'

dc exec -T energosbyt_kafka kafka-consumer-groups --bootstrap-server localhost:9092 \
  --describe --all-groups
```

После полного прогона у каждого шарда совпадает число показаний на обеих
репликах. В ClickHouse видны начисления и оплаты, а после остановки продюсера
отставание потребителей равно нулю.
