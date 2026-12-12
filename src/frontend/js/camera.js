// ===== 4. 카메라 출결 =====
// (api.js 가 먼저 로드되어 있어야 함)
//
// 수업 회차는 앞 화면에서 정해져 URL(?lecture=)로 넘어온다.
// 강의실: GET /rooms 목록, 기본값은 그 회차의 강의실. 다른 강의실을 골라도 DB 의 회차는 바꾸지 않는다.
//         (강의실 카메라 연동은 추후 작업. 지금은 이 브라우저의 카메라로 찍는다)
// 촬영 시작: POST /lectures/{id}/start {late_minutes} → 서버가 지금을 출결 기준 시각으로 기록
//          → 즉시 1장(start_shot) + 5분마다 POST /lectures/{id}/photos
//          + 지각 인정 시간(촬영 시작 후 N분)이 지났을 때 1장 더
// 출결 판정(서버): 시작 사진에서 인식 = 출석, 지각 마감까지 = 지각, 그 이후 = 결석(기록 안 함)
// 출결 초기화: 촬영을 시작하면 나타나는 버튼 → POST /lectures/{id}/reset
//          (이 회차만 전원 결석 + 수업 사진·인식되지 않은 얼굴 사진 삭제).
//          한 회차는 한 번만 촬영을 시작할 수 있어, 처음부터 다시 시작하려면 초기화를 먼저 해야 한다
//          (서버도 409 로 막는다). 촬영 중지는 언제든 가능.
// 촬영 이어하기: 이미 시작한 회차(촬영 중지 뒤, 출결 현황에 다녀온 뒤, 새로고침 뒤)는 [촬영 시작] 대신
//          [촬영 이어하기]. /start 를 다시 부르지 않고(시작 사진 없음) 서버의 촬영 시작 시각·지각 마감으로
//          타이머만 다시 건다 → 이어서 찍힌 학생은 지각, 지각 마감 이후면 기록 안 됨.
// 미리보기: 카메라가 켜져 있는 동안 프레임을 줄여 POST /preview → 탐지된 얼굴 박스를 영상 위에 그린다
//          (검출만, 출석 기록 없음. 출석 사진을 처리하는 동안은 멈춘다)

/* ---------- 설정 ---------- */
const INTERVAL_SEC = 300;    // 자동 촬영 주기(초) = 5분
const LATE_MIN_MAX = 20;     // 지각 인정 시간 선택: 1~20분 (1분 단위)
const LATE_MIN_DEFAULT = 10;
const SAME_SHOT_SEC = 30;    // 정기 촬영과 지각 마감 촬영이 이 시간 안에 겹치면 마감 촬영 한 장만
const JPEG_QUALITY = 0.92;   // 얼굴 인식을 위해 높은 화질 (원본 해상도 유지)

// 카메라가 지원하는 가장 높은 해상도로 열기.
// ideal 은 "가능하면 이 값"이라는 뜻이라, 카메라가 지원하는 범위 안에서 가장 가까운 해상도가 선택된다
// (4K 를 지원하지 않는 카메라도 오류 없이 그 카메라의 최대 해상도로 열린다).
const VIDEO_CONSTRAINTS = {
  width: { ideal: 4096 },
  height: { ideal: 2160 },
};

// 실시간 얼굴 탐지 미리보기.
// 원본 해상도 검출은 CPU 에서 한 장에 약 20초라, 긴 변 960px 로 줄인 프레임으로 검출만 한다(약 0.5~1초).
// 줄인 화면이라 작은(먼) 얼굴은 박스가 안 나올 수 있다. 출석 판정은 capture() 가 원본 해상도로 따로 한다.
const PREVIEW_MAX_SIDE = 960;      // 서버 services/preview.py 와 같은 값
const PREVIEW_JPEG_QUALITY = 0.7;
const PREVIEW_GAP_MS = 100;        // 응답을 받고 다음 프레임을 보내기 전 쉬는 시간
const PREVIEW_IDLE_MS = 500;       // 카메라 준비 전·탭 숨김·출석 확인 중일 때 다시 확인하는 간격
const PREVIEW_RETRY_MS = 3000;     // 탐지 요청이 실패하면 이만큼 쉬고 다시 시도
const BOX_COLOR = '#4ADE80';

