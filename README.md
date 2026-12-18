# FR-based Smart Attendance System

> 오픈소스기반기초설계 수업 프로젝트

---

## 개요

- **목적:** 공개된 얼굴 탐지·인식 오픈소스의 정확도를 개선해, 실제 수업에서 쓸 수 있는 출결 시스템을 개발하는 것
- **핵심 기능 요약:** 강의실 사진에서 얼굴 탐지 → 수강생 등록 사진과 대조 → 출석·지각·결석 기록
- **프로젝트 매뉴얼:** [docs/Team8_Project-Manual.pdf](docs/Team8_Project-Manual.pdf) (화면 설명, 설치·사용법)

---

## 핵심 기능

| 기능명 | 설명 |
|---|---|
| 강의실 사진 촬영 | PC에 연결된 카메라로 단체 사진을 촬영 시작 직후, 이후 5분마다, 지각 인정 시간이 끝날 때 자동 촬영 |
| 실시간 얼굴 탐지 미리보기 | 카메라 화면 위에 탐지된 얼굴 박스와 "탐지된 얼굴 N개"를 표시 (약 1초마다 갱신) |
| 출석·지각·결석 판정 | 촬영 시작 버튼을 눌러 찍은 사진에서 인식된 학생은 **출석**, 그 뒤 지각 인정 시간(1~20분)까지 인식된 학생은 **지각**, 그때까지 인식되지 않은 학생은 **결석** |
| 얼굴 탐지 | 단체 사진에서 학생 얼굴 위치를 찾음 |
| 얼굴 인식 | 찾은 얼굴을 수강생 명단의 등록 사진과 대조 |
| 출결 현황 | 학생별 출석·지각·결석 표와 인원 요약 (10초마다 갱신) |
| 교수 확인 | 박스를 친 수업 사진과 인식되지 않은 얼굴을 보고, 결석으로 나온 학생이 실제 결석인지 확인 |
| 출결 초기화 | 선택한 회차만 전원 결석으로 되돌리고 그 회차의 사진을 삭제. 같은 회차를 다시 촬영할 때 사용 |
| 원본 사진 미저장 | 업로드한 원본 사진은 판정 후 저장하지 않음. 얼굴에 박스를 친 수업 사진(`lecture.photo_path`)과 촬영 시작 사진에서 수강생과 매칭되지 않은 얼굴 크롭만 남김 |

---

## 시스템 아키텍처
![시스템 아키텍처](docs/images/github-readme_arch_preview.png)

---

## 데이터베이스 (ERD)
![ERD](docs/images/erd.png)

- 학사 포털(usaint)의 학생·과목·강의실·회차·수강 정보를 흉내 낸 6개 테이블입니다. 우리 시스템은 이 DB를 읽고, 출결 결과(`attendance`), 회차의 촬영 기록(`lecture`의 `started_at`·`late_minutes`·`photo_path`), 학생 임베딩(`student.embedding`)을 씁니다.
- `lecture.photo_path`: 회차별로 얼굴에 박스를 친 수업 사진의 경로입니다. 사진을 처리할 때마다 갱신되어 가장 최근 사진을 가리킵니다.

---

## 기술 스택

**Frontend**
- HTML / CSS / JavaScript

**Backend**
- Python 3.11 / FastAPI / Uvicorn
- SQLAlchemy 2.0 / Pydantic

**AI / 모델**
- Face Detection: RetinaFace (ResNet-50, 원본 크기 입력)
- Face Alignment: CelebA-HQ 방식 정사각형 정렬·크롭 (리사이즈 없음)
- Face Recognition: AdaFace (IR101, 파인튜닝 가중치)
- PyTorch 2.12 (CPU) / OpenCV

**Database / Infra**
- SQLite

**Test / CI**
- pytest / GitHub Actions

---

