from __future__ import annotations

import json
import os
import socket
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

_prev_lock = threading.Lock()
_prev_cpu: tuple[float, float] | None = None


def _read_cpu_times() -> tuple[float, float]:
    """Return (total, idle) CPU jiffies from /proc/stat."""
    with open("/proc/stat", "r", encoding="utf-8") as f:
        line = f.readline()
    parts = [float(x) for x in line.split()[1:9]]
    while len(parts) < 8:
        parts.append(0.0)
    total = sum(parts)
    idle = parts[3] + parts[4]
    return total, idle


def _cpu_percent() -> float:
    global _prev_cpu
    with _prev_lock:
        first = _read_cpu_times()
        if _prev_cpu is None:
            time.sleep(0.1)
            current = _read_cpu_times()
            prev = first
        else:
            current = first
            prev = _prev_cpu
        total_delta = current[0] - prev[0]
        idle_delta = current[1] - prev[1]
        _prev_cpu = current
        if total_delta <= 0:
            return 0.0
        pct = 100.0 * (total_delta - idle_delta) / total_delta
        return round(max(0.0, min(100.0, pct)), 1)


def _memory() -> dict[str, Any]:
    info: dict[str, int] = {}
    with open("/proc/meminfo", "r", encoding="utf-8") as f:
        for line in f:
            key, _, rest = line.partition(":")
            fields = rest.strip().split()
            if fields:
                info[key] = int(fields[0]) * 1024
    total = info.get("MemTotal", 0)
    available = info.get("MemAvailable", info.get("MemFree", 0))
    used = max(0, total - available)
    percent = round(used * 100.0 / total, 1) if total else 0.0
    return {
        "total_bytes": total,
        "used_bytes": used,
        "available_bytes": available,
        "percent": percent,
    }


def _loadavg() -> list[float]:
    try:
        parts = Path("/proc/loadavg").read_text(encoding="utf-8").split()
        return [round(float(x), 2) for x in parts[:3]]
    except Exception:
        return []


def collect_local_resources() -> dict[str, Any]:
    cores = os.cpu_count() or 0
    try:
        cores = len(os.sched_getaffinity(0)) or cores
    except Exception:
        pass
    return {
        "hostname": socket.gethostname(),
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cpu": {
            "percent": _cpu_percent(),
            "cores": cores,
            "load": _loadavg(),
        },
        "memory": _memory(),
        "gpus": [],
        "gpu_available": False,
    }


def collect_resources(resources_url: str = "") -> dict[str, Any]:
    if resources_url:
        try:
            if resources_url.startswith("file://"):
                with open(resources_url[7:], "r", encoding="utf-8") as f:
                    data = json.load(f)
            else:
                r = httpx.get(resources_url, timeout=3.0)
                r.raise_for_status()
                data = r.json()
            if isinstance(data, dict) and "cpu" in data and "memory" in data:
                data.setdefault("gpus", [])
                data.setdefault("gpu_available", bool(data.get("gpus")))
                return data
        except Exception as e:
            data = collect_local_resources()
            data["gpu_error"] = f"resources exporter unavailable: {e}"
            return data
    return collect_local_resources()


_top_lock = threading.Lock()
_top_cache: tuple[float, list[dict[str, Any]]] = (0.0, [])
_TOP_CACHE_TTL = 5.0

_SIZE_UNITS = {
    "b": 1,
    "kb": 1000,
    "kib": 1024,
    "mb": 1000 ** 2,
    "mib": 1024 ** 2,
    "gb": 1000 ** 3,
    "gib": 1024 ** 3,
    "tb": 1000 ** 4,
    "tib": 1024 ** 4,
    "pb": 1000 ** 5,
    "pib": 1024 ** 5,
}


def _parse_percent(value: Any) -> float:
    try:
        return float(str(value).strip().rstrip("%"))
    except (TypeError, ValueError):
        return 0.0


def _parse_size(value: Any) -> int:
    text = str(value or "").strip()
    if not text:
        return 0
    parts = text.split()
    token = parts[0]
    unit = "b"
    num = token
    for i, ch in enumerate(token):
        if ch.isalpha():
            num, unit = token[:i], token[i:]
            break
    try:
        return int(float(num) * _SIZE_UNITS.get(unit.lower(), 1))
    except ValueError:
        return 0


def _parse_docker_stats_line(line: str) -> dict[str, Any] | None:
    try:
        item = json.loads(line)
    except Exception:
        return None
    if not isinstance(item, dict):
        return None
    name = str(item.get("Name") or "").strip()
    if not name:
        return None
    mem_usage = str(item.get("MemUsage") or "").split("/", 1)[0].strip()
    return {
        "id": str(item.get("ID") or "")[:12],
        "name": name,
        "cpu_percent": round(_parse_percent(item.get("CPUPerc")), 1),
        "memory_bytes": _parse_size(mem_usage),
        "memory_percent": round(_parse_percent(item.get("MemPerc")), 1),
    }


def _fetch_docker_stats(timeout: float = 6.0) -> list[dict[str, Any]]:
    import subprocess

    out = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{json .}}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )
    if out.returncode != 0:
        raise RuntimeError((out.stderr or out.stdout or "docker stats failed").strip()[:300])
    rows: list[dict[str, Any]] = []
    for line in out.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        parsed = _parse_docker_stats_line(line)
        if parsed:
            rows.append(parsed)
    return rows


def rank_top_consumers(
    rows: list[dict[str, Any]], cores: int = 1, limit: int = 3
) -> list[dict[str, Any]]:
    """Return the top consumers ranked by highest share of host CPU or RAM."""
    cpu_denominator = max(1.0, float(cores or 1) * 100.0)
    scored: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        cpu_share = float(row.get("cpu_percent") or 0.0) / cpu_denominator
        mem_share = float(row.get("memory_percent") or 0.0) / 100.0
        scored.append((max(cpu_share, mem_share), dict(row)))
    scored.sort(key=lambda pair: (pair[0], pair[1].get("name", "")), reverse=True)
    return [row for _, row in scored[: max(0, limit)]]


def collect_top_consumers(
    cores: int = 1,
    limit: int = 3,
    cache_ttl: float = _TOP_CACHE_TTL,
    fetcher: Any | None = None,
) -> list[dict[str, Any]]:
    global _top_cache
    now = time.time()
    with _top_lock:
        ts, cached = _top_cache
        if fetcher is None and cache_ttl > 0 and cached and now - ts < cache_ttl:
            rows = cached
        else:
            try:
                rows = (fetcher or _fetch_docker_stats)()
            except Exception:
                rows = []
            if fetcher is None:
                _top_cache = (now, rows)
    return rank_top_consumers(rows, cores=cores, limit=limit)


def collect_resources_with_consumers(resources_url: str = "") -> dict[str, Any]:
    data = collect_resources(resources_url)
    cores = int((data.get("cpu") or {}).get("cores") or 1)
    data["top_consumers"] = collect_top_consumers(cores=cores, limit=3)
    return data
