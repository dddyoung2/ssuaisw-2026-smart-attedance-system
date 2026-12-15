"""API 테스트: 과목·회차 조회, 회차 시작 → 사진 → 출결 현황 (더미 엔진, 임시 usaint DB)."""
from __future__ import annotations

import pytest
from sqlalchemy import inspect, select, update

from backend.models import Attendance, Course, Lecture, Room, Student

import datetime as dt

from .conftest import (
    D0,
    SEEDS,
    STRANGER,
    blank_png,
    classroom,
    face_array,
    present_map,
    status_map,
    to_jpeg,
    upload,
)


# ---------- 과목 목록 · 과목 홈(회차 목록) · 회차 정보 ----------
def test_courses_sorted_by_name_with_lecture_count(client, data):
    assert client.get("/courses").json() == [
        {"course_code": "C1", "course_name": "알고리즘(가반)", "lecture_count": 3},
        {"course_code": "C2", "course_name": "알고리즘(나반)", "lecture_count": 2},
        {"course_code": "C0", "course_name": "자료구조", "lecture_count": 0},
    ]


def test_courses_empty_db(client):
    assert client.get("/courses").json() == []


def test_course_detail(client, data):
    assert client.get("/courses/C1").json() == {"course_code": "C1", "course_name": "알고리즘(가반)"}


def test_course_lectures_sorted_by_date_week_session(client, data):
    body = client.get("/courses/C1/lectures").json()
    # 추가된 순서(l1, l3, l5)가 아니라 수업일 순(l1, l5, l3)
    assert [l["lecture_id"] for l in body] == [data.l1, data.l5, data.l3]
    assert body[0] == {
        "lecture_id": data.l1,
        "week": 10,
        "session_no": 1,
        "date": D0.isoformat(),
        "room_no": "21303",
    }
    assert client.get("/courses/C0/lectures").json() == []


def test_course_lectures_same_date_sorted_by_week_then_session(client, db):
    db.add_all([Room(room_no="R1"), Course(course_code="CX", course_name="과목")])
    db.flush()
    db.add_all(
        [
            Lecture(course_code="CX", room_no="R1", week=2, session_no=1, date=D0),
            Lecture(course_code="CX", room_no="R1", week=1, session_no=2, date=D0),
            Lecture(course_code="CX", room_no="R1", week=1, session_no=1, date=D0),
        ]
    )
    db.commit()
    body = client.get("/courses/CX/lectures").json()
    assert [(l["week"], l["session_no"]) for l in body] == [(1, 1), (1, 2), (2, 1)]


def test_unknown_course_is_404(client, data):
    assert client.get("/courses/NOPE").status_code == 404
    assert client.get("/courses/NOPE/lectures").status_code == 404


def test_lecture_detail(client, data):
    assert client.get(f"/lectures/{data.l2}").json() == {
        "lecture_id": data.l2,
        "course_code": "C2",
        "course_name": "알고리즘(나반)",
        "week": 10,
        "session_no": 1,
        "date": D0.isoformat(),
        "room_no": "21303",
        "started_at": None,  # 촬영 시작 전
        "late_until": None,
    }


def test_room_date_lecture_search_removed(client, data):
    r = client.get("/lectures", params={"room_no": "21303", "date": D0.isoformat()})
    assert r.status_code in (404, 405)


# ---------- 강의실 · 회차 시작 ----------
def test_rooms(client, data):
    assert client.get("/rooms").json() == [
        {"room_no": "11101", "camera": None},
        {"room_no": "21303", "camera": "cam-21303"},
    ]


