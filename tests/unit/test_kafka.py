from collections.abc import Iterable
from unittest.mock import Mock

import pytest
from confluent_kafka import OFFSET_INVALID, Producer, TopicPartition

from app.kafka import Batches, drain, send_batches


def test_drain_requests_committed_offsets_without_end_offset() -> None:
    client = Mock()
    topic = "gauges_shard1"
    group = f"clickhouse_{topic}"
    client.list_topics.return_value.topics = {topic: Mock()}

    def list_offsets(
        partitions: Iterable[TopicPartition], **_kwargs: float
    ) -> dict[TopicPartition, Mock]:
        partition = next(iter(partitions))
        partition.offset = 42
        future = Mock()
        future.result.return_value.offset = 42
        return {partition: future}

    client.list_offsets.side_effect = list_offsets
    committed = Mock()
    committed.result.return_value.topic_partitions = [TopicPartition(topic, 0, 42)]
    client.list_consumer_group_offsets.return_value = {group: committed}

    drain(client)

    request = client.list_consumer_group_offsets.call_args.args[0][0]
    assert request.group_id == group
    assert request.topic_partitions[0].offset == OFFSET_INVALID


def test_partial_batch_waits_for_messages_already_queued() -> None:
    producer = Mock(spec=Producer)
    producer.produce_batch.return_value = 1
    producer.flush.return_value = 0
    batches: Batches = {"gauges_shard1": [{"value": b"first"}, {"value": b"second"}]}

    with pytest.raises(RuntimeError, match="Only 1 of 2 queued for gauges_shard1"):
        send_batches(producer, batches)

    producer.flush.assert_called_once()
