#!/bin/sh
set -efu

keeper() {
    clickhouse-keeper-client --port "$KEEPER_CLIENT_PORT" --query "$1"
}

if keeper 'ls /clickhouse' | tr ' ' '\n' | grep -qx tables; then
    keeper 'rmr /clickhouse/tables'
fi

entries=$(keeper 'ls /clickhouse/task_queue/ddl')
for entry in $entries; do
    case "$entry" in
        query-[0-9]*) keeper "rmr /clickhouse/task_queue/ddl/$entry" ;;
    esac
done
