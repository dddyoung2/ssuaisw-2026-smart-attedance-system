"""업로드 검증, 이미지 디코딩, 수업 사진·미매칭 얼굴 저장.

업로드된 원본 사진은 그대로 저장하지 않는다. 대신
  - 사진마다: FD 결과로 얼굴에 박스를 친 사진 → photos/lectures/<회차>/<시각>.jpg   (lecture.photo_path 에 경로)
  - 촬영 시작 사진만: 수강생과 매칭되지 않은 얼굴 크롭 → photos/lectures/<회차>/unmatched/<시각>_<번호>.jpg
를 data_dir 아래에 저장한다. 경로는 모두 data_dir 기준 상대경로다(student.photo_path 와 같은 규칙).
출결 초기화 때는 그 회차 폴더(photos/lectures/<회차>/)를 통째로 지운다.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import numpy as np
from fastapi import HTTPException, UploadFile
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError

from ..config import Settings

logger = logging.getLogger(__name__)

ALLOWED_EXT = {".jpg", ".jpeg", ".png"}
_CONTENT_TYPE_EXT = {"image/jpeg": ".jpg", "image/jpg": ".jpg", "image/png": ".png"}
_ALLOWED_FORMATS = {"JPEG", "PNG"}


def read_upload(upload: UploadFile, settings: Settings) -> bytes:
    """확장자·크기·실제 이미지 형식을 검사하고 파일 내용(bytes)을 돌려준다."""
    ext = Path(upload.filename or "").suffix.lower()
    if not ext:
        ext = _CONTENT_TYPE_EXT.get((upload.content_type or "").lower(), "")
    if ext not in ALLOWED_EXT:
        raise HTTPException(415, "jpg, jpeg, png 파일만 업로드할 수 있습니다.")

    limit = settings.max_upload_bytes
    data = upload.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"파일이 너무 큽니다. 최대 {settings.max_upload_mb:g}MB")
    if not data:
        raise HTTPException(400, "빈 파일입니다.")

    try:
        with Image.open(BytesIO(data)) as im:
            fmt = im.format
            im.verify()
    except (UnidentifiedImageError, OSError, SyntaxError):
        raise HTTPException(400, "이미지 파일을 읽을 수 없습니다.") from None
    if fmt not in _ALLOWED_FORMATS:
        raise HTTPException(415, "jpg, jpeg, png 파일만 업로드할 수 있습니다.")
    return data


def decode_image(data: bytes) -> np.ndarray:
    """bytes → RGB uint8 (H, W, 3). EXIF 회전 정보를 반영한다. 메모리에서만 처리."""
    with Image.open(BytesIO(data)) as im:
        im = ImageOps.exif_transpose(im)
        return np.asarray(im.convert("RGB"), dtype=np.uint8)


def abs_path(settings: Settings, rel_path: str) -> Path:
    path = (settings.data_dir / rel_path).resolve()
    if not path.is_relative_to(settings.data_dir.resolve()):
        raise ValueError("data_dir 밖의 경로입니다.")
    return path


def load_image(settings: Settings, rel_path: str) -> np.ndarray:
    """학생 증명사진 읽기 (data_dir 기준 상대경로)."""
    return decode_image(abs_path(settings, rel_path).read_bytes())


# ---------------------------------------------------------------------------
# 수업 사진(박스) · 미매칭 얼굴 크롭 저장
# ---------------------------------------------------------------------------
LECTURE_PHOTO_ROOT = "photos/lectures"  # data_dir 기준
UNMATCHED_DIRNAME = "unmatched"

_STAMP_FMT = "%Y%m%d-%H%M%S-%f"  # 파일 이름 = 서버가 사진을 받은 시각, 정렬하면 시간 순
_UNMATCHED_RE = re.compile(r"([0-9]{8}-[0-9]{6}-[0-9]{6})_([0-9]{2,})\.jpg")  # fullmatch 로 검사
_SHOT_RE = re.compile(r"([0-9]{8}-[0-9]{6}-[0-9]{6})\.jpg")  # 박스 친 수업 사진. fullmatch 로 검사

MATCHED_COLOR = (46, 204, 113)  # 초록: 수강생과 매칭된 얼굴
UNMATCHED_COLOR = (231, 76, 60)  # 빨강: 매칭되지 않은 얼굴
CROP_MARGIN = 0.3  # 크롭할 때 bbox 바깥으로 더 넣을 여백 비율 (사람이 알아보기 쉽게)
CROP_MAX_SIDE = 256  # 크롭 이미지 최대 한 변 (px)
JPEG_QUALITY = 90


@dataclass(frozen=True)
class SavedShot:
    photo_path: str  # 박스 친 사진 (data_dir 기준 상대경로)
    unmatched_paths: list[str]  # 미매칭 얼굴 크롭들 (data_dir 기준 상대경로)


@dataclass(frozen=True)
class UnmatchedFace:
    filename: str
    taken_at: dt.datetime


@dataclass(frozen=True)
class LectureShot:
    filename: str
    taken_at: dt.datetime


def lecture_photo_dir(settings: Settings, lecture_id: int) -> Path:
    return settings.data_dir / LECTURE_PHOTO_ROOT / str(int(lecture_id))


def unmatched_dir(settings: Settings, lecture_id: int) -> Path:
    return lecture_photo_dir(settings, lecture_id) / UNMATCHED_DIRNAME


def draw_boxes(
    image: np.ndarray,
    boxes: Sequence[tuple[int, int, int, int]],
    matched: Sequence[bool],
    labels: Sequence[str | None] = (),
) -> Image.Image:
    """원본 RGB 이미지에 얼굴 박스를 그린다. 매칭=초록, 미매칭=빨강. labels 는 박스 위에 쓸 글자(학번 등)."""
    im = Image.fromarray(image).copy()
    draw = ImageDraw.Draw(im)
    # 4K 사진에서도 보이도록 선 굵기·글자 크기를 해상도에 비례
    width = max(2, round(max(im.size) / 400))
    font = ImageFont.load_default(size=max(12, round(max(im.size) / 60)))
    pad = width
    for i, ((x, y, w, h), ok) in enumerate(zip(boxes, matched)):
        color = MATCHED_COLOR if ok else UNMATCHED_COLOR
        draw.rectangle((x, y, x + w - 1, y + h - 1), outline=color, width=width)
        label = labels[i] if i < len(labels) else None
        if label:
            l, t, r, b = draw.textbbox((0, 0), label, font=font)
            tw, th = r - l, b - t
            tx = x
            ty = y - th - 2 * pad  # 박스 바로 위, 공간이 없으면 박스 안쪽 위
            if ty < 0:
                ty = y + width
            draw.rectangle((tx, ty, tx + tw + 2 * pad, ty + th + 2 * pad), fill=color)
            draw.text((tx + pad - l, ty + pad - t), label, fill=(255, 255, 255), font=font)
    return im


def crop_face(image: np.ndarray, box: tuple[int, int, int, int], margin: float = CROP_MARGIN) -> Image.Image:
    """bbox 주변에 여백을 두고 잘라낸다(사람이 보는 용도라 정렬하지 않음). 너무 크면 줄인다."""
    img_h, img_w = image.shape[:2]
    x, y, w, h = box
    mx, my = int(w * margin), int(h * margin)
    x0, y0 = max(0, x - mx), max(0, y - my)
    x1, y1 = min(img_w, x + w + mx), min(img_h, y + h + my)
    im = Image.fromarray(np.ascontiguousarray(image[y0:y1, x0:x1]))
    im.thumbnail((CROP_MAX_SIDE, CROP_MAX_SIDE), Image.BILINEAR)
    return im


def save_lecture_shot(
    settings: Settings,
    lecture_id: int,
    image: np.ndarray,
    boxes: Sequence[tuple[int, int, int, int]],
    matched: Sequence[bool],
    labels: Sequence[str | None] = (),
    now: dt.datetime | None = None,
    save_unmatched: bool = True,
) -> SavedShot:
    """사진 한 장의 처리 결과를 파일로 저장한다.

    - 박스 친 전체 사진 1장
    - save_unmatched 이면 matched 가 False 인 얼굴마다 크롭 1장
    """
    stamp = (now or dt.datetime.now()).strftime(_STAMP_FMT)
    shot_dir = lecture_photo_dir(settings, lecture_id)
    crop_dir = unmatched_dir(settings, lecture_id)
    shot_dir.mkdir(parents=True, exist_ok=True)

    photo_file = shot_dir / f"{stamp}.jpg"
    draw_boxes(image, boxes, matched, labels).save(photo_file, format="JPEG", quality=JPEG_QUALITY)

    unmatched_paths: list[str] = []
    for i, (box, ok) in enumerate(zip(boxes, matched)):
        if ok or not save_unmatched:
            continue
        crop_dir.mkdir(parents=True, exist_ok=True)
        crop_file = crop_dir / f"{stamp}_{i:02d}.jpg"
        crop_face(image, box).save(crop_file, format="JPEG", quality=JPEG_QUALITY)
        unmatched_paths.append(_rel(settings, crop_file))
    return SavedShot(photo_path=_rel(settings, photo_file), unmatched_paths=unmatched_paths)


def list_unmatched(settings: Settings, lecture_id: int) -> list[UnmatchedFace]:
    """그 회차의 미매칭 얼굴 크롭 목록. 최근 촬영 순, 같은 사진 안에서는 얼굴 번호 순."""
    folder = unmatched_dir(settings, lecture_id)
    if not folder.is_dir():
        return []
    faces: list[tuple[str, int, UnmatchedFace]] = []
    for p in folder.iterdir():
        m = _UNMATCHED_RE.fullmatch(p.name)
        if not m or not p.is_file():
            continue
        taken_at = dt.datetime.strptime(m.group(1), _STAMP_FMT)
        faces.append((m.group(1), int(m.group(2)), UnmatchedFace(p.name, taken_at)))
    faces.sort(key=lambda t: (t[0], -t[1]), reverse=True)
    return [f for _, _, f in faces]


def unmatched_file(settings: Settings, lecture_id: int, filename: str) -> Path | None:
    """미매칭 크롭 파일 경로. 이름 형식이 맞지 않거나 파일이 없으면 None (경로 조작 방지)."""
    if not _UNMATCHED_RE.fullmatch(filename):
        return None
    path = unmatched_dir(settings, lecture_id) / filename
    return path if path.is_file() else None


def list_shots(settings: Settings, lecture_id: int) -> list[LectureShot]:
    """그 회차의 박스 친 수업 사진 목록. 촬영 순(오래된 사진 먼저)."""
    folder = lecture_photo_dir(settings, lecture_id)
    if not folder.is_dir():
        return []
    shots = [
        LectureShot(p.name, dt.datetime.strptime(m.group(1), _STAMP_FMT))
        for p in folder.iterdir()
        if (m := _SHOT_RE.fullmatch(p.name)) and p.is_file()
    ]
    shots.sort(key=lambda s: s.filename)
    return shots


def shot_file(settings: Settings, lecture_id: int, filename: str) -> Path | None:
    """박스 친 수업 사진 파일 경로. 이름 형식이 맞지 않거나 파일이 없으면 None (경로 조작 방지)."""
    if not _SHOT_RE.fullmatch(filename):
        return None
    path = lecture_photo_dir(settings, lecture_id) / filename
    return path if path.is_file() else None


def delete_lecture_shots(settings: Settings, lecture_id: int) -> int:
    """그 회차의 수업 사진(박스)·미매칭 얼굴 크롭을 모두 지운다(폴더째). 다른 회차는 건드리지 않는다.

    지우지 못한 파일(다른 프로그램이 열고 있는 등)은 로그만 남기고 건너뛴다.
    반환: 지운 파일 수
    """
    folder = lecture_photo_dir(settings, lecture_id)
    if not folder.is_dir():
        return 0
    deleted = 0
    # 하위 폴더(unmatched)부터 지우도록 깊은 경로 먼저
    for p in sorted(folder.rglob("*"), key=lambda q: len(q.parts), reverse=True):
        try:
            if p.is_dir():
                p.rmdir()
            else:
                p.unlink()
                deleted += 1
        except OSError as e:
            logger.warning("회차 %d 사진 파일을 지우지 못했습니다: %s (%s)", lecture_id, p.name, e)
    try:
        folder.rmdir()
    except OSError:
        pass  # 지우지 못한 파일이 남아 있음 (위에서 로그)
    return deleted


def _rel(settings: Settings, path: Path) -> str:
    return path.resolve().relative_to(settings.data_dir.resolve()).as_posix()
