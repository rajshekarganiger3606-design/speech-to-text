"""Database setup.

Works with any SQL database that SQLAlchemy supports.
- Local default: SQLite file (zero setup).
- Production: set DATABASE_URL to a PostgreSQL or MySQL URL, e.g.
    postgresql://user:password@host:5432/dbname
"""
import os

from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./data/app.db")

# Some hosts (Heroku, Render) give "postgres://", SQLAlchemy wants "postgresql://".
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

connect_args = {}
if DATABASE_URL.startswith("sqlite"):
    # SQLite needs this flag because FastAPI uses several threads.
    connect_args = {"check_same_thread": False}
    os.makedirs("data", exist_ok=True)

engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


def get_db():
    """FastAPI dependency: gives each request its own DB session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
