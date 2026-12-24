"""The GPU: how full it is, and whose turn it is to use it."""

from __future__ import annotations

import asyncio
import subprocess
from collections import Counter
from contextlib import asynccontextmanager
from typing import Any, Awaitable, Callable, Optional

QUERY = ["nvidia-smi", "--query-gpu=index,name,memory.used,memory.total,utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"]


def _number(text: str) -> Optional[float]:
    try:
        return float(text)
    except ValueError:  # "[N/A]"
        return None


def read_gpus() -> list[dict[str, Any]]:
    """Each GPU's memory in GB, for every process on the machine. Empty without nvidia-smi."""
    try:
        out = subprocess.run(QUERY, capture_output=True, text=True, timeout=5, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in out.strip().splitlines():
        index, name, used, total, load, heat = (part.strip() for part in line.split(","))
        used, total = _number(used), _number(total)
        if used is None or not total:
            continue
        gpus.append({"index": int(index), "name": name, "used_gb": round(used / 1024, 2),
                     "total_gb": round(total / 1024, 2), "load_percent": _number(load), "temperature_c": _number(heat)})
    return gpus


def read_ram(file: str = "/proc/meminfo") -> Optional[dict[str, float]]:
    """The computer's memory in GB. None where there is no such file (Windows)."""
    try:
        with open(file, encoding="ascii") as f:
            sizes = {key: int(rest.split()[0]) for key, _, rest in (line.partition(":") for line in f)}
        total, free = sizes["MemTotal"], sizes["MemAvailable"]
    except (OSError, KeyError, ValueError, IndexError):
        return None
    return {"used_gb": round((total - free) / 1024**2, 1), "total_gb": round(total / 1024**2, 1)}


class GpuGate:
    """Lets one service use the GPU at a time.

    Requests for the same service run together. A request for another one waits until they have finished,
    frees their memory, and only then starts. Turns are first come, first served.
    """

    def __init__(self) -> None:
        self.active: Counter[str] = Counter()
        self.waiting: Counter[str] = Counter()
        self._requests: Counter[str] = Counter()  # the part of ``active`` that isn't leases
        self._turn = asyncio.Lock()
        self._left = asyncio.Event()

    def _others_active(self, service: str) -> bool:
        return any(n for other, n in self.active.items() if other != service)

    @asynccontextmanager
    async def use(self, service: str, free_others: Optional[Callable[[], Awaitable[Any]]], lease: bool = False):
        """Hold the GPU for ``service``. ``free_others`` None: start right away, next to whatever is running.

        ``lease``: the service asks for itself. It may do so while it handles a request that already has
        the GPU, so then it gets it at once: that request can't finish until it does.
        """
        freed = None
        if free_others is not None and not (lease and self._requests[service]):
            self.waiting[service] += 1
            try:
                async with self._turn:
                    while self._others_active(service):
                        self._left.clear()
                        await self._left.wait()
                    freed = await free_others()
                    self._enter(service, lease)
            finally:
                self.waiting[service] -= 1
        else:
            self._enter(service, lease)
        try:
            yield freed
        finally:
            self.active[service] -= 1
            if not lease:
                self._requests[service] -= 1
            self._left.set()

    def _enter(self, service: str, lease: bool) -> None:
        self.active[service] += 1
        if not lease:
            self._requests[service] += 1
