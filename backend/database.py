# backend/database.py
import os
from urllib.parse import urlparse
import psycopg2
from psycopg2.extras import RealDictCursor

def get_conn():
    db_url = os.getenv("DATABASE_URL")
    if not db_url:
        raise RuntimeError("DATABASE_URL não definido. Crie backend/.env e defina DATABASE_URL.")

    # Conecta e já retorna dicts (parecido com sqlite Row)
    conn = psycopg2.connect(db_url, cursor_factory=RealDictCursor)
    return conn