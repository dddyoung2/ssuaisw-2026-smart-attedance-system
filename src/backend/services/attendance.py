"""출석 처리 흐름.

① 회차 시작(카메라 화면의 '촬영 시작'): 수강생 전원의 attendance 행을 결석(absent)으로 준비하고
   촬영 시작 시각(lecture.started_at)과 지각 인정 시간(lecture.late_minutes)을 기록.
   한 회차는 한 번만 시작한다. 다시 시작하려면 먼저 출결 초기화(reset_lecture)를 한다.
② 사진 처리: 수강생 임베딩 조회 → 얼굴 엔진 → 1:1 매칭 → 출결 상태 기록
             → 박스 친 사진 저장(lecture.photo_path) + 미매칭 얼굴 크롭 저장(촬영 시작 사진만)
③ 출결 현황: 학생별 출결 상태 + 요약
④ 출결 초기화(카메라 화면의 '출결 초기화'): 그 회차만 전원 결석 + 촬영 시작 기록 삭제
   + 그 회차의 수업 사진·미매칭 얼굴 크롭 파일 삭제

출결 판정 (judge_status, 서버가 사진을 받은 시각 기준)
- 촬영 시작 버튼을 누르고 바로 찍은 사진(start_shot)  → 출석
- 그 뒤 지각 마감(started_at + late_minutes)까지 찍은 사진 → 지각
- 지각 마감 이후 사진 → 기록하지 않음(아직 인식되지 않은 학생은 결석으로 남음)
- 상태는 결석 → 지각 → 출석, 높은 쪽으로만 바뀐다(이미 출석인 학생은 지각으로 내려가지 않음)
- 촬영을 시작하지 않은 회차에 올린 사진은 기준 시각이 없으므로 출석

SQL 은 services/usaint.py 를 통해서만 실행한다. commit 은 호출자(라우터)가 한다.
업로드 원본은 저장하지 않는다. 파일 저장은 services/storage.py 가 한다.
"""
from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass

import numpy as np
from sqlalchemy.orm import Session

from ..config import Settings
from ..face_engine import FaceEngine
from ..models import STATUS_LATE, STATUS_PRESENT
from . import storage, usaint
from .recognition import build_gallery, match_one_to_one
from .usaint import LectureInfo

logger = logging.getLogger(__name__)

DEFAULT_LATE_MINUTES = 10  # 지각 인정 시간을 보내지 않았을 때 (카메라 화면의 기본값과 같음)
# 촬영 시작 사진은 시작 후 이 시간 안에 도착해야 출석으로 인정한다(늦게 온 요청이 출석을 주지 않게).
START_SHOT_SEC = 60
# 지각 마감 시각에 찍은 사진은 업로드에 시간이 걸려 마감 직후에 도착한다. 그만큼 지각으로 인정한다.
LATE_GRACE_SEC = 30


@dataclass(frozen=True)
class Summary:
    total: int
    present: int  # 출석
    late: int  # 지각
    absent: int  # 결석


@dataclass(frozen=True)
class StartResult:
    student_count: int  # 수강생 수
    created: int  # 이번에 새로 만든 attendance 행 수
    started_at: dt.datetime  # 촬영 시작 시각 (출결 기준)
    late_until: dt.datetime  # 지각 마감 시각


class AlreadyStarted(Exception):
    """이미 촬영을 시작한 회차를 다시 시작하려 할 때. 출결 초기화 후에 다시 시작한다."""


@dataclass(frozen=True)
class PhotoResult:
    face_count: int  # 사진에서 검출된 얼굴 수
    matched_count: int  # 수강생과 매칭된 얼굴 수
    unmatched_count: int  # 수강생과 매칭되지 않은 얼굴 수 (크롭은 촬영 시작 사진에서만 저장)
    photo_path: str  # 박스 친 수업 사진 (data_dir 기준 상대경로, lecture.photo_path)
    status: str | None  # 이 사진으로 기록한 상태: present | late | None(지각 마감 이후라 기록 안 함)
    summary: Summary


def start_lecture(
    db: Session, lecture: LectureInfo, late_minutes: int, now: dt.datetime
) -> StartResult:
    """출결 기준을 정한다: 촬영 시작 시각(now)과 지각 인정 시간을 기록하고,
    수강생 attendance 행이 없으면 결석으로 만든다(있으면 그대로).

    이미 시작한 회차면 AlreadyStarted. 시작 사진(출석 기준)을 다시 찍어 지각생이 출석이 되지 않도록
    다시 시작하려면 reset_lecture 로 출결을 먼저 초기화해야 한다.
    """
    if lecture.started_at is not None:
        raise AlreadyStarted
    student_count, created = usaint.ensure_attendance_rows(db, lecture)
    usaint.set_lecture_start(db, lecture.lecture_id, now, late_minutes)
    return StartResult(
        student_count=student_count,
        created=created,
        started_at=now,
        late_until=now + dt.timedelta(minutes=late_minutes),
    )


