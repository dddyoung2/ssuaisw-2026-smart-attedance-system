"""요청/응답 스키마 (Pydantic v2). 임베딩은 어떤 응답에도 포함하지 않는다(개인정보)."""
from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, Field

# 출결 상태: 출석 / 지각 / 결석
Status = Literal["present", "late", "absent"]


class RoomOut(BaseModel):
    room_no: str
    camera: str | None


class CourseOut(BaseModel):
    course_code: str
    course_name: str
    lecture_count: int  # 대면 수업 출결 수 (회차 수)


class CourseDetailOut(BaseModel):
    course_code: str
    course_name: str


class CourseLectureOut(BaseModel):
    """과목 홈의 회차 목록 한 줄."""

    lecture_id: int
    week: int
    session_no: int
    date: dt.date
    room_no: str


class LectureOut(BaseModel):
    lecture_id: int
    course_code: str
    course_name: str
    week: int
    session_no: int
    date: dt.date
    room_no: str
    started_at: dt.datetime | None  # 촬영 시작 시각 = 출결 기준 (시작 전·초기화 후에는 null)
    late_until: dt.datetime | None  # 지각 마감 시각


class StartIn(BaseModel):
    # 지각 인정 시간(분): 촬영 시작 후 이 시간까지 인식되면 지각, 그 뒤로는 결석
    late_minutes: int = Field(10, ge=1, le=60)


class StartOut(BaseModel):
    lecture_id: int
    student_count: int  # 수강생 수
    created: int  # 이번에 새로 만든 출석 행 수 (이미 있으면 0)
    started_at: dt.datetime  # 촬영 시작 시각 = 출결 기준 (서버 로컬 시간)
    late_until: dt.datetime  # 지각 마감 시각


class SummaryOut(BaseModel):
    total: int
    present: int  # 출석
    late: int  # 지각
    absent: int  # 결석


class ResetOut(BaseModel):
    lecture_id: int
    reset_count: int  # 결석으로 되돌린(출석·지각이던) 학생 수
    deleted_photos: int  # 지운 사진 파일 수 (박스 친 수업 사진 + 미매칭 얼굴 크롭)
    summary: SummaryOut


class PhotoResultOut(BaseModel):
    face_count: int  # 사진에서 검출된 얼굴 수
    matched_count: int  # 수강생과 매칭된 얼굴 수 (1:1)
    unmatched_count: int  # 수강생과 매칭되지 않은 얼굴 수 (촬영 시작 사진만 크롭을 저장해 출결 현황에 표시)
    photo_path: str  # 박스 친 수업 사진 경로 (DATA_DIR 기준, lecture.photo_path 에 저장됨)
    # 이 사진에서 인식된 학생을 기록한 상태. null 이면 지각 마감 이후라 기록하지 않음(결석 유지)
    status: Literal["present", "late"] | None
    summary: SummaryOut


class BoxOut(BaseModel):
    x: int
    y: int
    w: int
    h: int


class PreviewOut(BaseModel):
    width: int  # 보낸 이미지의 가로 (박스 좌표 기준)
    height: int
    boxes: list[BoxOut]  # 탐지된 얼굴 박스, 신뢰도 높은 순


class AttendanceStudentOut(BaseModel):
    student_id: str
    name: str
    status: Status


class AttendanceOut(BaseModel):
    lecture: LectureOut  # 촬영 시작 시각·지각 마감 포함
    summary: SummaryOut
    students: list[AttendanceStudentOut]


class UnmatchedFaceOut(BaseModel):
    url: str  # 크롭 이미지 주소 (API 서버 기준 경로)


class UnmatchedShotOut(BaseModel):
    """사진 한 장에서 나온 미매칭 얼굴들."""

    taken_at: dt.datetime  # 서버가 사진을 처리한 시각 (서버 로컬 시간)
    faces: list[UnmatchedFaceOut]


class UnmatchedOut(BaseModel):
    count: int  # 전체 미매칭 얼굴 수
    shots: list[UnmatchedShotOut]  # 최근 사진 먼저


class LectureShotOut(BaseModel):
    taken_at: dt.datetime  # 서버가 사진을 받은 시각 (서버 로컬 시간)
    url: str  # 박스 친 수업 사진 주소 (API 서버 기준 경로)


class LectureShotsOut(BaseModel):
    count: int
    shots: list[LectureShotOut]  # 촬영 순 (오래된 사진 먼저)
