"""DB 엔진/세션 생성.

엔진은 앱마다 만들어 app.state 에 보관한다(테스트에서 임시 DB를 쓰기 위함).
"""
from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


def make_engine(url: str) -> Engine:
    is_sqlite = url.startswith("sqlite")
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False} if is_sqlite else {},
    )
    if is_sqlite:
        # SQLite 는 기본적으로 외래키 제약(ON DELETE CASCADE 등)이 꺼져 있다.
        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _record):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db(request: Request) -> Iterator[Session]:
    db: Session = request.app.state.SessionLocal()
    try:
        yield db
    finally:
        db.close()


def upgrade_schema(engine: Engine) -> None:
    """예전 스키마로 만든 데모 DB 에 지각 기능 컬럼을 더한다(여러 번 호출해도 안전).

    - lecture: started_at(촬영 시작 시각), late_minutes(지각 인정 시간) 추가
    - attendance: present(Boolean) → status('present' | 'late' | 'absent').
      기존 present=true 는 'present', false 는 'absent' 로 옮긴다.

    create_all 은 이미 있는 테이블의 컬럼을 바꾸지 않아서 필요하다.
    실제 usaint 와 연동할 때는 create_all 처럼 이 함수도 부르지 않는다.
    """
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    with engine.begin() as conn:
        if "lecture" in tables:
            cols = {c["name"] for c in insp.get_columns("lecture")}
            if "started_at" not in cols:
                conn.execute(text("ALTER TABLE lecture ADD COLUMN started_at DATETIME"))
            if "late_minutes" not in cols:
                conn.execute(text("ALTER TABLE lecture ADD COLUMN late_minutes INTEGER"))
        if "attendance" in tables:
            cols = {c["name"] for c in insp.get_columns("attendance")}
            if "status" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE attendance "
                        "ADD COLUMN status VARCHAR(10) NOT NULL DEFAULT 'absent'"
                    )
                )
                if "present" in cols:
                    conn.execute(text("UPDATE attendance SET status = 'present' WHERE present"))
            if "present" in cols:
                conn.execute(text("ALTER TABLE attendance DROP COLUMN present"))