/* ---------- 요소 ---------- */
const lectureInfo = document.getElementById('lectureInfo');
const roomBtn = document.getElementById('roomBtn');
const roomPanel = document.getElementById('roomPanel');
const roomSelect = document.getElementById('room');
const roomValue = document.getElementById('roomValue');
const roomMsg = document.getElementById('roomMsg');
const lateSelect = document.getElementById('lateMin');

const video = document.getElementById('video');
const cameraMsg = document.getElementById('cameraMsg');
const shootBtn = document.getElementById('shootBtn');
const resetBtn = document.getElementById('resetBtn');
const shootInfo = document.getElementById('shootInfo');
const recBadge = document.getElementById('recBadge');
const canvas = document.getElementById('canvas');
const flash = document.getElementById('flash');
const overlay = document.getElementById('overlay');
const faceBadge = document.getElementById('faceBadge');
const previewCanvas = document.createElement('canvas');   // 미리보기용 축소 프레임 (화면에 안 붙임)

/* ---------- 상태 ---------- */
const lectureId = requireLectureId();   // 없으면 과목 목록으로 이동
let lecture = null;      // GET /lectures/{id}
let timer = null;        // 정기 촬영 (5분마다)
let lateTimer = null;    // 지각 마감 촬영 (한 번)
let lateAt = 0;          // 지각 마감 시각 (ms)
let lateState = '';      // '' | 'done' | 'fail'
let starting = false;    // start 요청 중 (중복 클릭 방지)
let started = false;     // 이 회차의 촬영을 시작했음 (서버 lecture.started_at). 초기화 전에는 다시 시작 불가
let resetting = false;   // reset 요청 중
let count = 0;           // 업로드 성공한 사진 수
let lastResult = '';
let resolutionText = ''; // 카메라가 실제로 준 해상도 (예: 1920×1080)
let uploading = false;   // 출석 사진 처리 중 (이때는 미리보기를 멈춘다)
let previewGen = 0;      // 출석 사진을 찍을 때마다 +1. 그 전에 보낸 미리보기 응답은 버린다
let previewResult = null; // 마지막 미리보기 결과 {width, height, boxes}

/* ---------- 버튼 상태 ---------- */
// 촬영 버튼: 촬영 중 → '촬영 중지'(항상 누를 수 있음)
//           이미 시작한 회차 → '촬영 이어하기',  시작 전·초기화 후 → '촬영 시작'
// 출결 초기화: 촬영을 시작한 뒤에만 보이고, 사진을 확인하는 중에는 누를 수 없다
function updateButtons() {
  shootBtn.textContent = timer ? '촬영 중지' : started ? '촬영 이어하기' : '촬영 시작';
  shootBtn.classList.toggle('stop', !!timer);
  shootBtn.disabled = timer ? false : !lecture || starting || resetting;
  resetBtn.hidden = !started;
  resetBtn.disabled = uploading || resetting || starting;
}

// 서버 시각 '2026-12-12T17:11:13.123456'(서버 로컬 시간) → ms.
// 서버가 127.0.0.1 에서만 열려 브라우저와 같은 컴퓨터이므로 같은 시계·시간대로 본다.
function serverTimeMs(iso) {
  return new Date(String(iso).slice(0, 23)).getTime();   // 마이크로초는 버림
}

/* ---------- 지각 인정 시간 ---------- */
for (let m = 1; m <= LATE_MIN_MAX; m++) lateSelect.add(new Option(`${m}분`, m));
lateSelect.value = LATE_MIN_DEFAULT;

