"""Asks AI Studio's gateway for the GPU before work that starts inside the webui.

The gateway sees the HTTP requests of its other services and lets one of them use the GPU at a time.
A generation started in this webui arrives over a websocket it can't look into, so the webui asks by
itself: it opens GET $GPU_LEASE_URL, which answers "granted" when the other services' models are
unloaded, and keeps the connection open for as long as it needs the GPU.

Take the lease before call_queue.queue_lock, never while holding it. Without GPU_LEASE_URL (the webui
running on its own), or when the gateway can't be reached, work goes on without a lease.
"""

import http.client
import os
import urllib.parse
from contextlib import contextmanager

from modules import errors

URL = os.environ.get("GPU_LEASE_URL", "")
CONNECT_TIMEOUT = 10
SILENCE_TIMEOUT = 60  # the gateway sends a line every 15 seconds while the webui waits


def acquire():
    """The open connection that holds the lease, or None."""
    if not URL:
        return None

    parts = urllib.parse.urlsplit(URL)
    connection = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=CONNECT_TIMEOUT)
    try:
        connection.connect()
        connection.sock.settimeout(SILENCE_TIMEOUT)
        connection.request("GET", parts.path)
        response = connection.getresponse()
        while line := response.readline():
            if line.strip() == b"granted":
                connection.response = response  # closing the connection closes the stream too
                return connection

        raise ConnectionError(f"the gateway answered {response.status} without a lease")
    except (OSError, http.client.HTTPException) as e:
        connection.close()
        errors.print_error_explanation(f"No GPU lease from {URL}: {e}. Going on without one.")
        return None


@contextmanager
def hold():
    connection = acquire()
    try:
        yield
    finally:
        if connection is not None:
            connection.response.close()
            connection.close()
