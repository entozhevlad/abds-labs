#!/usr/bin/env bash
set -eu

python - <<'PY'
import json
from os import environ
from pathlib import Path

home = Path(environ["AIRFLOW_HOME"])
Path(environ["AIRFLOW__CORE__SIMPLE_AUTH_MANAGER_PASSWORDS_FILE"]).write_text(json.dumps({
    environ["AIRFLOW_USER"]: environ["AIRFLOW_PASSWORD"],
}))
(home / "connections.json").write_text(json.dumps({
    "energosbyt_ch": {
        "conn_type": "generic",
        "host": environ["CLICKHOUSE_HOST"],
        "port": int(environ["CLICKHOUSE_HTTP_PORT"]),
        "login": environ["CLICKHOUSE_USER"],
        "password": environ["CLICKHOUSE_PASSWORD"],
        "schema": environ["CLICKHOUSE_DATABASE"],
    },
}))
PY

airflow db migrate
airflow connections import --overwrite /opt/airflow/connections.json

airflow dag-processor &
airflow scheduler &
airflow api-server &
wait -n