def test_start_creates_false_rows_for_enrolled_only(client, data, db):
    r = client.post(f"/lectures/{data.l1}/start")
    assert r.status_code == 200
    body = r.json()
    assert {k: body[k] for k in ("lecture_id", "student_count", "created")} == {
        "lecture_id": data.l1, "student_count": 4, "created": 4
    }
    rows = db.execute(select(Attendance.student_id, Attendance.status).where(Attendance.lecture_id == data.l1)).all()
    assert sorted(rows) == [("S1", "absent"), ("S2", "absent"), ("S3", "absent"), ("S6", "absent")]  # S4·S5 없음

    # 이미 시작한 회차는 다시 시작할 수 없고(409), 출결도 그대로
    db.execute(update(Attendance).where(Attendance.student_id == "S1").values(status="present"))
    db.commit()
    assert client.post(f"/lectures/{data.l1}/start").status_code == 409
    assert present_map(client, data.l1)["S1"] is True
    # 초기화 뒤에는 다시 시작 가능, 행은 중복 생성하지 않음
    client.post(f"/lectures/{data.l1}/reset")
    assert client.post(f"/lectures/{data.l1}/start").json()["created"] == 0


# ---------- ③ 사진 → 매칭 → 출석 ----------
def test_photo_marks_matched_enrolled_students_present(client, data):
    client.post(f"/lectures/{data.l1}/start")
    r = upload_start_shot(client, data.l1, classroom(SEEDS["S1"], SEEDS["S2"]))
    assert r.status_code == 200
    body = r.json()
    assert body["photo_path"].startswith(f"photos/lectures/{data.l1}/")
    body.pop("photo_path")
    assert body == {
        "face_count": 2,
        "matched_count": 2,
        "unmatched_count": 0,
        "status": "present",
        "summary": {"total": 4, "present": 2, "late": 0, "absent": 2},
    }
    assert present_map(client, data.l1) == {"S1": True, "S2": True, "S3": False, "S6": False}


def test_only_enrolled_students_are_compared(client, data):
    # S4 는 나반만, S5 는 아무 과목도 수강하지 않음 → 가반 회차에서는 매칭되지 않음
    r = upload(client, data.l1, classroom(SEEDS["S4"], SEEDS["S5"], SEEDS["S3"]))
    assert r.json()["face_count"] == 3
    assert r.json()["matched_count"] == 1
    assert present_map(client, data.l1) == {"S1": False, "S2": False, "S3": True, "S6": False}
    # 같은 S4 얼굴이 나반 회차에서는 매칭됨
    assert upload(client, data.l2, classroom(SEEDS["S4"])).json()["matched_count"] == 1
    assert present_map(client, data.l2) == {"S3": False, "S4": True}


def test_stranger_is_not_matched(client, data):
    r = upload(client, data.l1, classroom(STRANGER))
    assert (r.json()["face_count"], r.json()["matched_count"]) == (1, 0)
    assert not any(present_map(client, data.l1).values())


def test_one_face_matches_at_most_one_student(client, data, db):
    # S2 의 임베딩을 S1 과 똑같이 만들어 한 얼굴이 두 학생과 유사도 1.0 이 되게 한다
    s1 = db.get(Student, "S1").embedding
    db.execute(update(Student).where(Student.student_id == "S2").values(embedding=s1))
    db.commit()
    r = upload(client, data.l1, classroom(SEEDS["S1"]))
    assert r.json()["matched_count"] == 1
    p = present_map(client, data.l1)
    assert p["S1"] + p["S2"] == 1


def test_one_student_matches_at_most_one_face(client, data):
    # 같은 학생 얼굴이 사진에 두 번 → 얼굴 2개 중 1개만 매칭
    r = upload(client, data.l1, classroom(SEEDS["S1"], SEEDS["S1"]))
    assert (r.json()["face_count"], r.json()["matched_count"]) == (2, 1)
    assert r.json()["summary"]["present"] == 1


def test_present_stays_true_across_photos(client, data):
    upload(client, data.l1, classroom(SEEDS["S1"]))
    upload(client, data.l1, classroom(SEEDS["S2"]))  # S1 없음
    upload(client, data.l1, blank_png())  # 얼굴 없음
    upload(client, data.l1, to_jpeg(face_array(STRANGER)), filename="c.jpg", ctype="image/jpeg")
    assert present_map(client, data.l1) == {"S1": True, "S2": True, "S3": False, "S6": False}


def test_photo_without_start_prepares_rows(client, data):
    r = upload(client, data.l2, classroom(SEEDS["S3"]))
    assert r.json()["summary"] == {"total": 2, "present": 1, "late": 0, "absent": 1}


