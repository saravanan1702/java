"""In-process pub/sub between backend services and WebSocket clients.

Each client has a bounded queue. If a client cannot keep up, the *oldest* queued
message is dropped (and counted) rather than blocking the publisher or growing memory
without bound - for market data the newest value is the one that matters.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any

# Topics a client may subscribe to.
TOPIC_RE = re.compile(r"^(system\.status|stream\.status|(quote|trade):[A-Z0-9][A-Z0-9.\-]{0,11})$")
MAX_TOPICS_PER_CLIENT = 60


@dataclass(eq=False)
class HubClient:
    id: str
    user_id: int
    queue: asyncio.Queue[dict[str, Any]] = field(default_factory=lambda: asyncio.Queue(maxsize=256))
    topics: set[str] = field(default_factory=set)
    dropped: int = 0


class Hub:
    def __init__(self) -> None:
        self._clients: dict[str, HubClient] = {}
        self._by_topic: dict[str, set[HubClient]] = {}

    # ---- clients
    def add_client(self, client: HubClient) -> None:
        self._clients[client.id] = client

    def remove_client(self, client: HubClient) -> None:
        for topic in list(client.topics):
            self.unsubscribe(client, topic)
        self._clients.pop(client.id, None)

    @property
    def client_count(self) -> int:
        return len(self._clients)

    # ---- topics
    @staticmethod
    def valid_topic(topic: str) -> bool:
        return bool(TOPIC_RE.match(topic))

    def subscribe(self, client: HubClient, topic: str) -> None:
        if not self.valid_topic(topic):
            raise ValueError(f"invalid topic {topic!r}")
        if topic not in client.topics and len(client.topics) >= MAX_TOPICS_PER_CLIENT:
            raise ValueError(f"too many topics (max {MAX_TOPICS_PER_CLIENT})")
        client.topics.add(topic)
        self._by_topic.setdefault(topic, set()).add(client)

    def unsubscribe(self, client: HubClient, topic: str) -> None:
        client.topics.discard(topic)
        members = self._by_topic.get(topic)
        if members:
            members.discard(client)
            if not members:
                del self._by_topic[topic]

    def has_subscribers(self, topic: str) -> bool:
        return bool(self._by_topic.get(topic))

    # ---- publish
    def publish(self, topic: str, payload: dict[str, Any]) -> int:
        """Deliver to every subscriber of ``topic``. Never blocks. Returns delivery count."""
        message = {"type": "event", "topic": topic, "data": payload}
        delivered = 0
        for client in list(self._by_topic.get(topic, ())):
            self._enqueue(client, message)
            delivered += 1
        return delivered

    @staticmethod
    def _enqueue(client: HubClient, message: dict[str, Any]) -> None:
        try:
            client.queue.put_nowait(message)
        except asyncio.QueueFull:
            try:
                client.queue.get_nowait()  # drop oldest
                client.dropped += 1
            except asyncio.QueueEmpty:  # pragma: no cover - raced with the consumer
                pass
            try:
                client.queue.put_nowait(message)
            except asyncio.QueueFull:  # pragma: no cover
                client.dropped += 1

    def send_to(self, client: HubClient, message: dict[str, Any]) -> None:
        self._enqueue(client, message)