function clockText(ms) {
  const d = new Date(ms);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

function lateText() {
  if (!lateAt) return '';
  if (lateState === 'done') return '지각 마감 사진 확인됨';
  if (lateState === 'fail') return '지각 마감 사진 실패';
  if (lateState === 'passed') return `지각 마감(${clockText(lateAt)}) 지남 · 이후 사진은 출결에 반영 안 됨`;
  return `지각 마감 ${clockText(lateAt)}`;
}

/* ---------- 강의실 선택 ---------- */
function setPanelOpen(open) {
  roomPanel.classList.toggle('open', open);
  roomBtn.setAttribute('aria-expanded', open);
}

roomBtn.addEventListener('click', () => {
  setPanelOpen(!roomPanel.classList.contains('open'));
});

function roomLabel(roomNo) {
  return lecture && roomNo === lecture.room_no ? `${roomNo} (수업 강의실)` : roomNo;
}

roomSelect.addEventListener('change', () => {
  roomValue.textContent = roomLabel(roomSelect.value);
  setPanelOpen(false);
});

async function loadRooms() {
  let rooms;
  try {
    rooms = await api('/rooms');
  } catch (e) {
    roomMsg.textContent = `강의실 목록을 불러올 수 없어요. ${e.message}`;
    return;
  }
  // 카메라 연결 정보(camera)는 화면에 표시하지 않는다. 강의실 번호만.
  roomSelect.innerHTML = '';
  for (const r of rooms) roomSelect.add(new Option(roomLabel(r.room_no), r.room_no));
  if (lecture && rooms.some(r => r.room_no === lecture.room_no)) {
    roomSelect.value = lecture.room_no;
  }
  roomValue.textContent = roomSelect.value ? roomLabel(roomSelect.value) : '-';
  roomBtn.disabled = rooms.length < 2;
}

/* ---------- 카메라 연결 ---------- */
async function startCamera() {
  cameraMsg.style.display = 'flex';
  cameraMsg.textContent = '카메라 연결 중…';
  try {
    if (video.srcObject) {
      video.srcObject.getTracks().forEach(t => t.stop());
    }
    const stream = await navigator.mediaDevices.getUserMedia({ video: VIDEO_CONSTRAINTS, audio: false });
    video.srcObject = stream;
    cameraMsg.style.display = 'none';
    const s = stream.getVideoTracks()[0].getSettings();
    resolutionText = s.width && s.height ? `${s.width}×${s.height}` : '';
  } catch (err) {
    cameraMsg.textContent = '카메라를 연결할 수 없어요. 브라우저의 카메라 권한을 확인해 주세요.';
  }
}

/* ---------- 주기적 촬영 + 업로드 ---------- */
function updateInfo(extra) {
  const late = lateText();
  shootInfo.textContent =
    `${count}장 확인됨 · ${INTERVAL_SEC / 60}분마다 자동 촬영 중` +
    (late ? ` · ${late}` : '') +
    (resolutionText ? ` · ${resolutionText}` : '') +
    (lastResult ? ` · ${lastResult}` : '') +
    (extra ? ` · ${extra}` : '');
}

function canvasToBlob() {
  return new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', JPEG_QUALITY));
}

// 서버가 이 사진으로 기록한 상태 (PhotoResultOut.status)
const STATUS_TEXT = { present: '출석으로 기록', late: '지각으로 기록' };

// 한 장 찍어 업로드. 업로드에 성공하면 true.
// startShot: 촬영 시작 버튼을 누르고 바로 찍은 사진 → 인식된 학생은 출석 (그 뒤 사진은 지각)
async function capture(startShot = false) {
  if (!video.videoWidth) return false;         // 카메라가 아직 준비 안 됨

  // 캡처 크기 = 카메라가 실제로 보내는 프레임 크기 (축소하지 않음)
  const w = video.videoWidth;
  const h = video.videoHeight;
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  const ctx = canvas.getContext('2d');
  ctx.drawImage(video, 0, 0, w, h);

  // 찰칵 효과
  flash.classList.remove('go');
  void flash.offsetWidth;
  flash.classList.add('go');

  const blob = await canvasToBlob();
  if (!blob) return false;
  const form = new FormData();
  form.append('photo', blob, 'capture.jpg');     // 파일명(확장자) 필수: 서버가 jpg/png 만 허용
  if (startShot) form.append('start_shot', 'true');

  updateInfo('확인 중…');
  // 출석 사진을 처리하는 동안(CPU 약 20초)은 미리보기를 멈춰 서버 CPU 를 출석 판정에 쓴다
  uploading = true;
  updateButtons();
  previewGen++;
  clearPreview();
  try {
    // 서버가 얼굴에 박스를 친 사진(lecture.photo_path)과 인식되지 않은 얼굴 크롭을 저장한다 (원본은 저장 안 함)
    const data = await api(`/lectures/${lectureId}/photos`, { method: 'POST', form });
    count++;
    const s = data.summary;
    const recorded = data.status ? STATUS_TEXT[data.status] : '지각 마감 이후라 기록 안 함';
    lastResult = `얼굴 ${data.face_count}명 중 ${data.matched_count}명 인식(${recorded})` +
      (data.unmatched_count ? ` (미인식 ${data.unmatched_count}명)` : '') +
      ` · 출석 ${s.present} · 지각 ${s.late} · 결석 ${s.absent}`;
    updateInfo();
    return true;
  } catch (e) {
    updateInfo(`실패: ${e.message}`);
    return false;
  } finally {
    uploading = false;
    updateButtons();
  }
}

// 정기 촬영. 지각 마감 촬영과 겹치는 때(앞뒤 30초)는 마감 촬영이 대신 찍으므로 건너뛴다.
function periodicCapture() {
  if (lateAt && Math.abs(Date.now() - lateAt) < SAME_SHOT_SEC * 1000) return;
  capture();
}

// 지각 인정 시간이 지났을 때 한 장
async function lateCapture() {
  lateTimer = null;
  lateState = (await capture()) ? 'done' : 'fail';
  if (timer) updateInfo();
}

// 정기 촬영·지각 마감 촬영 타이머를 걸고 촬영 중 화면으로 바꾼다 (시작·이어하기 공용)
// lateUntilMs: 지각 마감 시각(ms). 이미 지났으면 마감 촬영은 하지 않는다.
function beginTimers(lateUntilMs) {
  lateAt = lateUntilMs;
  const wait = lateUntilMs - Date.now();
  if (wait > 0) {
    lateState = '';
    lateTimer = setTimeout(lateCapture, wait);
  } else {
    lateState = 'passed';
  }
  timer = setInterval(periodicCapture, INTERVAL_SEC * 1000);
  recBadge.classList.add('on');
  roomBtn.disabled = true;                     // 촬영 중에는 강의실·지각 인정 시간 변경 막기
  lateSelect.disabled = true;
  setPanelOpen(false);
  updateButtons();
  updateInfo();
}

// 이미 시작한 회차의 지각 인정 시간을 선택 상자에 보여 준다 (바꿀 수 없음)
function showLectureLate() {
  const ok = lecture && lecture.started_at && lecture.late_until;
  if (ok) {
    const min = Math.round((serverTimeMs(lecture.late_until) - serverTimeMs(lecture.started_at)) / 60000);
    if ([...lateSelect.options].some(o => Number(o.value) === min)) lateSelect.value = min;
  }
  lateSelect.disabled = !!ok || !!timer;
}

async function startShooting() {
  if (!lecture || starting || started) return;   // 처음부터 다시 시작하려면 출결 초기화 먼저
  // 시작 사진이 곧 출석 기준이라, 카메라가 준비되기 전에는 시작하지 않는다
  if (!video.videoWidth) {
    shootInfo.textContent = '카메라가 준비되면 촬영을 시작할 수 있어요.';
    return;
  }
  starting = true;
  updateButtons();
  shootInfo.textContent = '수강생 출석부를 준비하는 중…';
  const lateMin = Number(lateSelect.value);
  try {
    // 지금을 출결 기준 시각으로 기록 + 수강생 전원의 출석 행 준비 (이미 있으면 그대로)
    const res = await api(`/lectures/${lectureId}/start`, {
      method: 'POST', json: { late_minutes: lateMin },
    });
    shootInfo.textContent = `수강생 ${res.student_count}명`;
    lecture = { ...lecture, started_at: res.started_at, late_until: res.late_until };
  } catch (e) {
    // 409: 다른 탭 등에서 이미 시작한 회차 → 이어하기·초기화로 안내
    if (e.message.includes('출결 초기화')) {
      await refreshLecture();
      shootInfo.textContent = '이미 촬영을 시작한 수업이에요. [촬영 이어하기]로 이어서 찍거나, ' +
        '처음부터 하려면 [출결 초기화]를 눌러 주세요.';
    } else {
      shootInfo.textContent = `촬영을 시작할 수 없어요. ${e.message}`;
    }
    return;
  } finally {
    starting = false;
    updateButtons();
  }
  started = true;

  // 지각 마감 = 서버가 기록한 촬영 시작 + 선택한 분
  beginTimers(serverTimeMs(lecture.late_until));
  // 시작하자마자 1장 = 출석 사진. 실패하면 이후 사진에서 인식된 학생은 지각이 된다
  if (!(await capture(true))) updateInfo('시작 사진 실패: 이후 인식되는 학생은 지각으로 기록돼요');
}

// 이미 시작한 회차의 촬영을 이어서 한다. 시작 사진(출석)은 다시 찍지 않는다.
async function resumeShooting() {
  if (!lecture || starting || !started) return;
  if (!video.videoWidth) {
    shootInfo.textContent = '카메라가 준비되면 촬영을 이어갈 수 있어요.';
    return;
  }
  starting = true;
  updateButtons();
  try {
    await refreshLecture();   // 다른 탭에서 초기화했을 수도 있으니 서버 상태를 다시 확인
  } finally {
    starting = false;
    updateButtons();
  }
  if (!started) {
    shootInfo.textContent = '출결이 초기화된 수업이에요. [촬영 시작]을 눌러 주세요.';
    return;
  }
  beginTimers(serverTimeMs(lecture.late_until));
  capture();   // 이어하자마자 1장 (지각 마감 전이면 지각, 지난 뒤면 기록 안 됨)
}

function stopShooting() {
  clearInterval(timer);
  clearTimeout(lateTimer);
  timer = null;
  lateTimer = null;
  lateAt = 0;
  recBadge.classList.remove('on');
  roomBtn.disabled = roomSelect.options.length < 2;
  showLectureLate();
  updateButtons();
  shootInfo.textContent = `촬영을 멈췄어요. 총 ${count}장으로 출석을 확인했어요. ` +
    '[촬영 이어하기]로 이어서 찍거나, 처음부터 하려면 [출결 초기화]를 눌러 주세요.';
}

// GET /lectures/{id} 로 촬영 시작 여부·지각 마감을 다시 읽는다
async function refreshLecture() {
  try {
    lecture = await api(`/lectures/${encodeURIComponent(lectureId)}`);
  } catch (e) {
    return;   // 못 읽으면 가진 값으로 계속
  }
  started = !!lecture.started_at;
  showLectureLate();
}

/* ---------- 출결 초기화 ---------- */
// 이 회차만 전원 결석 + 촬영 시작 기록·사진 삭제. 촬영 중이면 먼저 멈춘다.
async function resetAttendance() {
  if (!started || uploading || resetting) return;
  const ok = confirm(
    '이 수업 회차의 출결을 초기화할까요?\n' +
    '출석·지각으로 기록된 학생이 모두 결석으로 돌아가고, 이 회차에서 찍은 사진과 ' +
    '인식되지 않은 얼굴 사진도 모두 지워져요. 되돌릴 수 없어요.\n' +
    '초기화하면 촬영을 다시 시작할 수 있어요.' +
    (timer ? '\n진행 중인 촬영은 멈춰요.' : '')
  );
  if (!ok) return;
  if (timer) stopShooting();

  resetting = true;
  updateButtons();
  shootInfo.textContent = '출결을 초기화하는 중…';
  try {
    const res = await api(`/lectures/${lectureId}/reset`, { method: 'POST' });
    started = false;
    lecture = { ...lecture, started_at: null, late_until: null };
    lateSelect.disabled = false;
    count = 0;
    lastResult = '';
    lateState = '';
    shootInfo.textContent = `출결을 초기화했어요(수강생 ${res.summary.total}명 모두 결석, ` +
      `사진 ${res.deleted_photos}장 삭제). 촬영을 다시 시작할 수 있어요.`;
  } catch (e) {
    shootInfo.textContent = `출결을 초기화할 수 없어요. ${e.message}`;
  } finally {
    resetting = false;
    updateButtons();
  }
}

resetBtn.addEventListener('click', resetAttendance);

shootBtn.addEventListener('click', () => {
  if (timer) stopShooting();
  else if (started) resumeShooting();
  else startShooting();
});

/* ---------- 실시간 얼굴 탐지 미리보기 ---------- */
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

function clearPreview() {
  previewResult = null;
  faceBadge.textContent = '';
  drawBoxes();
}

// 박스 그리기. 영상은 object-fit: cover 로 화면을 꽉 채우며 잘려 보이므로 같은 변환을 적용한다.
function drawBoxes() {
  const dpr = window.devicePixelRatio || 1;
  const cw = overlay.clientWidth;
  const ch = overlay.clientHeight;
  const pw = Math.round(cw * dpr);
  const ph = Math.round(ch * dpr);
  if (overlay.width !== pw || overlay.height !== ph) {
    overlay.width = pw;
    overlay.height = ph;
  }
  const ctx = overlay.getContext('2d');
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, pw, ph);

  const r = previewResult;
  const vw = video.videoWidth;
  const vh = video.videoHeight;
  if (!r || !vw || !r.width) return;
  const s = Math.max(cw / vw, ch / vh);   // 원본 프레임 → 화면 (cover)
  const ox = (cw - vw * s) / 2;
  const oy = (ch - vh * s) / 2;
  const k = (vw / r.width) * s;           // 미리보기 이미지 → 화면 (가로세로 비율은 원본과 같음)
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.strokeStyle = BOX_COLOR;
  ctx.lineWidth = 2;
  for (const b of r.boxes) ctx.strokeRect(ox + b.x * k, oy + b.y * k, b.w * k, b.h * k);
}