def test_student_without_embedding_is_skipped(client, data):
    # S6 는 임베딩이 NULL → 비교 대상이 아니므로 오류 없이 결석 유지
    upload(client, data.l1, classroom(SEEDS["S1"], SEEDS["S2"], SEEDS["S3"]))
    assert present_map(client, data.l1)["S6"] is False


def test_only_boxed_photo_and_unmatched_crops_are_stored(client, data, settings, app, db):
    def snapshot():
        return {p.relative_to(settings.data_dir).as_posix() for p in settings.data_dir.rglob("*") if p.is_file()}

    before = snapshot()
    db_size = (settings.data_dir / "usaint.db").stat().st_size
    paths = []
    for i in range(3):
        photo = classroom(SEEDS["S1"], STRANGER)
        r = upload_start_shot(client, data.l1, photo) if i == 0 else upload(client, data.l1, photo)
        assert r.status_code == 200
        assert (r.json()["matched_count"], r.json()["unmatched_count"]) == (1, 1)
        paths.append(r.json()["photo_path"])

    # 사진마다 박스 친 사진 1장. 미매칭 얼굴(STRANGER) 크롭은 촬영 시작 사진에서만 1장. 원본·다른 파일은 없음
    added = snapshot() - before - {"usaint.db-journal"}
    boxed = {p for p in added if "/unmatched/" not in p}
    crops = {p for p in added if "/unmatched/" in p}
    assert boxed == set(paths) and len(boxed) == 3
    assert len(crops) == 1
    assert all(p.startswith(f"photos/lectures/{data.l1}/") and p.endswith(".jpg") for p in added)

    # lecture.photo_path = 가장 최근 사진, 다른 회차는 그대로
    db.expire_all()
    assert db.get(Lecture, data.l1).photo_path == paths[-1]
    assert db.get(Lecture, data.l2).photo_path is None

    # 박스 사진은 원본과 같은 크기의 JPEG
    from PIL import Image
    with Image.open(settings.data_dir / paths[-1]) as im:
        assert (im.format, im.size) == ("JPEG", (240, 120))

    # DB 에는 경로만: 사진을 담을 테이블·컬럼이 없고, DB 크기도 사진만큼 커지지 않음
    insp = inspect(app.state.db_engine)
    assert sorted(insp.get_table_names()) == ["attendance", "class", "enrollment", "lecture", "room", "student"]
    blob_cols = [
        (t, c["name"]) for t in insp.get_table_names() for c in insp.get_columns(t) if str(c["type"]).upper() == "BLOB"
    ]
    assert blob_cols == [("student", "embedding")]
    assert (settings.data_dir / "usaint.db").stat().st_size <= db_size + 8192


def test_unmatched_faces_listed_and_served(client, data):
    assert client.get(f"/lectures/{data.l1}/unmatched").json() == {"count": 0, "shots": []}

    client.post(f"/lectures/{data.l1}/start")
    upload_start_shot(client, data.l1, classroom(SEEDS["S1"], STRANGER, SEEDS["S5"]))  # S5 는 비수강생
    # 시작 사진 뒤의 사진은 미매칭 얼굴이 있어도 크롭을 저장하지 않는다 (개수만 응답)
    assert upload(client, data.l1, classroom(STRANGER)).json()["unmatched_count"] == 1

    body = client.get(f"/lectures/{data.l1}/unmatched").json()
    assert body["count"] == 2
    assert [len(s["faces"]) for s in body["shots"]] == [2]  # 시작 사진 한 장

    url = body["shots"][0]["faces"][0]["url"]
    assert url.startswith(f"/lectures/{data.l1}/unmatched/") and url.endswith("_01.jpg")
    img = client.get(url)
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    assert img.content[:2] == b"\xff\xd8"  # JPEG

    # 다른 회차에는 보이지 않음
    assert client.get(f"/lectures/{data.l2}/unmatched").json()["count"] == 0
    name = url.rsplit("/", 1)[1]
    assert client.get(f"/lectures/{data.l2}/unmatched/{name}").status_code == 404


