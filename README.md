# ЭнергоСбыт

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

## Проверка

```sh
make test   # модульные тесты
make check  # все тесты на запущенном кластере после make setup
```

[Проверки через SQL и Kafka](docs/scd.md) · [Правила работы с репозиторием](CONTRIBUTING.md)
