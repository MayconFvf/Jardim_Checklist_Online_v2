# offline_queue.py - COMPATÍVEL (sem depender só de page.client_storage)

_STORAGE_KEY = "offline_queue_items"
_mem_fallback = {"items": []}  # fallback em memória (se não tiver storage)


def _has_client_storage(page) -> bool:
    return hasattr(page, "client_storage") and page.client_storage is not None


def _get_raw(page):
    if _has_client_storage(page):
        return page.client_storage.get(_STORAGE_KEY)
    # fallback
    return _mem_fallback.get("items")


def _set_raw(page, value):
    if _has_client_storage(page):
        page.client_storage.set(_STORAGE_KEY, value)
        return
    _mem_fallback["items"] = value


def get_all(page):
    raw = _get_raw(page)
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    # se vier string/qualquer coisa estranha, tenta normalizar
    return []


def enqueue(page, payload: dict):
    fila = get_all(page)
    fila.append(payload)
    _set_raw(page, fila)


def count(page) -> int:
    return len(get_all(page))


def remove_indexes(page, indexes: set[int]):
    fila = get_all(page)
    nova = [item for i, item in enumerate(fila) if i not in indexes]
    _set_raw(page, nova)