"""Read-only resident memory for the local SurrealDB processes."""
from pathlib import Path


def surreal_memory(proc_root=Path("/proc")):
    unknown = {"surrealdb_bytes": None, "surrealdb_state": "unavailable"}
    try:
        processes = list(Path(proc_root).iterdir())
    except OSError:
        return unknown
    total = 0
    found = False
    inaccessible = False
    for path in processes:
        if not path.name.isdigit():
            continue
        try:
            name = (path / "comm").read_text().strip()
        except FileNotFoundError:
            continue
        except OSError:
            inaccessible = True
            continue
        if name != "surreal":
            continue
        found = True
        try:
            fields = (path / "status").read_text().splitlines()
            rss = next(line for line in fields if line.startswith("VmRSS:"))
            total += int(rss.split()[1]) * 1024
        except (OSError, ValueError, StopIteration):
            return unknown
    if found:
        return {"surrealdb_bytes": total, "surrealdb_state": "running"}
    if inaccessible:
        return unknown
    return {"surrealdb_bytes": 0, "surrealdb_state": "stopped"}