@pytest.mark.parametrize(
    "name", ["..%2F..%2Fusaint.db", "x.jpg", "20261125-000000-000000_00.png", "20261125-000000-000000_00.jpg"]
)
def test_unmatched_file_rejects_bad_names(client, data, name):
    upload(client, data.l1, classroom(STRANGER))
    assert client.get(f"/lectures/{data.l1}/unmatched/{name}").status_code == 404


def test_unmatched_unknown_lecture_is_404(client, data):
    assert client.get("/lectures/9999/unmatched").status_code == 404


def test_unmatched_crops_only_from_accepted_start_shot(client, data, db):
    """미등록 인원 크롭은 출석으로 인정된 촬영 시작 사진에서만. 1분이 지나 도착한 시작 사진(지각 처리)은 제외."""
    client.post(f"/lectures/{data.l1}/start")
    _shift_start(db, data.l1, minutes=2)
    r = upload_start_shot(client, data.l1, classroom(STRANGER)).json()
    assert (r["status"], r["unmatched_count"]) == ("late", 1)
    assert client.get(f"/lectures/{data.l1}/unmatched").json()["count"] == 0


def test_lecture_shots_listed_and_served(client, data):
    assert client.get(f"/lectures/{data.l1}/shots").json() == {"count": 0, "shots": []}
    first = upload_start_shot(client, data.l1, classroom(SEEDS["S1"], STRANGER)).json()["photo_path"]
    second = upload(client, data.l1, classroom(SEEDS["S2"])).json()["photo_path"]

    body = client.get(f"/lectures/{data.l1}/shots").json()
    assert body["count"] == 2
    # 찍은 순서대로(오래된 사진 먼저), 크롭(unmatched/)은 목록에 없음
    names = [s["url"].rsplit("/", 1)[1] for s in body["shots"]]
    assert names == [first.rsplit("/", 1)[1], second.rsplit("/", 1)[1]]
    assert body["shots"][0]["taken_at"] < body["shots"][1]["taken_at"]

    url = body["shots"][0]["url"]
    assert url.startswith(f"/lectures/{data.l1}/shots/")
    img = client.get(url)
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    assert img.content[:2] == b"\xff\xd8"  # JPEG

    # 다른 회차에는 보이지 않음
    assert client.get(f"/lectures/{data.l2}/shots").json()["count"] == 0
    assert client.get(f"/lectures/{data.l2}/shots/{names[0]}").status_code == 404
    assert client.get("/lectures/9999/shots").status_code == 404


@pytest.mark.parametrize(
    "name", ["..%2F..%2Fusaint.db", "x.jpg", "20261125-000000-000000.png", "20261125-000000-000000.jpg"]
)
def test_lecture_shot_rejects_bad_names(client, data, name):
    upload(client, data.l1, classroom(STRANGER))
    assert client.get(f"/lectures/{data.l1}/shots/{name}").status_code == 404


# ---------- 지각: 촬영 시작 사진 = 출석, 지각 마감까지 = 지각, 그 이후 = 결석 ----------
def upload_start_shot(client, lecture_id: int, data: bytes):
    """촬영 시작 버튼을 누르고 바로 찍은 사진 (start_shot=true)."""
    return client.post(
        f"/lectures/{lecture_id}/photos",
        files={"photo": ("class.png", data, "image/png")},
        data={"start_shot": "true"},
    )


def _shift_start(db, lecture_id: int, **ago):
    """촬영 시작 시각을 과거로 옮겨 시간이 흐른 것처럼 만든다."""
    lec = db.get(Lecture, lecture_id)
    lec.started_at = dt.datetime.now() - dt.timedelta(**ago)
    db.commit()


