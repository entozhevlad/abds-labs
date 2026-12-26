from contextlib import closing
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import clickhouse_connect
from airflow.exceptions import AirflowException
from airflow.sdk import dag, get_current_context, task
from airflow.sdk.bases.hook import BaseHook

MOSCOW = ZoneInfo("Europe/Moscow")
INVOICE_MONTH = "toStartOfMonth(subtractMonths(deadline, 1)) = {month:Date}"
PAYMENT_MONTH = "toStartOfMonth(subtractMonths(invoice_deadline, 1)) = {month:Date}"
ORPHANS = f"""
    FROM fact_payments_dist
    WHERE {PAYMENT_MONTH} AND (realty_id, invoice_deadline) GLOBAL NOT IN (
        SELECT realty_id, deadline FROM fact_invoice_dist WHERE {INVOICE_MONTH}
    )
"""


def ch_client():
    conn = BaseHook.get_connection("energosbyt_ch")
    return clickhouse_connect.get_client(
        host=conn.host,
        port=conn.port,
        username=conn.login,
        password=conn.password or "",
        database=conn.schema,
    )


@dag(
    dag_id="energosbyt_billing",
    schedule="0 3 11 * *",
    start_date=datetime(2023, 11, 1, tzinfo=MOSCOW),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 2, "retry_delay": timedelta(seconds=15)},
)
def energosbyt_billing():
    @task
    def refresh_billing_month() -> str:
        start = get_current_context()["data_interval_start"].astimezone(MOSCOW)
        month = start.date().replace(day=1)
        with closing(ch_client()) as client:
            client.command(
                f"ALTER TABLE mart_billing ON CLUSTER energosbyt "
                f"DROP PARTITION {month:%Y%m} SETTINGS alter_sync=2"
            )
            client.command(
                f"""
                INSERT INTO mart_billing_dist
                SELECT {{month:Date}}, i.realty_id, d.address,
                       sum(i.amount) AS charged, sum(p.amount) AS paid,
                       toInt64(charged) - toInt64(paid) AS debt
                FROM (
                    SELECT realty_id, deadline, sum(price) AS amount
                    FROM fact_invoice_dist WHERE {INVOICE_MONTH}
                    GROUP BY realty_id, deadline
                ) AS i
                GLOBAL LEFT JOIN (
                    SELECT realty_id, invoice_deadline, sum(price) AS amount
                    FROM fact_payments_dist WHERE {PAYMENT_MONTH}
                    GROUP BY realty_id, invoice_deadline
                ) AS p ON i.realty_id = p.realty_id AND i.deadline = p.invoice_deadline
                GLOBAL LEFT JOIN dim_realty_dist AS d ON i.realty_id = d.id
                GROUP BY i.realty_id, d.address
                SETTINGS distributed_foreground_insert=1, insert_quorum=2
                """,
                parameters={"month": month},
            )
        return month.isoformat()

    @task(multiple_outputs=False)
    def validate_billing(month: str) -> dict:
        params = {"month": month}
        with closing(ch_client()) as client:
            rows, charged, paid = client.query(
                "SELECT count(), sum(charged), sum(paid) FROM mart_billing_dist "
                "WHERE billing_month = {month:Date}",
                parameters=params,
            ).first_row
            invoices, expected = client.query(
                "SELECT count(), sum(price) FROM fact_invoice_dist "
                f"WHERE {INVOICE_MONTH}",
                parameters=params,
            ).first_row
            if (rows, charged) != (invoices, expected):
                raise AirflowException(
                    f"{month}: строк {rows}, счетов {invoices}, "
                    f"начислено {charged}, сумма счетов {expected}"
                )
            orphans = client.query(f"SELECT count() {ORPHANS}", parameters=params)
            return {
                "month": month,
                "charged": charged,
                "paid": paid,
                "orphans": orphans.first_row[0],
            }

    @task.branch
    def pick_path(report: dict) -> str:
        return "quarantine" if report["orphans"] else "publish"

    @task(multiple_outputs=False)
    def quarantine(report: dict) -> dict:
        with closing(ch_client()) as client:
            client.command(
                f"""
                INSERT INTO bad_payments_dist
                SELECT realty_id, user_id, price, invoice_deadline, created_at, now()
                {ORPHANS}
                SETTINGS parallel_distributed_insert_select=0,
                         distributed_foreground_insert=1, insert_quorum=2
                """,
                parameters={"month": report["month"]},
            )
        return report

    @task(multiple_outputs=False)
    def publish(report: dict) -> dict:
        print(f"Витрина месяца {report['month']} опубликована")
        return report

    @task(trigger_rule="none_failed_min_one_success")
    def summary(quarantined: dict | None, published: dict | None):
        report = quarantined or published
        print(
            f"{report['month']}: начислено {report['charged']} коп., "
            f"собрано {report['paid']} коп., платежей-сирот {report['orphans']}"
        )

    report = validate_billing(refresh_billing_month())
    quarantined = quarantine(report)
    published = publish(report)
    pick_path(report) >> [quarantined, published]
    summary(quarantined, published)


energosbyt_billing()