## 프로젝트 구조
```
ssuaisw-2026-smart-attendance-system/
│  .env.example                       # 환경 변수 예시 (.env로 복사해 사용)
│  .gitignore
│  CONTRIBUTING.md                    # 규칙 문서
│  LICENSE                            # 라이선스 (MIT)
│  main.py                            # 서버 실행 (python main.py)
│  pytest.ini                         # 테스트 설정
│  README.md                          # 프로젝트 소개 문서
│  requirements.txt                   # 의존성
├─.github                             # GitHub 설정 및 자동화
│  │  pull_request_template.md        # PR 템플릿
│  └─workflows
│        test.yml                     # 자동 테스트 (PR마다 pytest)
├─docs                                # 프로젝트 관련 문서 파일
│  │  face_engine_guide.md            # 얼굴 모델 연결 가이드
│  │  Team8_Project-Manual.pdf        # 프로젝트 매뉴얼
│  └─images                           # README 그림 (아키텍처, ERD)
├─src
│  ├─frontend                         # 출결 화면: 과목 목록 → 과목 홈 → 출결 방식 → 카메라 → 출결 현황
│  │  └─js                            # 화면별 스크립트, API 호출
│  ├─backend                          # 서버, DB (FastAPI, SQLite). 자세한 설명은 backend/README.md
│  │  ├─engines                       # 얼굴 탐지·인식 엔진
│  │  │  ├─retinaface                 # RetinaFace 모델 코드(MIT), weight/ 가중치 위치
│  │  │  ├─adaface                    # AdaFace 모델 코드(MIT)·가중치 로더, weight/ 가중치 위치
│  │  │  ├─detector.py                # 검출: 박스·5점 랜드마크
│  │  │  ├─align.py                   # 정렬·크롭 (CelebA-HQ 방식, 리사이즈 없음)
│  │  │  ├─fd_pipeline.py             # 검출 → 정렬, 인식 인계 출력 (박스 좌표·정렬 이미지 리스트)
│  │  │  └─embedder.py                # 인식: 정렬 얼굴 → Bicubic 112 → AdaFace 512차원 임베딩 (증명사진은 여러 크기 평균)
│  │  ├─routers                       # API: 과목·회차 목록(courses), 회차 시작·사진·출결(lectures), 강의실(rooms), 카메라 미리보기(preview)
│  │  ├─services                      # 출석 처리, 1:1 매칭, usaint DB 조회, 업로드 검증, 미리보기 검출
│  │  └─scripts                       # 학생 임베딩 계산(compute_embeddings), 예시 DB 생성(seed_usaint)
└─tests                               # 백엔드 테스트 (pytest)
```

---

## 설치 방법 (Installation)

Windows 명령 프롬프트(cmd) 기준입니다.

### 1. 실행 환경

| 항목 | 내용 |
|---|---|
| 운영체제 | Windows 11 |
| 터미널 | 명령 프롬프트 (cmd) |
| Python | 3.11 권장 |
| Git | 최신 버전 |
| 브라우저 | Chrome |
| 카메라 | 노트북 내장 웹캠 또는 USB 웹캠 |
| 저장공간 | 2GB 이상 |

### 2. 저장소 클론

```cmd
git clone https://github.com/dddyoung2/ssuaisw-2026-smart-attendance-system.git
cd ssuaisw-2026-smart-attendance-system
```

`C:\dev`처럼 경로가 짧은 폴더에서 클론합니다. 프로젝트 폴더의 전체 경로가 약 115자를 넘으면 Windows 경로 길이 제한 때문에 다음 단계의 패키지 설치(PyTorch)가 중간에 실패합니다.

### 3. 가상환경 및 패키지 설치

```cmd
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
```

활성화되면 경로 앞에 `(.venv)`가 표시됩니다. 설치가 끝나면 마지막 줄에 `Successfully installed`가 나오는지 확인합니다. `ERROR`가 나오면 설치가 덜 된 것입니다.

### 4. 가중치 다운로드

Releases에서 가중치 2개를 받아 아래 경로에 둡니다. (git에는 포함되지 않습니다)

