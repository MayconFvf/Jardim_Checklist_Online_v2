import json
import os
import threading

# offline_queue.py - COMPATIVEL (sem depender so de page.client_storage)

_STORAGE_KEY = "offline_queue_items"
_STORAGE_FILE = os.path.join(os.path.dirname(__file__), "offline_queue_store.json")
_mem_fallback = {"items": []}  # fallback em memoria (se nao tiver storage)
_STORAGE_LOCK = threading.RLock()


def _has_client_storage(page) -> bool:
    return hasattr(page, "client_storage") and page.client_storage is not None


def _read_file():
    try:
        if not os.path.exists(_STORAGE_FILE):
            return None
        with open(_STORAGE_FILE, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        if isinstance(data, list):
            return data
    except Exception:
        return None
    return []


def _write_file(value):
    try:
        tmp_path = f"{_STORAGE_FILE}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as fp:
            json.dump(list(value or []), fp, ensure_ascii=False, indent=2)
        os.replace(tmp_path, _STORAGE_FILE)
    except Exception:
        pass


def _get_raw(page):
    file_value = _read_file()
    if file_value is not None:
        _mem_fallback["items"] = list(file_value)
        return file_value

    if _has_client_storage(page):
        try:
            raw = page.client_storage.get(_STORAGE_KEY)
            if isinstance(raw, list):
                _mem_fallback["items"] = list(raw)
                _write_file(raw)
                return raw
        except Exception:
            pass

    # fallback
    return _mem_fallback.get("items")


def _set_raw(page, value):
    normalized = list(value or [])
    _mem_fallback["items"] = normalized
    _write_file(normalized)

    if _has_client_storage(page):
        try:
            page.client_storage.set(_STORAGE_KEY, normalized)
        except Exception:
            pass


def get_all(page):
    with _STORAGE_LOCK:
        raw = _get_raw(page)
        if not raw:
            return []
        if isinstance(raw, list):
            return raw
        if isinstance(raw, str):
            try:
                data = json.loads(raw)
                if isinstance(data, list):
                    return data
            except Exception:
                return []
        # se vier qualquer coisa estranha, tenta normalizar
        return []


def enqueue(page, payload: dict):
    with _STORAGE_LOCK:
        fila = get_all(page)
        fila.append(payload)
        _set_raw(page, fila)


def set_all(page, items: list[dict]):
    with _STORAGE_LOCK:
        _set_raw(page, list(items or []))


def count(page) -> int:
    return len(get_all(page))


def get_legacy_items(page) -> list[dict]:
    return [
        item
        for item in get_all(page)
        if isinstance(item, dict) and not item.get("queued_by_user_id")
    ]


def remove_legacy_items(page) -> int:
    with _STORAGE_LOCK:
        fila = get_all(page)
        nova = [
            item
            for item in fila
            if not isinstance(item, dict) or item.get("queued_by_user_id")
        ]
        removidos = len(fila) - len(nova)
        _set_raw(page, nova)
        return removidos


def remove_indexes(page, indexes: set[int]):
    with _STORAGE_LOCK:
        fila = get_all(page)
        nova = [item for i, item in enumerate(fila) if i not in indexes]
        _set_raw(page, nova)


def get_stuck_items(page) -> list[dict]:
    return [
        item for item in get_all(page)
        if isinstance(item, dict) and item.get("needs_manual_review")
    ]