def reset_lecture(db: Session, lecture: LectureInfo) -> tuple[int, Summary]:
    """그 회차의 출결 초기화(DB): 전원 결석 + 촬영 시작 기록·수업 사진 경로 삭제(다시 촬영 시작 가능).

    사진 파일은 호출자가 commit 한 뒤 storage.delete_lecture_shots 로 지운다
    (DB 가 실패했는데 사진만 사라지는 일이 없게). 반환: (결석으로 되돌린 학생 수, 요약)
    """
    count = usaint.reset_attendance(db, lecture.lecture_id)
    return count, summarize(db, lecture.lecture_id)


def judge_status(lecture: LectureInfo, now: dt.datetime, start_shot: bool) -> str | None:
    """사진을 받은 시각(now)으로 이 사진에서 인식된 학생의 상태를 정한다. None 이면 기록하지 않는다."""
    late_until = lecture.late_until
    if lecture.started_at is None or late_until is None:
        return STATUS_PRESENT  # 촬영을 시작하지 않은 회차: 지각 기준이 없다
    if start_shot and now - lecture.started_at <= dt.timedelta(seconds=START_SHOT_SEC):
        return STATUS_PRESENT
    if now <= late_until + dt.timedelta(seconds=LATE_GRACE_SEC):
        return STATUS_LATE
    return None


def process_photo(
    db: Session,
    lecture: LectureInfo,
    image: np.ndarray,
    engine: FaceEngine,
    settings: Settings,
    *,
    start_shot: bool = False,
    now: dt.datetime | None = None,
) -> PhotoResult:
    """now: 사진을 받은 시각(기본값: 지금). 얼굴 처리에 시간이 걸리므로 호출자가 요청을 받자마자 잰다."""
    now = now or dt.datetime.now()
    status = judge_status(lecture, now, start_shot)

    # start 를 거치지 않았어도 출석이 누락되지 않도록 행을 먼저 준비한다.
    usaint.ensure_attendance_rows(db, lecture)

    # 그 회차 과목의 수강생 임베딩만 (전체 학생과 비교하지 않음)
    gallery = build_gallery(usaint.enrolled_embeddings(db, lecture.course_code), engine.dim)
    if gallery.skipped:
        logger.warning(
            "임베딩 차원이 %d이 아닌 수강생 %d명을 비교에서 제외했습니다. "
            "scripts/compute_embeddings.py 로 다시 계산하세요.",
            engine.dim,
            gallery.skipped,
        )

    faces = engine.detect_and_embed(image)
    matches = match_one_to_one([emb for _, emb in faces], gallery, settings.threshold)
    newly = (
        usaint.mark_status(db, lecture.lecture_id, [m.student_id for m in matches], status)
        if status
        else 0
    )

    # FD 결과로 박스 친 사진을 저장하고, 사진 경로를 lecture.photo_path 에 기록.
    # 미등록 인원(미매칭 얼굴) 크롭은 촬영 시작 사진(출석으로 인정된 시작 사진) 한 장에서만 저장한다.
    matched_by_face = {m.face_index: m.student_id for m in matches}
    saved = storage.save_lecture_shot(
        settings,
        lecture.lecture_id,
        image,
        boxes=[box for box, _ in faces],
        matched=[i in matched_by_face for i in range(len(faces))],
        labels=[matched_by_face.get(i) for i in range(len(faces))],
        now=now,  # 파일 이름의 촬영 시각 = 사진을 받은 시각 (얼굴 처리 시간 제외)
        save_unmatched=start_shot and status == STATUS_PRESENT,
    )
    usaint.set_lecture_photo_path(db, lecture.lecture_id, saved.photo_path)

    summary = summarize(db, lecture.lecture_id)
    logger.info(
        "회차 %d 사진(%s): 얼굴 %d개, 매칭 %d명(새로 기록 %d명), 비교 수강생 %d명, "
        "출석 %d · 지각 %d · 결석 %d",
        lecture.lecture_id,
        status or "지각 마감 이후",
        len(faces),
        len(matches),
        newly,
        len(gallery.student_ids),
        summary.present,
        summary.late,
        summary.absent,
    )
    return PhotoResult(
        face_count=len(faces),
        matched_count=len(matches),
        unmatched_count=len(faces) - len(matches),
        photo_path=saved.photo_path,
        status=status,
        summary=summary,
    )


def attendance_list(db: Session, lecture_id: int) -> tuple[list[tuple[str, str, str]], Summary]:
    rows = usaint.attendance_rows(db, lecture_id)
    return rows, _summary(rows)


def summarize(db: Session, lecture_id: int) -> Summary:
    return _summary(usaint.attendance_rows(db, lecture_id))


def _summary(rows: list[tuple[str, str, str]]) -> Summary:
    present = sum(1 for _, _, st in rows if st == STATUS_PRESENT)
    late = sum(1 for _, _, st in rows if st == STATUS_LATE)
    return Summary(total=len(rows), present=present, late=late, absent=len(rows) - present - late)