def test_start_records_late_rule(client, data, db):
    before = dt.datetime.now()
    body = client.post(f"/lectures/{data.l1}/start", json={"late_minutes": 15}).json()
    started = dt.datetime.fromisoformat(body["started_at"])
    assert before <= started <= dt.datetime.now()
    assert dt.datetime.fromisoformat(body["late_until"]) - started == dt.timedelta(minutes=15)
    db.expire_all()  # API 가 바꾼 값을 다시 읽는다
    lec = db.get(Lecture, data.l1)
    assert (lec.started_at, lec.late_minutes) == (started, 15)

    for lec_json in (
        client.get(f"/lectures/{data.l1}").json(),
        client.get(f"/lectures/{data.l1}/attendance").json()["lecture"],
    ):
        assert (lec_json["started_at"], lec_json["late_until"]) == (body["started_at"], body["late_until"])

    # 본문 없이 시작하면 기본 10분 (다시 시작하려면 초기화 먼저)
    client.post(f"/lectures/{data.l1}/reset")
    body = client.post(f"/lectures/{data.l1}/start").json()
    late = dt.datetime.fromisoformat(body["late_until"]) - dt.datetime.fromisoformat(body["started_at"])
    assert late == dt.timedelta(minutes=10)


@pytest.mark.parametrize("minutes", [0, -1, 61])
def test_start_rejects_bad_late_minutes(client, data, minutes):
    assert client.post(f"/lectures/{data.l1}/start", json={"late_minutes": minutes}).status_code == 422


def test_start_shot_present_then_late_then_absent(client, data, db):
    client.post(f"/lectures/{data.l1}/start", json={"late_minutes": 10})
    # 촬영 시작 사진: S1 출석
    assert upload_start_shot(client, data.l1, classroom(SEEDS["S1"])).json()["status"] == "present"

    # 5분 뒤 정기 사진: S1 은 출석 그대로, S2 는 지각
    _shift_start(db, data.l1, minutes=5)
    r = upload(client, data.l1, classroom(SEEDS["S1"], SEEDS["S2"])).json()
    assert (r["status"], r["matched_count"]) == ("late", 2)
    assert r["summary"] == {"total": 4, "present": 1, "late": 1, "absent": 2}

    # 지각 마감 이후 사진: 인식은 되지만 기록하지 않음 → S3 결석
    _shift_start(db, data.l1, minutes=11)
    r = upload(client, data.l1, classroom(SEEDS["S2"], SEEDS["S3"])).json()
    assert (r["status"], r["matched_count"]) == (None, 2)
    assert status_map(client, data.l1) == {"S1": "present", "S2": "late", "S3": "absent", "S6": "absent"}


def test_only_start_shot_counts_as_present(client, data, db):
    client.post(f"/lectures/{data.l1}/start", json={"late_minutes": 10})
    # 시작 직후라도 시작 사진이 아니면 지각
    assert upload(client, data.l1, classroom(SEEDS["S1"])).json()["status"] == "late"
    # 시작 사진 표시가 있어도 시작 후 1분이 지나 도착하면 지각
    _shift_start(db, data.l1, minutes=2)
    assert upload_start_shot(client, data.l1, classroom(SEEDS["S2"])).json()["status"] == "late"
    assert status_map(client, data.l1)["S2"] == "late"


def test_late_deadline_shot_arriving_just_after_deadline_is_late(client, data, db):
    client.post(f"/lectures/{data.l1}/start", json={"late_minutes": 10})
    _shift_start(db, data.l1, minutes=10, seconds=10)  # 마감 시각에 찍은 사진이 10초 늦게 도착
    assert upload(client, data.l1, classroom(SEEDS["S1"])).json()["status"] == "late"


def test_restart_requires_reset(client, data, db):
    first = client.post(f"/lectures/{data.l1}/start", json={"late_minutes": 5}).json()
    upload_start_shot(client, data.l1, classroom(SEEDS["S1"]))
    upload(client, data.l1, classroom(SEEDS["S2"]))
    # 초기화 없이 다시 시작하면 409: 기준 시각·출결 그대로 (지각생이 새 시작 사진으로 출석이 되지 않음)
    r = client.post(f"/lectures/{data.l1}/start", json={"late_minutes": 5})
    assert r.status_code == 409 and "출결 초기화" in r.json()["detail"]
    assert client.get(f"/lectures/{data.l1}").json()["started_at"] == first["started_at"]
    assert status_map(client, data.l1) == {"S1": "present", "S2": "late", "S3": "absent", "S6": "absent"}


