"""SQLite persistence for M1; no protected business mutation exists yet."""
from pathlib import Path

from sqlalchemy import Text, String, create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class ActionRecord(Base):
    __tablename__ = "actions"
    action_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    action_hash: Mapped[str] = mapped_column(String(71), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)


def create_database(database_url: str) -> Engine:
    url = make_url(database_url)
    if url.drivername not in {"sqlite", "sqlite+pysqlite"} or not url.database or url.database == ":memory:" or url.query:
        raise ValueError("M1 requires a file-backed SQLite database without URL query options")
    Path(url.database).expanduser().parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, connect_args={"timeout": 10})

    @event.listens_for(engine, "connect")
    def configure_sqlite(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    return engine


def initialize_database(engine: Engine) -> None:
    Base.metadata.create_all(engine)
