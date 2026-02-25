# offline_queue.py
import json
from datetime import datetime, timezone

_STORAGE_KEY = "offline_queue_v1"

def _now_iso():
    return datetime.now(timezone.utc).isoformat()

def get_all(page) -> list[dict]:
    raw = page.client_storage.get(_STORAGE_KEY)
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except Exception:
        return []

def save_all(page, items: list[dict]) -> None:
    page.client_storage.set(_STORAGE_KEY, json.dumps(items, ensure_ascii=False))

def enqueue(page, item: dict) -> None:
    q = get_all(page)
    item.setdefault("created_at", _now_iso())
    item.setdefault("tries", 0)
    q.append(item)
    save_all(page, q)

def count(page) -> int:
    return len(get_all(page))

def clear(page) -> None:
    save_all(page, [])

def remove_indexes(page, indexes_to_remove: set[int]) -> None:
    q = get_all(page)
    q2 = [it for i, it in enumerate(q) if i not in indexes_to_remove]
    save_all(page, q2)