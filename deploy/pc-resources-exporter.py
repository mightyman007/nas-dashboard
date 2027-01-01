#!/usr/bin/env python3
"""Tiny host resource exporter for the PC dashboard agent.

Runs on the PC host (not in a container) so it can read host /proc metrics and
invoke nvidia-smi for GPU utilization. Exposes read-only JSON at /resources.
"""
from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

_prev_lock = threading.Lock()
_prev_cpu: tuple[float, float] | None = None


def _read_cpu_times() -> tuple[float, float]:
    with open("/proc/stat", "r", encoding="utf-8") as f:
        line = f.readline()
    parts = [float(x) for x in line.split()[1:9]]
    while len(parts) < 8:
        parts.append(0.0)
    return sum(parts), parts[3] + parts[4]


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
    return {
        "total_bytes": total,
        "used_bytes": used,
        "available_bytes": available,
        "percent": round(used * 100.0 / total, 1) if total else 0.0,
    }


def _loadavg() -> list[float]:
    try:
        parts = Path("/proc/loadavg").read_text(encoding="utf-8").split()
        return [round(float(x), 2) for x in parts[:3]]
    except Exception:
        return []


def _num(value: str) -> float | None:
    v = value.strip()
    if not v or v.upper() in ("N/A", "[N/A]", "[NOT SUPPORTED]"):
        return None
    try:
        return float(v)
    except ValueError:
        return None


def _gpus() -> tuple[list[dict[str, Any]], str | None]:
    query = (
        "index,name,utilization.gpu,memory.used,memory.total,"
        "temperature.gpu,power.draw,power.limit"
    )
    try:
        r = subprocess.run(
            [
                "nvidia-smi",
                f"--query-gpu={query}",
                "--format=csv,noheader,nounits",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=4,
        )
    except FileNotFoundError:
        return [], "nvidia-smi not found"
    except Exception as e:
        return [], str(e)
    if r.returncode != 0:
        return [], (r.stderr or r.stdout or "nvidia-smi failed").strip()[:300]
    gpus: list[dict[str, Any]] = []
    for line in r.stdout.splitlines():
        cols = [c.strip() for c in line.split(",")]
        if len(cols) < 8:
            continue
        idx = _num(cols[0])
        util = _num(cols[2])
        mem_used = _num(cols[3])
        mem_total = _num(cols[4])
        temp = _num(cols[5])
        power = _num(cols[6])
        power_limit = _num(cols[7])
        mem_used_bytes = int(mem_used * 1024 * 1024) if mem_used is not None else None
        mem_total_bytes = int(mem_total * 1024 * 1024) if mem_total is not None else None
        mem_percent = (
            round(mem_used * 100.0 / mem_total, 1)
            if mem_used is not None and mem_total
            else None
        )
        gpus.append(
            {
                "index": int(idx) if idx is not None else len(gpus),
                "name": cols[1],
                "utilization_percent": util,
                "memory_used_bytes": mem_used_bytes,
                "memory_total_bytes": mem_total_bytes,
                "memory_percent": mem_percent,
                "temperature_c": temp,
                "power_w": power,
                "power_limit_w": power_limit,
            }
        )
    return gpus, None


ENRICH_DB = os.environ.get("ENRICH_DB", "/home/jpeezy/chess-trainer/data/chess.db")
ENRICH_STOCKFISH = os.environ.get("ENRICH_STOCKFISH", "/home/jpeezy/chess-trainer/stockfish")
_enrich_progress_cache: dict[str, Any] = {"t": 0.0, "data": None}


def _enrich_progress() -> tuple[int, int] | None:
    """(analyzed, total) puzzle counts, cached for 10s to stay cheap."""
    now = time.time()
    cached = _enrich_progress_cache["data"]
    if cached is not None and now - _enrich_progress_cache["t"] < 10:
        return cached
    try:
        con = sqlite3.connect(f"file:{ENRICH_DB}?mode=ro", uri=True, timeout=1)
        analyzed = con.execute("SELECT COUNT(*) FROM puzzle_analysis").fetchone()[0]
        total = con.execute("SELECT COUNT(*) FROM puzzles").fetchone()[0]
        con.close()
        _enrich_progress_cache["t"] = now
        _enrich_progress_cache["data"] = (int(analyzed), int(total))
        return _enrich_progress_cache["data"]
    except Exception:
        return cached


def _process_groups() -> list[dict[str, Any]]:
    """Known host-side background jobs worth surfacing as dashboard rows."""
    shards: set[str] = set()
    stockfish = 0
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        except Exception:
            continue
        if not raw:
            continue
        parts = [p.decode("utf-8", "replace") for p in raw.split(b"\0") if p]
        cmd = " ".join(parts)
        m = re.search(r"--shard\s+(\d+)/\d+", cmd)
        if "puzzles/enrichCli.ts" in cmd and m:
            shards.add(m.group(1))
        if parts[0] == ENRICH_STOCKFISH or os.path.basename(parts[0]) == "stockfish" and "chess-trainer/stockfish" in parts[0]:
            stockfish += 1
    out: list[dict[str, Any]] = []
    running = len(shards) > 0
    progress = _enrich_progress()
    prog_txt = ""
    if progress:
        analyzed, total = progress
        pct = round(analyzed * 100.0 / total, 1) if total else 0.0
        prog_txt = f" · {analyzed:,} / {total:,} analyzed ({pct}%)"
    if running or (progress and progress[0] < progress[1]):
        detail = (
            f"{len(shards)} shard(s) · {stockfish} Stockfish process(es){prog_txt}"
            if running
            else f"stopped{prog_txt}"
        )
        out.append(
            {
                "id": "puzzle-enrichment",
                "name": "Puzzle enrichment (Stockfish)",
                "running": running,
                "shards": len(shards),
                "workers": stockfish,
                "detail": detail,
            }
        )
    return out


def collect() -> dict[str, Any]:
    cores = os.cpu_count() or 0
    try:
        cores = len(os.sched_getaffinity(0)) or cores
    except Exception:
        pass
    gpus, gpu_error = _gpus()
    out: dict[str, Any] = {
        "hostname": socket.gethostname(),
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cpu": {"percent": _cpu_percent(), "cores": cores, "load": _loadavg()},
        "memory": _memory(),
        "gpus": gpus,
        "gpu_available": bool(gpus),
        "processes": _process_groups(),
    }
    if gpu_error:
        out["gpu_error"] = gpu_error
    return out


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path.split("?", 1)[0] not in ("/resources", "/"):
            self.send_response(404)
            self.end_headers()
            return
        try:
            body = json.dumps(collect()).encode()
            self.send_response(200)
        except Exception as e:
            body = json.dumps({"error": str(e)}).encode()
            self.send_response(500)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


def main() -> None:
    path = os.environ.get(
        "RESOURCES_PATH",
        "/home/jpeezy/Projects/nas-dashboard/pc-data/resources.json",
    )
    os.makedirs(os.path.dirname(path), exist_ok=True)
    while True:
        try:
            data = collect()
            tmp = f"{path}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, path)
        except Exception:
            pass
        time.sleep(1)


if __name__ == "__main__":
    main()
