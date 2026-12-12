"""usaint DB 접근 계층.

usaint DB 를 읽고 쓰는 SQL 은 모두 이 파일에만 둔다.
나중에 실제 usaint(학사 포털)와 연동할 때 이 파일만 바꾸면 된다.

- 읽기: 강의실, 과목(+회차 수), 회차, 수강생(+임베딩), 출석 현황
- 쓰기: 출석(attendance) 행 준비·출결 상태(status) 기록·초기화, 촬영 시작 시각·지각 인정 시간,
        수업 사진 경로(lecture.photo_path), 학생 임베딩(사전 추출 스크립트용)

commit 은 호출자(서비스/스크립트)가 한다.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, joinedload

from ..models import (
    STATUS_ABSENT,
    STATUS_LATE,
    STATUS_PRESENT,
    Attendance,
    Course,
    Enrollment,
    Lecture,
    Room,
    Student,
)


@dataclass(frozen=True)
class CourseInfo:
    course_code: str
    course_name: str
    lecture_count: int  # 그 과목의 회차(lecture) 수 = 대면 수업 출결 수


@dataclass(frozen=True)
class LectureInfo:
    lecture_id: int
    course_code: str
    course_name: str
    room_no: str
    week: int
    session_no: int
    date: dt.date
    started_at: dt.datetime | None = None  # 촬영을 시작한 시각 (시작 전에는 None)
    late_minutes: int | None = None  # 지각 인정 시간(분)

    @property
    def late_until(self) -> dt.datetime | None:
        """지각 마감 시각. 이 시각까지 인식되면 지각, 그 뒤로는 결석."""
        if self.started_at is None or self.late_minutes is None:
            return None
        return self.started_at + dt.timedelta(minutes=self.late_minutes)


def _info(lec: Lecture) -> LectureInfo:
    return LectureInfo(
        lecture_id=lec.lecture_id,
        course_code=lec.course_code,
        course_name=lec.course.course_name,
        room_no=lec.room_no,
        week=lec.week,
        session_no=lec.session_no,
        date=lec.date,
        started_at=lec.started_at,
        late_minutes=lec.late_minutes,
    )


# ---------------------------------------------------------------------------
# 읽기
# ---------------------------------------------------------------------------
def list_rooms(db: Session) -> list[Room]:
    return list(db.scalars(select(Room).order_by(Room.room_no)))


def list_courses(db: Session) -> list[CourseInfo]:
    """과목 목록 + 과목별 회차 수 (CLASS ⟕ LECTURE). 과목명 순, 같으면 과목코드 순."""
    q = (
        select(Course.course_code, Course.course_name, func.count(Lecture.lecture_id))
        .outerjoin(Lecture, Lecture.course_code == Course.course_code)
        .group_by(Course.course_code, Course.course_name)
        .order_by(Course.course_name, Course.course_code)
    )
    return [CourseInfo(code, name, int(n)) for code, name, n in db.execute(q)]


def get_course(db: Session, course_code: str) -> Course | None:
    return db.get(Course, course_code)


def course_lectures(db: Session, course_code: str) -> list[Lecture]:
    """그 과목의 회차 목록. 수업일 → 주차 → 차수 순."""
    return list(
        db.scalars(
            select(Lecture)
            .where(Lecture.course_code == course_code)
            .order_by(Lecture.date, Lecture.week, Lecture.session_no, Lecture.lecture_id)
        )
    )


def get_lecture(db: Session, lecture_id: int) -> LectureInfo | None:
    lec = db.scalars(
        select(Lecture)
        .where(Lecture.lecture_id == lecture_id)
        .options(joinedload(Lecture.course))
    ).first()
    return _info(lec) if lec else None


def enrolled_student_ids(db: Session, course_code: str) -> list[str]:
    return list(
        db.scalars(
            select(Enrollment.student_id)
            .where(Enrollment.course_code == course_code)
            .order_by(Enrollment.student_id)
        )
    )


def enrolled_embeddings(db: Session, course_code: str) -> list[tuple[str, bytes]]:
    """그 과목 수강생의 (학번, 임베딩). ENROLLMENT ⋈ STUDENT JOIN 한 번으로 조회.

    임베딩이 아직 없는 학생(NULL)은 비교할 수 없으므로 제외한다.
    """
    q = (
        select(Student.student_id, Student.embedding)
        .join(Enrollment, Enrollment.student_id == Student.student_id)
        .where(Enrollment.course_code == course_code, Student.embedding.is_not(None))
        .order_by(Student.student_id)
    )
    return [(sid, blob) for sid, blob in db.execute(q)]


def attendance_rows(db: Session, lecture_id: int) -> list[tuple[str, str, str]]:
    """출결 현황: (학번, 이름, 출결 상태). ATTENDANCE ⋈ STUDENT."""
    q = (
        select(Student.student_id, Student.name, Attendance.status)
        .join(Attendance, Attendance.student_id == Student.student_id)
        .where(Attendance.lecture_id == lecture_id)
        .order_by(Student.student_id)
    )
    return [(sid, name, status) for sid, name, status in db.execute(q)]


def students_with_photo(db: Session) -> list[Student]:
    return list(
        db.scalars(
            select(Student).where(Student.photo_path.is_not(None)).order_by(Student.student_id)
        )
    )


# ---------------------------------------------------------------------------
# 쓰기
# ---------------------------------------------------------------------------
def ensure_attendance_rows(db: Session, lecture: LectureInfo) -> tuple[int, int]:
    """수강생 전원의 attendance 행이 없으면 결석(absent)으로 만든다(있으면 그대로).

    반환: (수강생 수, 새로 만든 행 수)
    """
    enrolled = enrolled_student_ids(db, lecture.course_code)
    existing = set(
        db.scalars(
            select(Attendance.student_id).where(Attendance.lecture_id == lecture.lecture_id)
        )
    )
    missing = [sid for sid in enrolled if sid not in existing]
    db.add_all(
        Attendance(lecture_id=lecture.lecture_id, student_id=sid, status=STATUS_ABSENT)
        for sid in missing
    )
    db.flush()
    return len(enrolled), len(missing)


# 이 상태로 기록할 때 바꿔도 되는(더 낮은) 상태들. 높은 상태를 낮추는 경로는 없다.
_LOWER = {
    STATUS_PRESENT: (STATUS_ABSENT, STATUS_LATE),
    STATUS_LATE: (STATUS_ABSENT,),
}


def mark_status(db: Session, lecture_id: int, student_ids: Iterable[str], status: str) -> int:
    """출석(present) 또는 지각(late)으로 기록한다. 결석 → 지각 → 출석, 높은 쪽으로만 바꾼다.

    이미 출석인 학생이 나중 사진에 다시 찍혀도 지각으로 내려가지 않는다.
    반환: 이번에 상태가 바뀐 학생 수
    """
    ids = list(student_ids)
    if not ids:
        return 0
    result = db.execute(
        update(Attendance)
        .where(
            Attendance.lecture_id == lecture_id,
            Attendance.student_id.in_(ids),
            Attendance.status.in_(_LOWER[status]),
        )
        .values(status=status)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount or 0


def set_lecture_start(
    db: Session, lecture_id: int, started_at: dt.datetime, late_minutes: int
) -> None:
    """촬영 시작 시각과 지각 인정 시간을 기록한다."""
    db.execute(
        update(Lecture)
        .where(Lecture.lecture_id == lecture_id)
        .values(started_at=started_at, late_minutes=late_minutes)
        .execution_options(synchronize_session=False)
    )


def reset_attendance(db: Session, lecture_id: int) -> int:
    """그 회차의 출결을 처음 상태로 되돌린다: 모든 attendance 를 결석으로,
    촬영 시작 기록과 수업 사진 경로(lecture.photo_path)를 비운다.

    다른 회차는 건드리지 않는다. 반환: 결석으로 되돌린(출석·지각이던) 학생 수
    """
    result = db.execute(
        update(Attendance)
        .where(Attendance.lecture_id == lecture_id, Attendance.status != STATUS_ABSENT)
        .values(status=STATUS_ABSENT)
        .execution_options(synchronize_session=False)
    )
    db.execute(
        update(Lecture)
        .where(Lecture.lecture_id == lecture_id)
        .values(started_at=None, late_minutes=None, photo_path=None)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount or 0


def set_lecture_photo_path(db: Session, lecture_id: int, photo_path: str | None) -> None:
    """lecture.photo_path 를 바꾼다(가장 최근에 처리한, 박스 친 수업 사진)."""
    db.execute(
        update(Lecture)
        .where(Lecture.lecture_id == lecture_id)
        .values(photo_path=photo_path)
        .execution_options(synchronize_session=False)
    )


def set_student_embedding(db: Session, student_id: str, embedding: bytes | None) -> None:
    db.execute(
        update(Student)
        .where(Student.student_id == student_id)
        .values(embedding=embedding)
        .execution_options(synchronize_session=False)
    )


__all__ = [
    "CourseInfo",
    "LectureInfo",
    "list_rooms",
    "list_courses",
    "get_course",
    "course_lectures",
    "get_lecture",
    "enrolled_student_ids",
    "enrolled_embeddings",
    "attendance_rows",
    "students_with_photo",
    "ensure_attendance_rows",
    "mark_status",
    "set_lecture_start",
    "reset_attendance",
    "set_lecture_photo_path",
    "set_student_embedding",
]