def test_reset_deletes_only_that_lectures_photos(client, data, db, settings):
    client.post(f"/lectures/{data.l1}/start", json={"late_minutes": 5})
    upload_start_shot(client, data.l1, classroom(SEEDS["S1"], STRANGER))  # 박스 사진 1 + 미매칭 크롭 1
    upload(client, data.l1, classroom(STRANGER))  # 박스 사진 1 (시작 사진이 아니라 크롭 없음)
    upload(client, data.l2, classroom(STRANGER))  # 다른 회차
    l1_dir = settings.data_dir / "photos" / "lectures" / str(data.l1)
    l2_dir = settings.data_dir / "photos" / "lectures" / str(data.l2)
    l2_files = sorted(p for p in l2_dir.rglob("*") if p.is_file())
    assert client.get(f"/lectures/{data.l1}/unmatched").json()["count"] == 1
    assert client.get(f"/lectures/{data.l1}/shots").json()["count"] == 2
    shot_url = client.get(f"/lectures/{data.l1}/shots").json()["shots"][-1]["url"]
    crop_url = client.get(f"/lectures/{data.l1}/unmatched").json()["shots"][0]["faces"][0]["url"]

    r = client.post(f"/lectures/{data.l1}/reset").json()
    assert r["deleted_photos"] == 3
    assert not l1_dir.exists()  # 회차 폴더째 삭제
    assert client.get(f"/lectures/{data.l1}/unmatched").json() == {"count": 0, "shots": []}
    assert client.get(f"/lectures/{data.l1}/shots").json() == {"count": 0, "shots": []}
    assert client.get(crop_url).status_code == 404
    assert client.get(shot_url).status_code == 404
    db.expire_all()
    assert db.get(Lecture, data.l1).photo_path is None
    # 다른 회차의 사진은 그대로
    assert sorted(p for p in l2_dir.rglob("*") if p.is_file()) == l2_files and l2_files
    assert db.get(Lecture, data.l2).photo_path is not None
    # 사진이 없는 회차를 초기화해도 오류 없음
    assert client.post(f"/lectures/{data.l1}/reset").json()["deleted_photos"] == 0


def test_reset_clears_only_that_lecture(client, data, db):
    client.post(f"/lectures/{data.l1}/start", json={"late_minutes": 5})
    upload_start_shot(client, data.l1, classroom(SEEDS["S1"]))
    upload(client, data.l1, classroom(SEEDS["S2"]))
    client.post(f"/lectures/{data.l2}/start", json={"late_minutes": 5})  # 다른 회차
    upload_start_shot(client, data.l2, classroom(SEEDS["S3"]))

    r = client.post(f"/lectures/{data.l1}/reset")
    assert r.status_code == 200
    assert r.json() == {
        "lecture_id": data.l1,
        "reset_count": 2,  # S1 출석, S2 지각 → 결석
        "deleted_photos": 2,  # 박스 친 사진 2장 (미매칭 얼굴 없음)
        "summary": {"total": 4, "present": 0, "late": 0, "absent": 4},
    }
    assert set(status_map(client, data.l1).values()) == {"absent"}
    lec = client.get(f"/lectures/{data.l1}").json()
    assert (lec["started_at"], lec["late_until"]) == (None, None)
    # 다른 회차는 그대로
    assert status_map(client, data.l2) == {"S3": "present", "S4": "absent"}
    assert client.get(f"/lectures/{data.l2}").json()["started_at"] is not None

    # 초기화 후 다시 시작: 새 시작 사진에서 인식된 학생이 출석
    assert client.post(f"/lectures/{data.l1}/start", json={"late_minutes": 5}).status_code == 200
    upload_start_shot(client, data.l1, classroom(SEEDS["S2"]))
    assert status_map(client, data.l1) == {"S1": "absent", "S2": "present", "S3": "absent", "S6": "absent"}
    # 두 번 초기화해도 안전
    assert client.post(f"/lectures/{data.l1}/reset").json()["reset_count"] == 1
    assert client.post(f"/lectures/{data.l1}/reset").json()["reset_count"] == 0


