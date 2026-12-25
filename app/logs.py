import json
import os
from datetime import UTC, datetime


def now():
    return datetime.now(UTC).isoformat()


class Events:
    """Append structured events. Messages are authored here or by the service,
    never made from user data, request URLs, subprocess output or exceptions."""

    def __init__(self, folder):
        self.folder = folder
        self.last = next(self.read(), {}).get("id", 0)

    def path(self, index):
        return self.folder / f"events.{index}.log"

    def write(self, kind, message, failed=False, **ids):
        self.last += 1
        event = dict(id=self.last, time=now(), type=kind, message=message, failed=failed, **ids)
        path = self.path(0)
        if path.exists() and path.stat().st_size >= 1_048_576:
            for i in range(3, -1, -1):
                if self.path(i).exists():
                    self.path(i).replace(self.path(i + 1))
        with os.fdopen(os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600), "a") as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")

    def read(self):
        for i in range(5):
            path = self.path(i)
            if path.exists():
                for line in reversed(path.read_text().splitlines()):
                    try:
                        yield json.loads(line)
                    except ValueError:
                        continue

    def search(self, kind, query, before, limit):
        items = []
        total = 0
        for event in self.read():
            if kind and kind != event["type"]:
                continue
            if query.casefold() not in (event["message"] + " #" + str(event["id"])).casefold():
                continue
            total += 1
            if (not before or event["id"] < before) and len(items) <= limit:
                items.append(event)
        return dict(
            items=items[:limit],
            total=total,
            next_before_id=items[limit - 1]["id"] if len(items) > limit else None,
        )
