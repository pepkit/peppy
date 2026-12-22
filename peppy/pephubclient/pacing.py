import logging
import os
import threading
import time
from collections import deque

_LOGGER = logging.getLogger("pephubclient")

WINDOW: int = 60
# Calls per minute, a little under PEPhub's own limits (60 and 300) so that a
# loop slows down here before PEPhub has to refuse it.
ANONYMOUS_PER_MINUTE: int = 50
SIGNED_IN_PER_MINUTE: int = 250


class Pacer:
    """
    Keeps this process under a number of calls per minute.

    Calls go out at once until the minute's allowance is used, then wait for
    room. Other processes are not seen, so PEPhub can still answer 429.
    """

    def __init__(self) -> None:
        self._sent: deque[float] = deque()
        self._new_lock()
        if hasattr(os, "register_at_fork"):
            # A fork while another thread waits would copy a lock nobody releases.
            os.register_at_fork(after_in_child=self._new_lock)

    def _new_lock(self) -> None:
        self._lock = threading.Lock()

    def wait(self, per_minute: int) -> None:
        """
        Wait until one more call fits, and count it.

        Args:
            per_minute: Calls allowed in any 60 seconds.
        """
        # Other threads queue on the lock while one waits.
        with self._lock:
            now = time.monotonic()
            while self._sent and self._sent[0] <= now - WINDOW:
                self._sent.popleft()
            if len(self._sent) >= per_minute:
                pause = self._sent[-per_minute] + WINDOW - now
                _LOGGER.warning(f"Staying under PEPhub's limits, waiting {pause:.0f} s")
                time.sleep(pause)
            self._sent.append(time.monotonic())


# One for the whole process: tools often make a new client for every call.
PACER = Pacer()
