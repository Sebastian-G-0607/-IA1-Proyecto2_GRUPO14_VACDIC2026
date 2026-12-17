from __future__ import annotations

import json
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from robotin.config.settings import BASE_DIR

LOG_DIR = BASE_DIR / "logs"
LOG_FILE = LOG_DIR / "robotin.log"


@dataclass(frozen=True)
class AuditLogEntry:
    timestamp: str
    role: str
    message: str
    tool: str
    error: str


class RobotinLogger:
    def __init__(self, max_memory_entries: int = 250) -> None:
        self._entries: deque[AuditLogEntry] = deque(maxlen=max_memory_entries)
        LOG_DIR.mkdir(parents=True, exist_ok=True)

    def log(
        self,
        role: str,
        message: str,
        tool: str = "-",
        error: str = "",
    ) -> AuditLogEntry:
        entry = AuditLogEntry(
            timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            role=(role or "anonimo").strip(),
            message=message.strip(),
            tool=(tool or "-").strip(),
            error=(error or "").strip(),
        )
        self._entries.append(entry)
        try:
            with LOG_FILE.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(asdict(entry), ensure_ascii=False) + "\n")
        except OSError:
            pass
        return entry

    def recent(self, limit: int = 50) -> list[AuditLogEntry]:
        items = list(self._entries)
        return items[-limit:]


_GLOBAL_LOGGER = RobotinLogger()


def get_logger() -> RobotinLogger:
    return _GLOBAL_LOGGER