# ---------- ④ 출결 현황 ----------
def test_attendance_response(client, data):
    upload(client, data.l1, classroom(SEEDS["S2"]))
    body = client.get(f"/lectures/{data.l1}/attendance").json()
    assert body["lecture"]["course_name"] == "알고리즘(가반)"
    assert body["lecture"]["lecture_id"] == data.l1
    assert body["summary"] == {"total": 4, "present": 1, "late": 0, "absent": 3}
    assert body["students"][1] == {"student_id": "S2", "name": "학생S2", "status": "present"}
    assert all(set(s) == {"student_id", "name", "status"} for s in body["students"])
    assert (body["lecture"]["started_at"], body["lecture"]["late_until"]) == (None, None)  # 촬영 시작 전


def test_attendance_before_start_is_empty(client, data):
    body = client.get(f"/lectures/{data.l3}/attendance").json()
    assert body["summary"] == {"total": 0, "present": 0, "late": 0, "absent": 0}
    assert body["students"] == []


# ---------- 오류 · 개인정보 ----------
def test_unknown_lecture_is_404(client, data):
    assert client.get("/lectures/9999").status_code == 404
    assert client.post("/lectures/9999/start").status_code == 404
    assert client.post("/lectures/9999/reset").status_code == 404
    assert upload(client, 9999, classroom(1)).status_code == 404
    assert client.get("/lectures/9999/attendance").status_code == 404


def test_invalid_files(client, data):
    lid = data.l1
    assert upload(client, lid, classroom(1), filename="a.gif", ctype="image/gif").status_code == 415
    assert upload(client, lid, b"not an image", filename="a.png").status_code == 400
    assert upload(client, lid, b"", filename="a.png").status_code == 400
    big = b"\x89PNG" + b"0" * (1024 * 1024 + 10)  # 테스트 설정 MAX_UPLOAD_MB=1
    assert upload(client, lid, big, filename="a.png").status_code == 413
    # 확장자는 png 인데 실제 내용이 GIF
    from io import BytesIO

    from PIL import Image

    buf = BytesIO()
    Image.fromarray(face_array(1)).save(buf, format="GIF")
    assert upload(client, lid, buf.getvalue(), filename="a.png").status_code == 415
    # 실패한 요청은 출석을 바꾸지 않음
    assert not any(present_map(client, lid).values())


def _walk_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _walk_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_keys(v)


def _has_number_vector(obj) -> bool:
    """숫자 배열(임베딩 같은 벡터)이 들어 있는지."""
    if isinstance(obj, list):
        if obj and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in obj):
            return True
        return any(_has_number_vector(v) for v in obj)
    if isinstance(obj, dict):
        return any(_has_number_vector(v) for v in obj.values())
    return False


def test_responses_never_contain_embedding(client, data):
    responses = [
        client.get("/rooms"),
        client.get("/courses"),
        client.get("/courses/C1"),
        client.get("/courses/C1/lectures"),
        client.get(f"/lectures/{data.l1}"),
        client.post(f"/lectures/{data.l1}/start"),
        upload(client, data.l1, classroom(SEEDS["S1"])),
        client.get(f"/lectures/{data.l1}/attendance"),
        client.get("/health"),
    ]
    for r in responses:
        assert r.status_code == 200
        body = r.json()
        assert "embedding" not in set(_walk_keys(body))  # /health 의 embedding_dim(차원 숫자)은 값이 아님
        assert not _has_number_vector(body)


def test_old_apis_removed(client):
    for path in ("/students", "/sessions", "/detections/1", "/photos/1/image"):
        assert client.get(path).status_code == 404


@pytest.mark.parametrize(
    "path, script, marker",
    [
        ("/app/", "js/index.js", 'id="courseList"'),  # 첫 화면 = 과목 목록
        ("/app/course.html", "js/course.js", 'id="lectureList"'),
        ("/app/method.html", "js/method.js", 'id="eBtn"'),
        ("/app/camera.html", "js/camera.js", 'id="lateMin"'),  # 지각 인정 시간 선택
        ("/app/attendance.html", "js/attendance.js", 'id="studentList"'),
    ],
)
def test_frontend_pages_served(client, path, script, marker):
    page = client.get(path)
    assert page.status_code == 200
    assert 'src="js/api.js"' in page.text and f'src="{script}"' in page.text and marker in page.text
    # 연결된 스크립트도 실제로 제공된다
    assert client.get("/app/js/api.js").status_code == 200
    assert client.get(f"/app/{script}").status_code == 200


