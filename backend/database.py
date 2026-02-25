# backend/database.py
import os
import psycopg2
from contextlib import contextmanager
from psycopg2.extras import RealDictCursor

@contextmanager
def get_conn():
    db_url = os.getenv("DATABASE_URL")
    if not db_url:
        raise RuntimeError("DATABASE_URL não definido. Crie backend/.env e defina DATABASE_URL.")

    conn = psycopg2.connect(db_url)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass

def dict_cursor(conn):
    return conn.cursor(cursor_factory=RealDictCursor)