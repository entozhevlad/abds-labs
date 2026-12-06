import random
import signal
from collections import defaultdict
from datetime import date, datetime, timedelta
from threading import Event
from typing import Any

from confluent_kafka import Producer

from app.config import settings
from app.db import ClickHouse
from app.generate import DAYS, daily_usage, reading_rng
from app.kafka import Batches, Row, append_message, create_producer, send_batches


def append_payments(
    batches: Batches, invoice: dict[str, Any], rng: random.Random
) -> None:
    outcome = rng.randrange(100)
    unpaid = settings.streamer_unpaid_percent
    underpaid = unpaid + settings.streamer_underpaid_percent
    split_paid = underpaid + settings.streamer_split_paid_percent
    if outcome < unpaid:
        return
    deadline = date.fromisoformat(invoice["deadline"])
    price = int(invoice["price"])
    amounts: tuple[int, ...]
    if outcome < split_paid:
        first_payment = price // 2
        second_payment = price // 4 if outcome < underpaid else price - first_payment
        amounts = (first_payment, second_payment)
    else:
        amounts = (price,)
    for index, amount in enumerate(amounts):
        paid_at = deadline - timedelta(days=5 - index * 3)
        append_message(
            batches,
            "payments",
            {
                "realty_id": invoice["realty_id"],
                "user_id": invoice["user_id"],
                "price": amount,
                "invoice_deadline": invoice["deadline"],
                "created_at": f"{paid_at} 12:00:00",
            },
        )


def stream(db: ClickHouse, producer: Producer, stopping: Event) -> None:
    invoices: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for row in db.rows(
        "SELECT realty_id, user_id, tariff_id, gauge_id, price, deadline, "
        "toStartOfMonth(created_at) AS month FROM fact_invoice_dist "
        "ORDER BY month, realty_id"
    ):
        invoices[date.fromisoformat(row["month"])].append(row)
    if not invoices:
        raise RuntimeError("No invoices to stream. Run make setup first.")

    reading_generators = {
        row["id"]: reading_rng(row["id"])
        for row in db.rows("SELECT id FROM dim_realty_dist")
    }
    gauge_installation_dates = {
        row["id"]: datetime.fromisoformat(row["created_at"]).date()
        for row in db.rows("SELECT id, created_at FROM dim_gauges_dist")
    }
    payments_rng = random.Random(settings.generator_seed)
    totals: dict[int, tuple[int, int]] = {}
    batches: Batches = {}
    for day_number, day in enumerate(DAYS, start=1):
        if stopping.is_set():
            break
        reading_date = day.isoformat()
        recorded_at = f"{day} 21:00:00"
        initial_at = f"{day} 20:00:00"
        for invoice in invoices.get(day.replace(day=1), ()):
            realty_id = int(invoice["realty_id"])
            invoice_gauge = int(invoice["gauge_id"])
            installation_date = gauge_installation_dates[invoice_gauge]
            gauge_id = invoice_gauge if day >= installation_date else realty_id
            day_total, night_total = totals.get(gauge_id, (0, 0))
            day_usage, night_usage, correction = daily_usage(
                reading_generators[realty_id]
            )
            day_total += day_usage
            night_total += night_usage
            totals[gauge_id] = (day_total, night_total)
            reading: Row = {
                "realty_id": realty_id,
                "user_id": invoice["user_id"],
                "tariff_id": invoice["tariff_id"],
                "gauge_id": gauge_id,
                "reading_date": reading_date,
                "day_kw": day_total,
                "night_kw": night_total,
                "created_at": recorded_at,
            }
            if correction:
                append_message(
                    batches,
                    "gauges",
                    dict(
                        reading,
                        day_kw=day_total + settings.generator_correction_delta,
                        created_at=initial_at,
                    ),
                )
            append_message(batches, "gauges", reading)
            if day.day == 1 or day_number == 1:
                append_payments(batches, invoice, payments_rng)
        if day_number % settings.streamer_batch_days == 0:
            send_batches(producer, batches)
            batches.clear()
            stopping.wait(settings.streamer_batch_pause)
    if batches:
        send_batches(producer, batches)
    print("Streamer stopped" if stopping.is_set() else "Stream completed", flush=True)


def main() -> None:
    stopping = Event()

    def stop(_signum: int, _frame: object) -> None:
        stopping.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    stream(ClickHouse(), create_producer(), stopping)


if __name__ == "__main__":
    main()
