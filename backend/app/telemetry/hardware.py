"""Hardware telemetry via psutil, with optional NVIDIA GPU metrics."""

from __future__ import annotations

import asyncio
import os
import shutil
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

import psutil


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class HardwareMonitor:
    def __init__(self, history_points: int = 180) -> None:
        self.history: deque[dict[str, Any]] = deque(maxlen=history_points)
        self._last_net: tuple[float, int, int] | None = None
        self._last_sample_at: float | None = None
        self._gpu_cache: list[dict[str, Any]] = []
        self._gpu_checked_at = 0.0
        self._lock = asyncio.Lock()
        # Prime the non-blocking CPU counter.
        psutil.cpu_percent(interval=None)
        self._disk_root = os.environ.get("SystemDrive", "C:") + os.sep if os.name == "nt" else "/"

    async def sample(self) -> dict[str, Any]:
        async with self._lock:
            snapshot = await self._collect()
            self.history.append(snapshot)
            return snapshot

    async def _collect(self) -> dict[str, Any]:
        now = time.monotonic()
        cpu_percent = psutil.cpu_percent(interval=None)
        cpu_per_core = psutil.cpu_percent(interval=None, percpu=True)
        load_avg: list[float] | None
        try:
            load_avg = list(psutil.getloadavg())
        except (AttributeError, OSError):  # pragma: no cover - Windows without loadavg
            load_avg = None

        memory = psutil.virtual_memory()
        swap = psutil.swap_memory()
        try:
            disk = psutil.disk_usage(self._disk_root)
        except OSError:  # pragma: no cover - defensive
            disk = psutil.disk_usage("/")
        net = psutil.net_io_counters()

        sent_rate = recv_rate = 0.0
        if self._last_net is not None and self._last_sample_at is not None:
            elapsed = max(0.001, now - self._last_sample_at)
            _, prev_sent, prev_recv = self._last_net
            sent_rate = max(0.0, (net.bytes_sent - prev_sent) / elapsed)
            recv_rate = max(0.0, (net.bytes_recv - prev_recv) / elapsed)
        self._last_net = (now, net.bytes_sent, net.bytes_recv)
        self._last_sample_at = now

        gpu = await self._gpu_metrics()

        return {
            "timestamp": _utc_iso(),
            "cpu": {
                "percent": round(cpu_percent, 2),
                "per_core": [round(value, 2) for value in cpu_per_core],
                "cores_physical": psutil.cpu_count(logical=False) or 0,
                "cores_logical": psutil.cpu_count(logical=True) or 0,
                "load_avg": load_avg,
            },
            "memory": {
                "total": memory.total,
                "used": memory.total - memory.available,
                "available": memory.available,
                "percent": round(memory.percent, 2),
            },
            "swap": {"total": swap.total, "used": swap.used, "percent": round(swap.percent, 2)},
            "disk": {
                "total": disk.total,
                "used": disk.used,
                "free": disk.free,
                "percent": round(disk.percent, 2),
            },
            "network": {
                "bytes_sent": net.bytes_sent,
                "bytes_recv": net.bytes_recv,
                "sent_per_sec": round(sent_rate, 1),
                "recv_per_sec": round(recv_rate, 1),
            },
            "gpu": gpu,
            "process": {
                "pid": os.getpid(),
                "rss_bytes": psutil.Process(os.getpid()).memory_info().rss,
                "threads": psutil.Process(os.getpid()).num_threads(),
                "uptime_seconds": round(time.time() - psutil.Process(os.getpid()).create_time(), 1),
            },
        }

    async def _gpu_metrics(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        if now - self._gpu_checked_at < 30:
            return self._gpu_cache
        self._gpu_checked_at = now
        executable = shutil.which("nvidia-smi")
        if executable is None:
            self._gpu_cache = []
            return self._gpu_cache
        args = [
            executable,
            "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,power.limit",
            "--format=csv,noheader,nounits",
        ]
        try:
            process = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=3.0)
            rows: list[dict[str, Any]] = []
            for line in stdout.decode("utf-8", errors="ignore").splitlines():
                parts = [part.strip() for part in line.split(",")]
                if len(parts) < 4:
                    continue
                rows.append(
                    {
                        "name": parts[0],
                        "utilization_percent": _to_float(parts[1]),
                        "memory_used_mb": _to_float(parts[2]),
                        "memory_total_mb": _to_float(parts[3]),
                        "temperature_c": _to_float(parts[4]) if len(parts) > 4 else None,
                        "power_w": _to_float(parts[5]) if len(parts) > 5 else None,
                        "power_limit_w": _to_float(parts[6]) if len(parts) > 6 else None,
                    }
                )
            self._gpu_cache = rows
        except (asyncio.TimeoutError, OSError):  # pragma: no cover - environment dependent
            self._gpu_cache = []
        return self._gpu_cache

    def history_payload(self, limit: int | None = None) -> list[dict[str, Any]]:
        items = list(self.history)
        if limit is not None:
            items = items[-limit:]
        return items

    def latest(self) -> dict[str, Any] | None:
        return self.history[-1] if self.history else None


def _to_float(value: str) -> float | None:
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None
