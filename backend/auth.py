# backend/auth.py
import hashlib

def hash_senha(senha: str) -> str:
    senha = (senha or "").strip()
    return hashlib.sha256(senha.encode("utf-8")).hexdigest()