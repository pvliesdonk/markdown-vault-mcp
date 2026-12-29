"""A real uvicorn server a test can wait for without polling."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import uvicorn

if TYPE_CHECKING:
    import socket


class AnnouncedServer(uvicorn.Server):
    """A server that says when it has started, or ended without starting."""

    def __init__(self, config: uvicorn.Config) -> None:
        super().__init__(config)
        self._settled = threading.Event()

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        """Start as uvicorn does, then announce it."""
        await super().startup(sockets=sockets)
        self._settled.set()

    def run(self, sockets: list[socket.socket] | None = None) -> None:
        """Run as uvicorn does; the end is announced too, however it comes."""
        try:
            super().run(sockets=sockets)
        finally:
            self._settled.set()

    def wait_until_started(self, timeout: float = 10) -> bool:
        """Block until the server has started or ended.

        Args:
            timeout: Maximum wait in seconds.

        Returns:
            Whether it has started.
        """
        self._settled.wait(timeout)
        return self.started
