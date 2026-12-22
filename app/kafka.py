import json

from confluent_kafka import (
    ConsumerGroupTopicPartitions,
    KafkaError,
    KafkaException,
    Message,
    Producer,
    TopicPartition,
)
from confluent_kafka.admin import AdminClient, NewTopic, OffsetSpec  # type: ignore[attr-defined]

from app.config import settings
from app.system.time import wait_for

SHARD_COUNT = 3
TOPICS = tuple(
    f"{kind}_shard{shard}"
    for shard in range(1, SHARD_COUNT + 1)
    for kind in ("gauges", "payments")
)
GROUPS = tuple(f"clickhouse_{topic}" for topic in TOPICS)
TIMEOUT = settings.http_timeout


def admin() -> AdminClient:
    return AdminClient(
        {"bootstrap.servers": f"{settings.kafka_host}:{settings.kafka_port}"}
    )


def create_topics(client: AdminClient) -> None:
    topics = [
        NewTopic(topic, num_partitions=1, replication_factor=1) for topic in TOPICS
    ]
    for future in client.create_topics(topics, request_timeout=TIMEOUT).values():
        try:
            future.result()
        except KafkaException as exc:
            if exc.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise


def delete_topics_and_groups(client: AdminClient) -> None:
    remaining = set(GROUPS)

    def delete_groups() -> bool:
        futures = client.delete_consumer_groups(
            sorted(remaining), request_timeout=TIMEOUT
        )
        for group, future in futures.items():
            try:
                future.result()
            except KafkaException as exc:
                code = exc.args[0].code()
                if code == KafkaError.NON_EMPTY_GROUP:
                    continue
                if code != KafkaError.GROUP_ID_NOT_FOUND:
                    raise
            remaining.remove(group)
        return not remaining

    wait_for(delete_groups, "Kafka consumer groups are still active.", timeout=TIMEOUT)
    for future in client.delete_topics(list(TOPICS), request_timeout=TIMEOUT).values():
        try:
            future.result()
        except KafkaException as exc:
            if exc.args[0].code() != KafkaError.UNKNOWN_TOPIC_OR_PART:
                raise
    wait_for(
        lambda: not set(TOPICS).intersection(client.list_topics(timeout=5).topics),
        "Kafka topics were not deleted.",
        timeout=TIMEOUT,
    )


def drain(client: AdminClient) -> None:
    known_topics = client.list_topics(timeout=5).topics
    partitions = [TopicPartition(topic, 0) for topic in TOPICS if topic in known_topics]
    if not partitions:
        return
    latest: OffsetSpec = OffsetSpec.latest()  # type: ignore[no-untyped-call]
    offsets = client.list_offsets(
        dict.fromkeys(partitions, latest), request_timeout=TIMEOUT
    )
    pending = {}
    for partition, future in offsets.items():
        end_offset = future.result().offset
        if end_offset:
            pending[partition.topic] = end_offset

    def caught_up() -> bool:
        for topic, offset in list(pending.items()):
            group = f"clickhouse_{topic}"
            result = client.list_consumer_group_offsets(
                [ConsumerGroupTopicPartitions(group, [TopicPartition(topic, 0)])],
                request_timeout=5,
            )[group].result()
            if result.topic_partitions and result.topic_partitions[0].offset >= offset:
                del pending[topic]
        return not pending

    wait_for(
        caught_up, "ClickHouse Kafka consumers did not reach zero lag.", timeout=TIMEOUT
    )


Batches = dict[str, list[dict[str, bytes | KafkaError]]]
Row = dict[str, int | str]


def append_message(batches: Batches, kind: str, row: Row) -> None:
    realty_id = int(row["realty_id"])
    shard = (realty_id - 1) % SHARD_COUNT + 1
    topic = f"{kind}_shard{shard}"
    payload = json.dumps(row, separators=(",", ":")).encode()
    batches.setdefault(topic, []).append({"value": payload})


def send_batches(producer: Producer, batches: Batches) -> None:
    errors: list[KafkaError] = []

    def on_delivery(error: KafkaError | None, _message: Message) -> None:
        if error is not None:
            errors.append(error)

    try:
        for topic, messages in batches.items():
            queued = producer.produce_batch(topic, messages, on_delivery=on_delivery)
            batch_size = len(messages)
            if queued != batch_size:
                raise RuntimeError(f"Only {queued} of {batch_size} queued for {topic}")
    finally:
        pending_count = producer.flush(30)
    if pending_count:
        raise RuntimeError("Kafka did not acknowledge the batch in 30 seconds.")
    if errors:
        raise KafkaException(errors[0])


def create_producer() -> Producer:
    return Producer(
        {
            "bootstrap.servers": f"{settings.kafka_host}:{settings.kafka_port}",
            "enable.idempotence": True,
            "compression.type": "lz4",
            "linger.ms": 10,
        }
    )


def publish_reading(row: Row) -> None:
    batches: Batches = {}
    append_message(batches, "gauges", row)
    send_batches(create_producer(), batches)
