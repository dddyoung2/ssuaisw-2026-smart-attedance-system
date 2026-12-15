// ===== 5. 출결 현황 =====
// (api.js 가 먼저 로드되어 있어야 함)
// GET /lectures/{id}/attendance 를 10초마다 다시 요청해 표시 (출석 / 지각 / 결석)
// 그 아래 (접고 펼 수 있는 <details>):
//   수업 사진: GET /lectures/{id}/shots → 얼굴에 박스를 친 단체 사진. 찍은 순서대로 왼쪽→오른쪽 썸네일,
//             촬영 시각 + 촬영 시작 후 몇 분인지 표시. 누르면 크게 보기(<dialog>). 기본으로 펼침
//   인식되지 않은 얼굴: GET /lectures/{id}/unmatched → 촬영 시작 사진의 미매칭 얼굴 크롭. 기본으로 접힘
// ← 뒤로: camera.html?lecture=<id>

const REFRESH_SEC = 10;

const lectureId = requireLectureId();   // 없으면 과목 목록으로 이동

const lectureInfo = document.getElementById('lectureInfo');
const studentList = document.getElementById('studentList');
const unmatchedList = document.getElementById('unmatchedList');
const unmatchedCnt = document.getElementById('unmatchedCnt');
const shotList = document.getElementById('shotList');
const shotCnt = document.getElementById('shotCnt');
const lateLine = document.getElementById('lateLine');
const viewer = document.getElementById('shotViewer');
const viewerImg = document.getElementById('viewerImg');
const viewerCap = document.getElementById('viewerCap');
let startedAt = null;    // 촬영 시작 시각 (GET /attendance 의 lecture.started_at). 시작 전·초기화 후 null
// 마지막으로 그린 목록 (같으면 다시 그리지 않아 이미지가 깜빡이지 않게)
let unmatchedKey = '';
let shotKey = '';

const STATUS_LABEL = { present: '출석', late: '지각', absent: '결석' };

function setSummary(s) {
  document.getElementById('total').textContent = s.total;
  document.getElementById('presentCnt').textContent = s.present;
  document.getElementById('lateCnt').textContent = s.late;
  document.getElementById('absentCnt').textContent = s.absent;
}

// '2026-11-25T14:30:05.123456' → '14:30' (서버 로컬 시간 그대로)
function hhmm(iso) {
  return (String(iso).split('T')[1] || '').slice(0, 5);
}

function setLateLine(lecture) {
  lateLine.textContent = lecture.started_at
    ? `촬영 시작 ${hhmm(lecture.started_at)} · 지각 마감 ${hhmm(lecture.late_until)} ` +
      '(시작 사진에서 인식 = 출석, 마감까지 = 지각, 그 뒤로는 결석)'
    : '';
}

function showMessage(msg) {
  studentList.innerHTML = `<tr><td colspan="4" class="empty-row">${escapeHtml(msg)}</td></tr>`;
  setSummary({ total: 0, present: 0, late: 0, absent: 0 });
}

function render(data) {
  lectureInfo.textContent = lectureLine(data.lecture);
  lectureInfo.classList.remove('error');
  setSummary(data.summary);
  setLateLine(data.lecture);
  startedAt = data.lecture.started_at;

  if (!data.students.length) {
    showMessage('아직 출석부가 없어요. 카메라 화면에서 촬영을 시작하면 수강생 명단이 만들어져요.');
    return;
  }
  studentList.innerHTML = data.students.map((s, i) => `
    <tr>
      <td>${i + 1}</td>
      <td>${escapeHtml(s.student_id)}</td>
      <td>${escapeHtml(s.name)}</td>
      <td class="status">
        <span class="badge ${escapeHtml(s.status)}">${escapeHtml(STATUS_LABEL[s.status] || s.status)}</span>
      </td>
    </tr>`).join('');
}

// '2026-11-25T14:30:05.123456' → '14:30:05'
function timeText(iso) {
  const t = String(iso).split('T')[1] || '';
  return t.slice(0, 8);
}

// 서버 시각 '2026-12-12T17:11:13.123456'(서버 로컬 시간) → ms. 두 시각의 차이만 쓴다.
function serverMs(iso) {
  return new Date(String(iso).slice(0, 23)).getTime();   // 마이크로초는 버림
}

// 촬영 시작 후 몇 분 지나 찍은 사진인지. 시작 기록이 없거나 시작 전 사진이면 ''
function elapsedText(takenIso) {
  if (!startedAt) return '';
  const ms = serverMs(takenIso) - serverMs(startedAt);
  if (!(ms >= 0)) return '';
  return `시작 후 ${Math.floor(ms / 60000)}분`;
}

function shotCaption(shot) {
  const elapsed = elapsedText(shot.taken_at);
  return `${timeText(shot.taken_at)} 촬영` + (elapsed ? ` · ${elapsed}` : '');
}