def test_camera_capture_settings(client):
    """촬영 주기 5분, 지각 인정 시간 1~20분."""
    js = client.get("/app/js/camera.js").text
    assert "const INTERVAL_SEC = 300;" in js
    assert "const LATE_MIN_MAX = 20;" in js and "for (let m = 1; m <= LATE_MIN_MAX; m++)" in js


def test_frontend_files_not_cached_stale(client):
    """HTML 만 새것이고 js/css 는 예전 캐시인 상태가 되지 않도록 매번 확인(no-cache)."""
    for path in ("/app/camera.html", "/app/js/camera.js", "/app/style.css"):
        r = client.get(path)
        assert r.headers["cache-control"] == "no-cache", path
        # 바뀌지 않았으면 304 (다시 받지 않음)
        again = client.get(path, headers={"If-None-Match": r.headers["etag"]})
        assert again.status_code == 304, path


def test_camera_reset_button(client):
    """출결 초기화 버튼: 출결 현황 보기 왼쪽, 처음에는 숨김, /reset 호출."""
    page = client.get("/app/camera.html").text
    assert '<button class="btn small outline" type="button" id="resetBtn" hidden>' in page
    assert page.index('id="resetBtn"') < page.index('id="attendanceLink"')
    js = client.get("/app/js/camera.js").text
    assert "/reset`" in js
    # 촬영 이어하기 없음: 이미 시작한 회차는 출결 초기화 전까지 [촬영 시작]을 누를 수 없다
    assert "이어하기" not in js and "resumeShooting" not in js
    assert "!lecture || started || starting || resetting" in js
    # 촬영 중지는 확인 창을 거친다
    assert "if (timer) confirmStop();" in js
    stop = js[js.index("function confirmStop"):]
    assert "confirm(" in stop[:stop.index("\n}")]


def test_attendance_link_opens_new_tab(client):
    """출결 현황 보기는 새 탭으로 열어 카메라 페이지의 촬영이 끊기지 않는다."""
    page = client.get("/app/camera.html").text
    assert 'id="attendanceLink" target="_blank" rel="noopener"' in page


def test_attendance_page_photo_folds(client):
    """출결 현황: 수업 사진(기본 펼침)이 인식되지 않은 얼굴(기본 접힘)보다 위."""
    page = client.get("/app/attendance.html").text
    assert '<details class="fold" id="shotFold" open>' in page
    assert '<details class="fold" id="unmatchedFold">' in page
    assert page.index('id="studentList"') < page.index('id="shotFold"') < page.index('id="unmatchedFold"')
    js = client.get("/app/js/attendance.js").text
    assert "/shots`" in js and "/unmatched`" in js
    # 인식되지 않은 얼굴은 개수 대신 있음/없음으로 표시
    assert "data.count ? '있음' : '없음'" in js
    # 수업 사진: 썸네일 → 누르면 크게 보기, 촬영 시작 후 몇 분인지 표시
    assert '<dialog class="viewer" id="shotViewer"' in page
    assert "viewer.showModal()" in js and "시작 후 ${Math.floor(ms / 60000)}분" in js


def test_frontend_no_removed_api_calls(client):
    """프론트엔드가 삭제된 API(강의실+날짜 회차 조회, /sessions)를 부르지 않는다."""
    for script in ("api", "index", "course", "method", "camera", "attendance"):
        js = client.get(f"/app/js/{script}.js").text
        assert "/lectures?room_no" not in js and "/sessions" not in js, script


def test_health_frontend_and_cors(client):
    assert client.get("/health").json() == {"status": "ok", "face_engine": "dummy", "embedding_dim": 128}
    assert client.get("/", follow_redirects=False).headers["location"] == "/app/"
    r = client.options(
        "/rooms", headers={"Origin": "http://127.0.0.1:5500", "Access-Control-Request-Method": "GET"}
    )
    assert r.headers.get("access-control-allow-origin") == "http://127.0.0.1:5500"
    r = client.options("/rooms", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in r.headers