// 현재 프레임을 긴 변 PREVIEW_MAX_SIDE 이하로 줄여 JPEG 로
function previewFrame() {
  const vw = video.videoWidth;
  const vh = video.videoHeight;
  const scale = Math.min(1, PREVIEW_MAX_SIDE / Math.max(vw, vh));
  const w = Math.round(vw * scale);
  const h = Math.round(vh * scale);
  if (previewCanvas.width !== w || previewCanvas.height !== h) {
    previewCanvas.width = w;
    previewCanvas.height = h;
  }
  previewCanvas.getContext('2d').drawImage(video, 0, 0, w, h);
  return new Promise(resolve => previewCanvas.toBlob(resolve, 'image/jpeg', PREVIEW_JPEG_QUALITY));
}

// 요청은 한 번에 하나만: 응답이 오면 다음 프레임을 보낸다 (갱신 간격 ≈ 서버 탐지 시간)
async function previewLoop() {
  for (;;) {
    if (!video.videoWidth || document.hidden || uploading) {
      await sleep(PREVIEW_IDLE_MS);
      continue;
    }
    const gen = previewGen;
    let wait = PREVIEW_GAP_MS;
    try {
      const blob = await previewFrame();
      if (!blob) throw new Error('프레임 캡처 실패');
      const form = new FormData();
      form.append('photo', blob, 'frame.jpg');
      const r = await api('/preview', { method: 'POST', form });
      if (gen === previewGen && !uploading) {   // 그사이 출석 사진을 찍었으면 버림
        previewResult = r;
        faceBadge.textContent = `탐지된 얼굴 ${r.boxes.length}개`;
        drawBoxes();
      }
    } catch (e) {
      if (gen === previewGen && !uploading) {
        clearPreview();
        faceBadge.textContent = '얼굴 탐지 실패';
      }
      wait = PREVIEW_RETRY_MS;
    }
    await sleep(wait);
  }
}

window.addEventListener('resize', drawBoxes);

/* ---------- 시작 ---------- */
async function init() {
  document.getElementById('backLink').href = `method.html?lecture=${lectureId}`;
  document.getElementById('attendanceLink').href = `attendance.html?lecture=${lectureId}`;

  lecture = await showLectureInfo(lectureId, lectureInfo);
  await loadRooms();
  // 이미 촬영을 시작한 회차(출결 현황에 다녀옴·새로고침 등) → 이어하기 또는 초기화
  started = !!(lecture && lecture.started_at);
  showLectureLate();
  if (started) {
    const late = serverTimeMs(lecture.late_until);
    shootInfo.textContent = '이미 촬영을 시작한 수업이에요' +
      (late > Date.now() ? ` (지각 마감 ${clockText(late)})` : ' (지각 마감 지남)') +
      '. [촬영 이어하기]로 이어서 찍거나, 처음부터 하려면 [출결 초기화]를 눌러 주세요.';
  }
  updateButtons();
}

if (lectureId) {
  startCamera();
  init();
  previewLoop();
}
