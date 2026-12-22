import csv
import random
from calendar import monthrange
from collections.abc import Iterator
from contextlib import ExitStack
from datetime import date, timedelta

from app.config import settings

TABLES = (
    "dim_realty",
    "dim_gauges",
    "dim_tariffs",
    "dim_users",
    "fact_gauge_bindings",
    "fact_invoice",
)
START = settings.generator_start_date
END = settings.generator_end_date
CHANGE = settings.generator_tariff_change_date
REPLACEMENT = settings.generator_gauge_replacement_date
CREATED = f"{START} 00:00:00"
DAYS = tuple(START + timedelta(days=index) for index in range((END - START).days + 1))


def reading_rng(identifier: int) -> random.Random:
    return random.Random(settings.generator_seed + identifier)


def daily_usage(rng: random.Random) -> tuple[int, int, bool]:
    return (
        rng.randint(settings.generator_day_usage_min, settings.generator_day_usage_max),
        rng.randint(
            settings.generator_night_usage_min, settings.generator_night_usage_max
        ),
        rng.random() < settings.generator_correction_rate,
    )


def gauge_for_day(identifier: int, day: date) -> int:
    if identifier % settings.generator_replacement_step == 0 and day >= REPLACEMENT:
        return settings.generator_gauge_offset + identifier
    return identifier


def invoice_rows(identifier: int) -> Iterator[tuple[int | str | date, ...]]:
    month_day = month_night = 0
    rng = reading_rng(identifier)
    for day in DAYS:
        day_usage, night_usage, _ = daily_usage(rng)
        month_day += day_usage
        month_night += night_usage
        tomorrow = day + timedelta(days=1)
        if tomorrow.month == day.month and day != END:
            continue

        last_day = day.replace(day=monthrange(day.year, day.month)[1])
        next_month = last_day + timedelta(days=1)
        deadline = next_month.replace(day=settings.generator_invoice_deadline_day)
        if day < CHANGE:
            day_price = settings.generator_old_day_price
            night_price = settings.generator_old_night_price
        else:
            day_price = settings.generator_new_day_price
            night_price = settings.generator_new_night_price
        yield (
            identifier,
            identifier,
            1,
            gauge_for_day(identifier, day),
            month_day,
            month_night,
            month_day * day_price + month_night * night_price,
            deadline,
            f"{day} 23:00:00",
        )
        month_day = month_night = 0


def generate() -> None:
    directory = settings.data_dir
    directory.mkdir(parents=True, exist_ok=True)
    rng = random.Random(settings.generator_seed)
    with ExitStack() as stack:
        writers = {
            name: csv.writer(
                stack.enter_context(
                    (directory / f"{name}.csv").open("w", newline="", encoding="utf-8")
                )
            )
            for name in TABLES
        }
        for start, end, day_price, night_price in (
            (
                START,
                CHANGE,
                settings.generator_old_day_price,
                settings.generator_old_night_price,
            ),
            (
                CHANGE,
                settings.generator_open_version_date,
                settings.generator_new_day_price,
                settings.generator_new_night_price,
            ),
        ):
            writers["dim_tariffs"].writerow(
                (
                    1,
                    settings.generator_tariff_name,
                    day_price,
                    night_price,
                    f"{start} 00:00:00",
                    f"{end} 00:00:00",
                    CREATED,
                    CREATED,
                )
            )
        for identifier in range(1, settings.generator_objects + 1):
            commercial = identifier % settings.generator_commercial_step == 0
            writers["dim_realty"].writerow(
                (
                    identifier,
                    "г. Москва, ул. Энергетиков, д. "
                    f"{(identifier - 1) // settings.generator_objects_per_house + 1}",
                    rng.randint(
                        settings.generator_square_min,
                        settings.generator_square_max,
                    ),
                    "nrcp" if commercial else "flat",
                    ""
                    if commercial
                    else str(
                        (identifier - 1) % settings.generator_objects_per_house + 1
                    ),
                    0
                    if commercial
                    else rng.randint(
                        settings.generator_rooms_min,
                        settings.generator_rooms_max,
                    ),
                    (identifier - 1) % settings.generator_floors + 1,
                    1,
                    CREATED,
                )
            )
            writers["dim_users"].writerow(
                (
                    identifier,
                    f"Иванов Иван {identifier}",
                    f"+7900{identifier:07d}",
                    "",
                    CREATED,
                    CREATED,
                )
            )
            writers["dim_gauges"].writerow(
                (
                    identifier,
                    settings.generator_gauge_name,
                    settings.generator_gauge_country,
                    CREATED,
                )
            )
            writers["fact_gauge_bindings"].writerow(
                (identifier, identifier, CREATED, 1, 1)
            )
            replaced = identifier % settings.generator_replacement_step == 0
            if replaced:
                writers["dim_gauges"].writerow(
                    (
                        settings.generator_gauge_offset + identifier,
                        settings.generator_replacement_gauge_name,
                        settings.generator_gauge_country,
                        f"{REPLACEMENT} 00:00:00",
                    )
                )
                writers["fact_gauge_bindings"].writerow(
                    (identifier, identifier, CREATED, -1, 1)
                )
                writers["fact_gauge_bindings"].writerow(
                    (
                        settings.generator_gauge_offset + identifier,
                        identifier,
                        f"{REPLACEMENT} 00:00:00",
                        1,
                        2,
                    )
                )
            writers["fact_invoice"].writerows(invoice_rows(identifier))
        print(
            f"Generated {settings.generator_objects:,} realties and invoices",
            flush=True,
        )
