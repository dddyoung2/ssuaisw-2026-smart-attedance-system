"""수업 회차: 정보, 시작, 사진 처리, 출결 현황, 출결 초기화, 박스 친 수업 사진, 미매칭 얼굴.

회차는 과목 홈(GET /courses/{code}/lectures)에서 먼저 고른다.
"""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from ..config import Settings
from ..database import get_db
from ..deps import get_engine, get_lecture_or_404, get_settings_dep
from ..face_engine import FaceEngine
from ..schemas import (
    AttendanceOut,
    AttendanceStudentOut,
    LectureOut,
    LectureShotOut,
    LectureShotsOut,
    PhotoResultOut,
    ResetOut,
    StartIn,
    StartOut,
    SummaryOut,
    UnmatchedFaceOut,
    UnmatchedOut,
    UnmatchedShotOut,
)
from ..services import attendance as att
from ..services import storage
from ..services.usaint import LectureInfo

router = APIRouter(prefix="/lectures", tags=["lectures"])


def _lecture_out(lec: LectureInfo) -> LectureOut:
    return LectureOut(
        lecture_id=lec.lecture_id,
        course_code=lec.course_code,
        course_name=lec.course_name,
        week=lec.week,
        session_no=lec.session_no,
        date=lec.date,
        room_no=lec.room_no,
        started_at=lec.started_at,
        late_until=lec.late_until,
    )


def _summary_out(s: att.Summary) -> SummaryOut:
    return SummaryOut(total=s.total, present=s.present, late=s.late, absent=s.absent)


@router.get("/{lecture_id}", response_model=LectureOut, summary="수업 회차 정보")
def get_lecture(lecture: LectureInfo = Depends(get_lecture_or_404)):
    return _lecture_out(lecture)


@router.post(
    "/{lecture_id}/start",
    response_model=StartOut,
    summary="촬영 시작: 출결 기준 시각·지각 인정 시간 기록 + 수강생 출석 행 준비",
    responses={409: {"description": "이미 촬영을 시작한 회차 (출결 초기화 후 다시 시작)"}},
)
def start_lecture(
    body: StartIn | None = Body(None),
    lecture: LectureInfo = Depends(get_lecture_or_404),
    db: Session = Depends(get_db),
):
    now = dt.datetime.now()
    late_minutes = body.late_minutes if body else att.DEFAULT_LATE_MINUTES
    try:
        result = att.start_lecture(db, lecture, late_minutes, now)
    except att.AlreadyStarted:
        raise HTTPException(
            409, "이미 촬영을 시작한 회차예요. 출결 초기화를 한 뒤 다시 시작해 주세요."
        ) from None
    db.commit()
    return StartOut(
        lecture_id=lecture.lecture_id,
        student_count=result.student_count,
        created=result.created,
        started_at=result.started_at,
        late_until=result.late_until,
    )


@router.post(
    "/{lecture_id}/photos",
    response_model=PhotoResultOut,
    summary="단체 사진 → 검출·인식 → 수강생 1:1 매칭 → 출석·지각 기록 + 박스 사진·미매칭 얼굴 저장",
)
def upload_photo(
    photo: UploadFile = File(..., description="강의실 단체 사진 (jpg/jpeg/png)"),
    start_shot: bool = Form(
        False, description="촬영 시작 버튼을 누르고 바로 찍은 사진이면 true (인식된 학생 = 출석)"
    ),
    lecture: LectureInfo = Depends(get_lecture_or_404),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
    engine: FaceEngine = Depends(get_engine),
):
    received_at = dt.datetime.now()  # 출결 판정 기준 (얼굴 처리 시간은 빼고)
    image = storage.decode_image(storage.read_upload(photo, settings))
    result = att.process_photo(
        db, lecture, image, engine, settings, start_shot=start_shot, now=received_at
    )
    db.commit()
    return PhotoResultOut(
        face_count=result.face_count,
        matched_count=result.matched_count,
        unmatched_count=result.unmatched_count,
        photo_path=result.photo_path,
        status=result.status,
        summary=_summary_out(result.summary),
    )


