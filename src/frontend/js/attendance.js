// ===== 5. 출결 현황 =====
// (api.js 가 먼저 로드되어 있어야 함)
// GET /lectures/{id}/attendance 를 10초마다 다시 요청해 표시 (출석 / 지각 / 결석)
// 아래쪽: GET /lectures/{id}/unmatched → 수강생과 매칭되지 않은 얼굴 크롭 (사진별, 최근 사진 먼저)
// ← 뒤로: camera.html?lecture=<id>

const REFRESH_SEC = 10;

const lectureId = requireLectureId();   // 없으면 과목 목록으로 이동

const lectureInfo = document.getElementById('lectureInfo');
const studentList = document.getElementById('studentList');
const unmatchedList = document.getElementById('unmatchedList');
const unmatchedCnt = document.getElementById('unmatchedCnt');
const lateLine = document.getElementById('lateLine');
let unmatchedKey = '';   // 마지막으로 그린 목록 (같으면 다시 그리지 않아 이미지가 깜빡이지 않게)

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

// ===== 인식되지 않은 얼굴 =====
// '2026-11-25T14:30:05.123456' → '14:30:05'
function timeText(iso) {
  const t = String(iso).split('T')[1] || '';
  return t.slice(0, 8);
}

function renderUnmatched(data) {
  const key = JSON.stringify(data.shots.map(s => s.faces.map(f => f.url)));
  if (key === unmatchedKey) return;
  unmatchedKey = key;
  unmatchedCnt.textContent = data.count;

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
  refreshUnmatched();
}

if (lectureId) {
  document.getElementById('backLink').href = `camera.html?lecture=${lectureId}`;
  refresh();
  setInterval(refresh, REFRESH_SEC * 1000);
}