| 모델 | Release | 파일 (크기) | 둘 경로 |
|---|---|---|---|
| 얼굴 탐지 (RetinaFace) | [det-v1.0.0](https://github.com/dddyoung2/ssuaisw-2026-smart-attendance-system/releases/tag/det-v1.0.0) | `Resnet50_Final.pth` (약 104MB) | `src/backend/engines/retinaface/weight/Resnet50_Final.pth` |
| 얼굴 인식 (AdaFace) | [AdaFace_weights_v1.0.0](https://github.com/dddyoung2/ssuaisw-2026-smart-attendance-system/releases/tag/AdaFace_weights_v1.0.0) | `adaface_weight_fined.pt` (약 249MB) | `src/backend/engines/adaface/weight/adaface_weight.pt` (**이름을 바꿔 저장**) |

GitHub CLI로 받을 때 (저장소 루트에서):

```cmd
gh release download det-v1.0.0 -p Resnet50_Final.pth -D src/backend/engines/retinaface/weight
gh release download AdaFace_weights_v1.0.0 -p adaface_weight_fined.pt -O src/backend/engines/adaface/weight/adaface_weight.pt
```

### 5. 예시 데이터 넣기

실제 학사 시스템 대신 쓰는 예시 DB(`usaint.db`)를 만듭니다. **다시 실행하면 출결 기록과 수업 사진이 모두 삭제됩니다.**

```cmd
cd src
python -m backend.scripts.seed_usaint
cd ..
```

아래처럼 나오면 정상입니다. 회차 수는 실행한 날짜에 따라 다를 수 있습니다.

```
강의실 4 · 과목 3 · 학생 8 · 회차 63
...
임베딩: 성공 0 / 실패 8
```

처음에는 증명사진이 실제 얼굴이 아닌 무늬 이미지라 `실패 8`이 정상입니다. 다음 단계에서 실제 사진을 등록합니다.

### 6. 학생 증명사진 등록

1. 얼굴이 한 명만 정면으로 나온 사진을 준비하고, 파일 이름을 `학번.png`로 바꿉니다. 학번은 아래 8개 중 하나여야 합니다.

   | 학번 | 이름 | 수강 과목 |
   |---|---|---|
   | 20181818 | 김도영 | 시스템프로그래밍, 오픈소스기반기초설계 |
   | 20191919 | 이예찬 | 시스템프로그래밍 |
   | 20202020 | 이승호 | 시스템프로그래밍, 알고리즘 |
   | 20231004 | 최지우 | 시스템프로그래밍, 알고리즘 |
   | 20231005 | 정하준 | 시스템프로그래밍, 알고리즘 |
   | 20231006 | 강수아 | 알고리즘, 오픈소스기반기초설계 |
   | 20231007 | 조은우 | 오픈소스기반기초설계 |
   | 20231008 | 윤지아 | 오픈소스기반기초설계 |

2. `src/backend/data/photos/students/`에 넣고 같은 이름의 파일을 덮어씁니다.
3. 얼굴 특징(임베딩)을 계산합니다.

   ```cmd
   cd src
   python -m backend.scripts.compute_embeddings
   cd ..
   ```

`성공` 수가 등록한 사진 수와 같으면 완료입니다. `얼굴 0개 검출`이 나오면 얼굴이 더 크고 선명한 사진으로 바꿔 다시 실행합니다. 사진을 등록하지 않은 학생은 결석으로 처리되고, 등록한 학생도 수강 과목에서만 인식됩니다.

---

## 실행 방법 (Usage)

### 1. 서버 실행

```cmd
.\.venv\Scripts\activate
python main.py
```

`얼굴 엔진 미리 불러오기 완료: retinaface`가 나오면 준비가 끝난 것입니다. PC 성능에 따라 10초 이상 걸릴 수 있습니다. 서버를 쓰는 동안 터미널을 닫지 않고, 종료할 때는 `Ctrl + C`를 누릅니다.

| 주소 | 내용 |
|---|---|
| http://127.0.0.1:8000/app/ | 출결 화면 (첫 화면: 과목 목록) |
| http://127.0.0.1:8000/docs | API 문서 (Swagger UI) |

### 2. 출결 진행

1. 과목 목록에서 [과목 홈 바로가기]를 누르고, 회차의 [출결 확인]을 누릅니다. 오늘 회차는 분홍색과 "오늘" 표시로 강조됩니다.
2. [전자 출결] → [카메라]를 누르고, 브라우저의 카메라 권한을 허용합니다.
3. 지각 인정 시간을 고릅니다(1~20분, 기본 10분). 촬영 중에는 바꿀 수 없습니다.
4. 학생들이 화면에 모두 나오는지 확인하고 [촬영 시작]을 누릅니다. 촬영 중에는 카메라 화면을 닫거나 새로고침하지 않습니다.
5. [출결 현황 보기]를 누르면 새 탭에서 학생별 출결, 수업 사진, 인식되지 않은 얼굴을 볼 수 있습니다.
6. 끝내려면 [촬영 중지]를 누릅니다. 그때까지 기록된 출결은 그대로 남습니다.

| 판정 | 기준 |
|---|---|
| 출석 | 촬영 시작 직후의 사진에서 인식된 학생 |
| 지각 | 그 뒤 지각 인정 시간 안에 인식된 학생 |
| 결석 | 지각 인정 시간이 끝날 때까지 인식되지 않은 학생 |

- 한 회차는 한 번만 촬영을 시작할 수 있습니다. 다시 촬영하려면 [출결 초기화]를 누릅니다. 그 회차의 출결과 사진이 모두 지워집니다.
- 출결 방식 선택의 [수동 출결], [큐알], [코드]는 아직 만들지 않은 기능이라 누르면 "준비 중이에요" 안내만 나옵니다.

### 3. 문제 해결

| 증상 | 해결 방법 |
|---|---|
| "카메라를 연결할 수 없어요" | 브라우저의 카메라 권한을 허용하고, 카메라를 쓰는 다른 프로그램을 종료한 뒤 새로고침 |
| "백엔드 서버에 연결할 수 없어요" | 서버가 실행 중인지 확인하고 `python main.py`를 다시 실행 |
| "얼굴 탐지 실패" | 먼저 서버가 실행 중인지 확인. 실행 중이면 가중치 파일의 이름과 위치 확인 (설치 방법 4) |
| "얼굴 엔진 미리 불러오기 실패" | 가중치 파일의 이름과 위치 확인 (설치 방법 4) |
| `No module named ...` (예: `pydantic`) | 패키지 설치가 중간에 실패한 것. 경로가 짧은 폴더에 다시 클론한 뒤 설치 (설치 방법 2, 3) |
| "등록된 과목이 없어요" | 예시 데이터 넣기 (설치 방법 5) |
| 학생이 계속 결석으로 나옴 | 증명사진 등록 여부와 그 과목의 수강생인지 확인 (설치 방법 6) |
| [촬영 시작]이 눌리지 않음 | 이미 촬영한 회차이므로 [출결 초기화]를 먼저 누름 |
| "오늘" 회차가 없음 | 예시 데이터를 다시 넣기 (설치 방법 5, 기존 출결 기록과 수업 사진은 모두 삭제됨) |

가중치 없이 API 흐름만 확인하려면 `.env`에 `FACE_ENGINE=dummy`를 지정하고 예시 데이터를 다시 넣습니다. 자세한 내용과 API 설명은 [src/backend/README.md](src/backend/README.md)를 참고하세요.

---

## 테스트

```cmd
python -m pytest
```
- main으로 가는 PR, main merge 마다 GitHub Actions가 Ubuntu 및 Windows 환경에서 pytest에 정의된 테스트를 자동 실행
- 결과는 PR에서 확인 가능

---

## 환경 변수 설정

`.env`가 없으면 아래 기본값으로 동작합니다. 값을 바꿀 때만 `.env.example`을 `.env`로 복사해 수정합니다.

```cmd
copy .env.example .env
```

```env
DB_URL=
DATA_DIR=src/backend/data
CORS_ORIGINS=http://127.0.0.1:5500,http://localhost:5500
FACE_ENGINE=retinaface
THRESHOLD=0.109
MAX_UPLOAD_MB=10
LOG_LEVEL=INFO
```

---

## 성능 / 벤치마크

| 지표 | 설명 | 결과 |
|---|---|---|
| 얼굴 탐지 재현율 | 사진 속 얼굴 중 찾아낸 비율 | 96.59% (탐지 모델 비교 실험, WACV19 강의실 사진 51장) |
| 얼굴 인식 정답률 | 탐지된 얼굴을 맞는 학생으로 인식한 비율 | 97.50% (547/561, WACV19 강의실 사진 17장·등록 학생 67명) |
| 처리 시간 | 출석 사진 1장 처리 시간 (CPU) | 중앙값 11.57초 (12MP 사진, AMD Ryzen AI 7 350) |

---

## 팀 (Contributors)

| 이름 | 역할 | GitHub |
|---|---|---|
| 이승호 | **Team Leader**, Face-Recognition Engineer | [![Github](https://img.shields.io/badge/Lsh9716-181717?style=flat&logo=github&logoColor=white)](https://github.com/Lsh9716) |
| 김도영 | Face-Detection Engineer | [![Github](https://img.shields.io/badge/dddyoung2-181717?style=flat&logo=github&logoColor=white)](https://github.com/dddyoung2) |
| 이예찬 | Full-Stack Engineer | [![Github](https://img.shields.io/badge/dpdcks-181717?style=flat&logo=github&logoColor=white)](https://github.com/dpdcks) |

---

## 출처

- RetinaFace 모델 코드·가중치: [biubug6/Pytorch_Retinaface](https://github.com/biubug6/Pytorch_Retinaface) (MIT), WIDER FACE로 학습
- AdaFace 모델 코드: [mk-minchul/AdaFace](https://github.com/mk-minchul/AdaFace) (MIT, commit `c60eaa7`의 `net.py` 그대로)
- AdaFace 가중치: [minchul/cvlface_adaface_ir101_webface12m](https://huggingface.co/minchul/cvlface_adaface_ir101_webface12m) (revision `54f602a`, WebFace12M 사전학습)을 CelebAMask-HQ로 파인튜닝한 가중치. 사용 시 AdaFace 논문(Kim et al., CVPR 2022) 인용과 학습 데이터(WebFace12M, CelebAMask-HQ) 라이선스를 따라야 함 (CelebAMask-HQ는 비상업적 연구용)
- 얼굴 정렬 규칙: CelebA-HQ 생성 방식 (Karras et al., Progressive Growing of GANs, 2018)

**데이터셋**
- WACV19 강의실 사진: D. Mery et al., "Student Attendance System in Crowded Classrooms Using a Smartphone Camera", WACV 2019 ([mackenney/attendance-system-wacv19](https://github.com/mackenney/attendance-system-wacv19)). 성능 평가에 사용 (저장소에는 포함하지 않음)
- CelebAMask-HQ: C.-H. Lee et al., "MaskGAN: Towards Diverse and Interactive Facial Image Manipulation", CVPR 2020 ([switchablenorms/CelebAMask-HQ](https://github.com/switchablenorms/CelebAMask-HQ)). AdaFace 파인튜닝에 사용
- WIDER FACE: S. Yang et al., "WIDER FACE: A Face Detection Benchmark", CVPR 2016 ([arXiv:1511.06523](https://arxiv.org/abs/1511.06523)). 탐지 모델 비교 실험에 사용
- MAFA: S. Ge et al., "Detecting Masked Faces in the Wild with LLE-CNNs", CVPR 2017 ([논문](https://openaccess.thecvf.com/content_cvpr_2017/html/Ge_Detecting_Masked_Faces_CVPR_2017_paper.html)). 탐지 모델 비교 실험에 사용

**비교한 기존 오픈소스**
- [Mujeeb4/attendance-system](https://github.com/Mujeeb4/attendance-system): 단체 사진 기반 출결 시스템
- [PragatheeshP/Facial_recognition_Attendance_System-with-SCRFD-MobileFaceNet-MiniFASNet](https://github.com/PragatheeshP/Facial_recognition_Attendance_System-with-SCRFD-MobileFaceNet-MiniFASNet): 주기 촬영 기반 출결 시스템

---

## 라이선스

이 저장소의 코드는 [MIT License](LICENSE)를 따릅니다. 단, 아래는 각 원저작자의 라이선스를 따릅니다.
- `src/backend/engines/retinaface/`, `src/backend/engines/adaface/`의 모델 코드: 각 폴더의 `LICENSE.MIT`
- AdaFace 가중치(Releases): 위 출처의 학습 데이터 라이선스 (CelebAMask-HQ는 비상업적 연구용)
