# offline_queue.py
import json
from pathlib import Path

_STORAGE_FILE = Path.home() / ".jardim_checklist_offline_queue.json"

def _read() -> list[dict]:
    try:
        if not _STORAGE_FILE.exists():
            return []
        return json.loads(_STORAGE_FILE.read_text(encoding="utf-8") or "[]")
    except Exception:
        return []

def _write(data: list[dict]) -> None:
    _STORAGE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

def get_all(page=None) -> list[dict]:
    return _read()

def count(page=None) -> int:
    return len(_read())

def enqueue(page, payload: dict) -> None:
    data = _read()
    data.append(payload)
    _write(data)

def remove_indexes(page, indexes: set[int]) -> None:
    data = _read()
    new_data = [item for i, item in enumerate(data) if i not in indexes]
    _write(new_data)

def clear(page=None) -> None:
    _write([])