@router.get("/{lecture_id}/attendance", response_model=AttendanceOut, summary="출결 현황")
def get_attendance(
    lecture: LectureInfo = Depends(get_lecture_or_404), db: Session = Depends(get_db)
):
    rows, summary = att.attendance_list(db, lecture.lecture_id)
    return AttendanceOut(
        lecture=_lecture_out(lecture),
        summary=_summary_out(summary),
        students=[AttendanceStudentOut(student_id=s, name=n, status=st) for s, n, st in rows],
    )


@router.post(
    "/{lecture_id}/reset",
    response_model=ResetOut,
    summary="출결 초기화: 이 회차만 전원 결석 + 촬영 시작 기록·수업 사진·미매칭 얼굴 삭제",
)
def reset_attendance(
    lecture: LectureInfo = Depends(get_lecture_or_404),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
):
    count, summary = att.reset_lecture(db, lecture)
    db.commit()
    deleted = storage.delete_lecture_shots(settings, lecture.lecture_id)  # DB 를 먼저 확정한 뒤
    return ResetOut(
        lecture_id=lecture.lecture_id,
        reset_count=count,
        deleted_photos=deleted,
        summary=_summary_out(summary),
    )


@router.get(
    "/{lecture_id}/shots",
    response_model=LectureShotsOut,
    summary="얼굴에 박스를 친 수업 사진 목록 (촬영 순, 오래된 사진 먼저)",
)
def list_lecture_shots(
    lecture: LectureInfo = Depends(get_lecture_or_404),
    settings: Settings = Depends(get_settings_dep),
):
    shots = storage.list_shots(settings, lecture.lecture_id)
    return LectureShotsOut(
        count=len(shots),
        shots=[
            LectureShotOut(
                taken_at=s.taken_at, url=f"/lectures/{lecture.lecture_id}/shots/{s.filename}"
            )
            for s in shots
        ],
    )


@router.get(
    "/{lecture_id}/shots/{filename}",
    response_class=FileResponse,
    summary="박스 친 수업 사진 이미지",
)
def get_lecture_shot(
    filename: str,
    lecture: LectureInfo = Depends(get_lecture_or_404),
    settings: Settings = Depends(get_settings_dep),
):
    path = storage.shot_file(settings, lecture.lecture_id, filename)
    if path is None:
        raise HTTPException(404, "수업 사진을 찾을 수 없습니다.")
    # 파일 이름에 촬영 시각이 들어 있어 내용이 바뀌지 않는다 → 캐시해도 안전
    return FileResponse(
        path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"}
    )


@router.get(
    "/{lecture_id}/unmatched",
    response_model=UnmatchedOut,
    summary="수강생과 매칭되지 않은 얼굴 크롭 목록 (사진별, 최근 사진 먼저)",
)
def list_unmatched_faces(
    lecture: LectureInfo = Depends(get_lecture_or_404),
    settings: Settings = Depends(get_settings_dep),
):
    faces = storage.list_unmatched(settings, lecture.lecture_id)
    shots: list[UnmatchedShotOut] = []
    for f in faces:
        if not shots or shots[-1].taken_at != f.taken_at:
            shots.append(UnmatchedShotOut(taken_at=f.taken_at, faces=[]))
        shots[-1].faces.append(
            UnmatchedFaceOut(url=f"/lectures/{lecture.lecture_id}/unmatched/{f.filename}")
        )
    return UnmatchedOut(count=len(faces), shots=shots)


@router.get(
    "/{lecture_id}/unmatched/{filename}",
    response_class=FileResponse,
    summary="미매칭 얼굴 크롭 이미지",
)
def get_unmatched_face(
    filename: str,
    lecture: LectureInfo = Depends(get_lecture_or_404),
    settings: Settings = Depends(get_settings_dep),
):
    path = storage.unmatched_file(settings, lecture.lecture_id, filename)
    if path is None:
        raise HTTPException(404, "얼굴 사진을 찾을 수 없습니다.")
    # 파일 이름에 촬영 시각이 들어 있어 내용이 바뀌지 않는다 → 캐시해도 안전
    return FileResponse(
        path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"}
    )
