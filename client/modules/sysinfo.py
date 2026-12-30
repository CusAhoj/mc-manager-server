"""System information collection."""

from __future__ import annotations

import platform
import sys
import time
from datetime import UTC, datetime

import psutil

from client import __version__ as CLIENT_VERSION
from shared.platform_utils import (
    get_architecture,
    get_os_type,
    get_os_version,
    is_rosetta,
)

_AGENT_START = time.time()


def _cpu_model() -> str:
    """Best-effort CPU model string for the current platform."""
    os_type = get_os_type()
    if os_type.value == "macOS":
        try:
            import subprocess

            result = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    elif os_type.value == "Windows":
        processor = platform.processor()
        if processor:
            return processor
    return platform.processor() or platform.machine() or "Unknown"


def get_system_info() -> dict:
    memory = psutil.virtual_memory()
    return {
        "hostname": platform.node(),
        "os_type": get_os_type().value,
        "os_version": get_os_version(),
        "architecture": get_architecture().value,
        "cpu_model": _cpu_model(),
        "cpu_cores_physical": psutil.cpu_count(logical=False),
        "cpu_cores_logical": psutil.cpu_count(logical=True),
        "ram_total": memory.total,
        "ram_available": memory.available,
        "uptime_seconds": time.time() - psutil.boot_time(),
        "app_version": CLIENT_VERSION,
        "python_version": platform.python_version(),
        "is_rosetta": is_rosetta(),
    }


def get_uptime() -> dict:
    boot = psutil.boot_time()
    return {
        "system_uptime_seconds": time.time() - boot,
        "agent_uptime_seconds": time.time() - _AGENT_START,
        "boot_time": datetime.fromtimestamp(boot, tz=UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
    }


def get_cpu_usage(interval: float = 1.0) -> dict:
    # A blocking interval is required for a meaningful first sample.
    total = psutil.cpu_percent(interval=interval)
    per_core = psutil.cpu_percent(interval=None, percpu=True)

    frequency = None
    try:
        freq = psutil.cpu_freq()
        # Apple Silicon reports a placeholder of a few MHz rather than failing,
        # so implausible values are treated as unavailable.
        if freq and freq.current and freq.current >= 100:
            frequency = freq.current
    except (OSError, AttributeError, NotImplementedError):
        # cpu_freq is unavailable on some Apple Silicon and VM configurations.
        pass

    load_average = None
    try:
        load_average = list(psutil.getloadavg())
    except (OSError, AttributeError):
        pass

    return {
        "total_percent": total,
        "per_core_percent": per_core,
        "frequency_mhz": frequency,
        "load_average": load_average,
        "process_count": len(psutil.pids()),
    }


def get_ram_usage(top_n: int = 5) -> dict:
    memory = psutil.virtual_memory()
    swap = psutil.swap_memory()

    processes = []
    for proc in psutil.process_iter(["name", "memory_info"]):
        try:
            info = proc.info
            mem = info.get("memory_info")
            if mem is None:
                continue
            processes.append({"name": info.get("name") or "?", "rss": mem.rss})
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    processes.sort(key=lambda p: p["rss"], reverse=True)

    return {
        "total": memory.total,
        "available": memory.available,
        "used": memory.used,
        "percent": memory.percent,
        "swap_total": swap.total,
        "swap_used": swap.used,
        "swap_percent": swap.percent,
        "top_processes": processes[:top_n],
    }


def get_disk_usage(path: str | None = None) -> dict:
    partitions = []

    if path:
        try:
            usage = psutil.disk_usage(path)
            partitions.append(
                {
                    "mountpoint": path,
                    "fstype": "",
                    "total": usage.total,
                    "used": usage.used,
                    "free": usage.free,
                    "percent": usage.percent,
                }
            )
            return {"partitions": partitions}
        except (OSError, PermissionError) as exc:
            return {"partitions": [], "error": str(exc)}

    for part in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except (PermissionError, OSError):
            # Unreadable mounts (e.g. ejected volumes) are skipped.
            continue
        partitions.append(
            {
                "device": part.device,
                "mountpoint": part.mountpoint,
                "fstype": part.fstype,
                "total": usage.total,
                "used": usage.used,
                "free": usage.free,
                "percent": usage.percent,
            }
        )
    return {"partitions": partitions}


def get_processes(sort_by: str = "cpu", limit: int = 25, name_filter: str | None = None) -> dict:
    # Prime cpu_percent so the second read returns a real delta.
    for proc in psutil.process_iter():
        try:
            proc.cpu_percent(interval=None)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    time.sleep(0.5)

    entries = []
    for proc in psutil.process_iter(["pid", "name", "memory_info", "username"]):
        try:
            info = proc.info
            name = info.get("name") or "?"
            if name_filter and name_filter.lower() not in name.lower():
                continue
            mem = info.get("memory_info")
            entries.append(
                {
                    "pid": info.get("pid"),
                    "name": name,
                    "cpu_percent": proc.cpu_percent(interval=None),
                    "memory_rss": mem.rss if mem else 0,
                    "username": info.get("username") or "",
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    total_count = len(entries)
    key_funcs = {
        "cpu": lambda e: (-(e["cpu_percent"] or 0), e["name"].lower()),
        "memory": lambda e: (-(e["memory_rss"] or 0), e["name"].lower()),
        "name": lambda e: e["name"].lower(),
        "pid": lambda e: e["pid"] or 0,
    }
    entries.sort(key=key_funcs.get(sort_by, key_funcs["cpu"]))

    return {
        "processes": entries[:limit],
        "total_count": total_count,
        "sort_by": sort_by,
    }


def get_device_info(device_id: str, device_name: str) -> dict:
    return {
        "device_id": device_id,
        "device_name": device_name,
        "os_type": get_os_type().value,
        "os_version": get_os_version(),
        "architecture": get_architecture().value,
        "app_version": CLIENT_VERSION,
        "hostname": platform.node(),
    }


def python_version() -> str:
    return sys.version.split()[0]