// ===== 수업 사진 (박스): 찍은 순서대로 왼쪽 → 오른쪽 썸네일 =====
function renderShots(data) {
  const key = JSON.stringify([startedAt, data.shots.map(s => s.url)]);
  if (key === shotKey) return;
  shotKey = key;
  shotCnt.textContent = data.count;

  if (!data.count) {
    shotList.innerHTML = '<p class="list-msg">아직 찍은 사진이 없어요.</p>';
    return;
  }
  shotList.innerHTML = `<div class="shot-grid">${data.shots.map((shot, i) => {
    const cap = shotCaption(shot);
    const elapsed = elapsedText(shot.taken_at);
    const url = apiUrl(shot.url);
    return `
      <figure class="shot">
        <button class="shot-thumb" type="button" data-url="${escapeHtml(url)}" data-cap="${escapeHtml(`${i + 1}번째 사진 · ${cap}`)}"
                aria-label="${escapeHtml(cap)} 사진 크게 보기">
          <img src="${escapeHtml(url)}" alt="" loading="lazy">
        </button>
        <figcaption class="shot-time">
          <span class="shot-no">${i + 1}</span>${escapeHtml(timeText(shot.taken_at))} 촬영
          ${elapsed ? `<span class="shot-elapsed">${escapeHtml(elapsed)}</span>` : ''}
        </figcaption>
      </figure>`;
  }).join('')}</div>`;
}

// 썸네일을 누르면 크게 보기
shotList.addEventListener('click', e => {
  const btn = e.target.closest('.shot-thumb');
  if (!btn) return;
  viewerImg.src = btn.dataset.url;
  viewerImg.alt = `얼굴에 박스를 친 수업 사진 (${btn.dataset.cap})`;
  viewerCap.textContent = btn.dataset.cap;
  viewer.showModal();
});
document.getElementById('viewerClose').addEventListener('click', () => viewer.close());
viewer.addEventListener('click', e => {
  if (e.target === viewer) viewer.close();   // 사진 바깥(어두운 영역)을 누르면 닫기
});
viewer.addEventListener('close', () => viewerImg.removeAttribute('src'));

async function refreshShots() {
  try {
    renderShots(await api(`/lectures/${encodeURIComponent(lectureId)}/shots`));
  } catch (e) {
    shotKey = '';
    shotList.innerHTML = `<p class="list-msg">${escapeHtml(e.message)}</p>`;
  }
}

// ===== 인식되지 않은 얼굴 (촬영 시작 사진) =====
function renderUnmatched(data) {
  const key = JSON.stringify(data.shots.map(s => s.faces.map(f => f.url)));
  if (key === unmatchedKey) return;
  unmatchedKey = key;
  // 개수 대신 있음/없음 (있으면 빨간 표시, 없으면 회색)
  unmatchedCnt.textContent = data.count ? '있음' : '없음';
  unmatchedCnt.classList.toggle('none', !data.count);

  if (!data.count) {
    unmatchedList.innerHTML = '<p class="list-msg">아직 인식되지 않은 얼굴이 없어요.</p>';
    return;
  }
  unmatchedList.innerHTML = data.shots.map(shot => `
    <div class="unmatched-shot">
      <p class="shot-time">${escapeHtml(timeText(shot.taken_at))} 촬영 · ${shot.faces.length}명</p>
      <div class="face-grid">
        ${shot.faces.map(f => `
          <a href="${escapeHtml(apiUrl(f.url))}" target="_blank" rel="noopener">
            <img src="${escapeHtml(apiUrl(f.url))}" alt="인식되지 않은 얼굴 (${escapeHtml(timeText(shot.taken_at))} 촬영)" loading="lazy">
          </a>`).join('')}
      </div>
    </div>`).join('');
}

async function refreshUnmatched() {
  try {
    renderUnmatched(await api(`/lectures/${encodeURIComponent(lectureId)}/unmatched`));
  } catch (e) {
    unmatchedKey = '';
    unmatchedCnt.textContent = '';
    unmatchedList.innerHTML = `<p class="list-msg">${escapeHtml(e.message)}</p>`;
  }
}

async function refresh() {
  try {
    render(await api(`/lectures/${encodeURIComponent(lectureId)}/attendance`));
  } catch (e) {
    lectureInfo.textContent = `${e.message} 과목 목록에서 수업을 다시 골라 주세요.`;
    lectureInfo.classList.add('error');
    showMessage(e.message);
    return;
  }
  refreshShots();
  refreshUnmatched();
}

if (lectureId) {
  document.getElementById('backLink').href = `camera.html?lecture=${lectureId}`;
  refresh();
  setInterval(refresh, REFRESH_SEC * 1000);
}
