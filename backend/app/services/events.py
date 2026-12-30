"""Pushes live updates to connected browsers over WebSockets."""
import asyncio
from dataclasses import dataclass, field

from fastapi import WebSocket


@dataclass(frozen=True)
class Client:
    ws: WebSocket
    user_id: int
    is_admin: bool
    session_id: int | None = None
    # The loop the connection lives on: requests that disconnect it run in other threads.
    loop: asyncio.AbstractEventLoop = field(default_factory=asyncio.get_running_loop, compare=False)


SEND_TIMEOUT = 5  # a phone that went to sleep must not hold up the queue


class EventHub:
    def __init__(self) -> None:
        self._clients: set[Client] = set()

    def add(self, client: Client) -> None:
        self._clients.add(client)

    def remove(self, client: Client) -> None:
        self._clients.discard(client)

    def disconnect_user(self, user_id: int, keep_session: int | None = None) -> None:
        """Closes the live connections of a user (safe to call from any thread)."""
        self._disconnect(c for c in list(self._clients)
                         if c.user_id == user_id and (keep_session is None or c.session_id != keep_session))

    def disconnect_session(self, session_id: int) -> None:
        self._disconnect(c for c in list(self._clients) if c.session_id == session_id)

    def _disconnect(self, clients) -> None:
        for client in clients:
            self._clients.discard(client)
            try:
                asyncio.run_coroutine_threadsafe(client.ws.close(code=4401), client.loop)
            except RuntimeError:  # the loop is gone, and the connection with it
                pass

    async def publish(self, event: str, data: dict, owner_id: int) -> None:
        """Delivers to the owner and to every admin."""
        targets = [c for c in self._clients if c.user_id == owner_id or c.is_admin]
        if not targets:
            return
        message = {"event": event, "data": data}
        results = await asyncio.gather(
            *(asyncio.wait_for(c.ws.send_json(message), SEND_TIMEOUT) for c in targets), return_exceptions=True)
        for client, result in zip(targets, results):
            if isinstance(result, Exception):
                self._clients.discard(client)


hub = EventHub()
