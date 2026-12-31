"""SQLite persistence for M4; no protected business mutation exists yet."""
from pathlib import Path

from sqlalchemy import Boolean, ForeignKey, Integer, Text, String, UniqueConstraint, create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class ActionRecord(Base):
    __tablename__ = "actions"
    action_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    action_hash: Mapped[str] = mapped_column(String(71), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)



class GovernanceStateRecord(Base):
    __tablename__ = "governance_state"
    __table_args__ = (UniqueConstraint("subject_key", "dimension", "authoritative", "version"),)
    record_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    subject_key: Mapped[str] = mapped_column(String(71), nullable=False, index=True)
    dimension: Mapped[str] = mapped_column(String(32), nullable=False)
    authoritative: Mapped[bool] = mapped_column(Boolean, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)


class DecisionRecord(Base):
    __tablename__ = "decisions"
    decision_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    action_id: Mapped[str] = mapped_column(ForeignKey("actions.action_id"), nullable=False, index=True)
    action_hash: Mapped[str] = mapped_column(String(71), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)



class AuthorizationRecord(Base):
    __tablename__ = "authorizations"
    authorization_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    # Conservative native profile: at most one bound artifact per immutable action
    # and decision. Repeat binding does not mint additional authorizations.
    decision_id: Mapped[str] = mapped_column(ForeignKey("decisions.decision_id"), unique=True, nullable=False)
    action_id: Mapped[str] = mapped_column(ForeignKey("actions.action_id"), unique=True, nullable=False)
    nonce: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)


class AuthorizationConsumptionRecord(Base):
    __tablename__ = "authorization_consumption"
    authorization_id: Mapped[str] = mapped_column(ForeignKey("authorizations.authorization_id"), primary_key=True)
    consumed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # UTC ISO strings; commit-side mutation/atomic consumption belongs to M5.
    consumed_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    execution_id: Mapped[str | None] = mapped_column(String(128), nullable=True)



class ContinuityRecord(Base):
    __tablename__ = "continuity_checks"
    continuity_check_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    authorization_id: Mapped[str] = mapped_column(ForeignKey("authorizations.authorization_id"),
                                                  nullable=False, index=True)
    action_id: Mapped[str] = mapped_column(ForeignKey("actions.action_id"), nullable=False, index=True)
    result: Mapped[str] = mapped_column(String(16), nullable=False)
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
