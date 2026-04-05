from __future__ import annotations

import json
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from web_backend.contexts.messaging.infrastructure.runtime_state import BackendRuntime


class UEWorldStatePoller:
    def __init__(
        self,
        runtime: BackendRuntime,
        ue_http_base: str,
        poll_interval_seconds: float = 1.0,
    ):
        self.runtime = runtime
        self.ue_http_base = ue_http_base.rstrip('/')
        self.poll_interval_seconds = max(poll_interval_seconds, 0.25)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return

        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name='ue-world-state-poller',
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _run(self) -> None:
        url = f'{self.ue_http_base}/api/world_state?category=robot'
        while not self._stop_event.is_set():
            try:
                with urlopen(url, timeout=2.0) as response:
                    payload = json.loads(response.read().decode('utf-8'))
                if isinstance(payload, dict):
                    self.runtime.update_world_state(payload)
            except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
                self.runtime.record_world_state_error(str(exc))

            self._stop_event.wait(self.poll_interval_seconds)
