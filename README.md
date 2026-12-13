# exercise-sandbox

운동 데이터 소스 두 곳을 나란히 비교하는 평가용 웹 앱입니다.
이 저장소에는 **코드만** 있습니다. 데이터셋과 미디어(`data/`)는 커밋하지 않으며, 아래 설치 절차로 각자 받아야 합니다.

| | 소스 | 방식 |
|---|---|---|
| 1 | [exercises-dataset](https://github.com/hasaneyldrm/exercises-dataset) | 로컬 클론을 앱 시작 시 한 번 메모리에 로드. 미디어는 로컬 정적 서빙 |
| 2 | ExerciseDB API V1 (`https://oss.exercisedb.dev/api/v1/exercises`) | 백엔드는 프록시만 함. JSON은 메모리에 10분 캐시, **미디어는 원본 URL을 그대로 `<img>`로 표시** |
| 3 (선택) | ExerciseDB 유료 데이터셋 무료 샘플 | `EXDB_SAMPLE_DIR` 이 가리키는 폴더가 있을 때만 |

## 설치

Python 3.11 이상, git이 필요합니다.

```powershell
cd exercise-sandbox

# 1) 소스 1 데이터 (shallow clone, data/ 는 .gitignore 대상)
git clone --depth 1 https://github.com/hasaneyldrm/exercises-dataset data/exercises-dataset

# 2) 가상환경 + 의존성
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

> 사내 프록시나 백신의 TLS 검사 때문에 `pip install` 이 `CERTIFICATE_VERIFY_FAILED` 로 실패하면
> `pip install --use-feature=truststore -r requirements.txt` 로 OS 인증서 저장소를 쓰게 하세요.
> 앱도 같은 이유로 `truststore` 를 써서 ExerciseDB에 접속합니다. TLS 검증을 끄는 것이 아닙니다.

## 실행

```powershell
uvicorn app.main:app --reload
```

브라우저에서 http://localhost:8000 을 엽니다.

- **검색**: 이름(영문 부분일치) + 기구 + 부위 + 소스 선택(둘 다/1만/2만). 카드를 누르면 상세 패널이 열립니다(단계별 설명, 원본 해상도).
- **비교 모드**: 운동명을 소문자 변환과 공백 정리 후 완전일치로 찾고, 없으면 부분일치 후보를 보여줍니다. 결과는 좌우로 나란히 나오고 아래에 항목별 차이표가 붙습니다.
- **데이터 품질**: `/api/report` 결과를 화면에 보여줍니다. 첫 생성 때 ExerciseDB 전체 목록을 받느라 약 1분 걸립니다.

### API

| 경로 | 설명 |
|---|---|
| `GET /api/search?q=&equipment=&body_part=&source=all\|dataset\|exdb\|sample` | 소스별 결과. 실패한 소스는 `ok:false, error:"ExerciseDB 응답 없음"` |
| `GET /api/compare?name=barbell bench press` | 소스별 `exact` / `candidates` |
| `GET /api/exercise/{source}/{id}` | 상세 (소스 1은 ko 우선, 없으면 en) |
| `GET /api/filters` | 기구/부위 옵션 (소스 간 표기 차이를 정규화한 key) |
| `GET /api/report[?refresh=true]` | 데이터 품질 리포트 JSON |
| `GET /api/sample/scan` | 선택 소스 3 폴더 스캔 결과 |
| `GET /api/status` | 로드 상태 |

### 소스 1 로드 모드 (로컬 / 원격)

- **local**: `data/exercises-dataset` 클론이 있으면 그것을 읽고, 미디어를 `/media/dataset/...` 로 서빙합니다.
- **remote**: 클론이 없으면(예: Vercel. `data/` 는 git에 없음) 원본 GitHub 저장소의 **고정 커밋**에서 `exercises.json` 을 시작 시 한 번 내려받습니다.
  - 미디어는 이 앱이 서빙하지 않습니다. 브라우저가 `raw.githubusercontent.com/hasaneyldrm/exercises-dataset/<커밋>/videos/...` 를 직접 조회합니다(재호스팅 없음). 저작권 표시는 똑같이 붙습니다.
  - 상세 화면의 "GIF 파일 헤더" 해상도는 원격 모드에서는 나오지 않고, 브라우저가 측정한 값만 표시됩니다.
- 기본값 `auto` 는 클론이 있으면 local, 없으면 remote 입니다. `/api/status` 의 `dataset.mode` 로 확인할 수 있습니다.

## 배포 (Vercel)

추가 설정 없이 저장소를 연결하면 됩니다. 소스 1은 원격 모드로 동작합니다. 알아둘 점:

- **콜드 스타트가 느립니다**: 인스턴스가 새로 뜰 때 `exercises.json`(17MB)을 GitHub에서 받느라 첫 요청이 몇 초 걸립니다. 같은 인스턴스 안에서는 `/tmp` 에 캐시됩니다.
- **CDN 캐시 (10분)**: 성공한 API 응답에는 `Cache-Control: public, max-age=0, s-maxage=600` 이 붙습니다. 그래서 같은 URL 요청은 Vercel 엣지가 10분 동안 모든 사용자·인스턴스에 대신 응답하고, ExerciseDB를 다시 부르지 않습니다.
  - ExerciseDB 실패나 429가 섞인 응답, `/api/status`, `/api/sample/scan`, `/api/report?refresh=true` 는 `no-store` 라서 캐시되지 않습니다.
  - 브라우저는 캐시하지 않습니다(`max-age=0`). 캐시 적중 여부는 응답 헤더 `x-vercel-cache: HIT` 로 확인할 수 있습니다.
  - CDN에 없는 요청에는 서버 메모리 캐시와 429 쿨다운이 쓰이는데, 이건 인스턴스마다 따로입니다.
- **리포트 실행 시간**: `/api/report` 는 ExerciseDB 전체 수집에 약 70초 걸립니다. 프로젝트의 함수 최대 실행 시간(Settings → Functions)이 이보다 짧으면 리포트의 ExerciseDB 부분이 실패합니다.
- **라이선스는 각자 확인**: 공개 URL로 배포하면 위 라이선스 조건을 공개 서비스 기준으로 다시 확인해야 합니다.

### 환경변수

| 변수 | 용도 |
|---|---|
| `DATASET_MODE` | `auto`(기본) / `local` / `remote` |
| `DATASET_REF` | 원격 모드에서 읽을 exercises-dataset 커밋 (기본: 검증한 `7455efa…`) |
| `EXDB_SAMPLE_DIR` | 선택 소스 3 폴더 경로. 없거나 폴더가 없으면 조용히 건너뜀 |
| `EXDB_BASE_URL` | 테스트용. 장애를 재현할 때 ExerciseDB 기본 URL을 덮어씀 |

## 소스별 라이선스 조건 (요약, 화면 하단에도 고정 표시)

### exercises-dataset
- **텍스트·코드**: MIT 라이선스.
- **미디어(이미지·GIF)**: **Gym visual** 소유이며 허락을 받아 재배포된 것입니다(저장소 `NOTICE.md`).
  - **180×180** 해상도로만 사용합니다.
  - 사용할 때마다 저작권 표시 **「© Gym visual — https://gymvisual.com/」** 를 붙여야 합니다. 이 앱은 소스 1 미디어 옆(카드, 상세, 비교)에 항상 표시합니다.
- 앱은 저장소의 `images/`, `videos/` 만 정적으로 서빙하고 그 밖의 파일은 노출하지 않습니다.

### ExerciseDB (V1 공개 엔드포인트)
- 미디어 권리는 운영사 **AscendAPI** 에 있습니다. **미디어를 저장하거나 재호스팅하면 안 됩니다.**
- 이 앱은 GIF를 내려받거나 디스크에 저장하지 않습니다. 브라우저가 `gifUrl`(static.exercisedb.dev)을 **직접 라이브로 조회**합니다.
- 백엔드는 JSON 응답만 메모리에 최대 10분 캐시합니다(디스크 저장 없음).
- 원본 해상도는 서버가 아니라 브라우저가 `naturalWidth/naturalHeight` 로 측정합니다.

### 선택 소스 3 (유료 데이터셋 샘플)
- 사용자가 직접 받은 로컬 파일만 읽고, `/media/sample/...` 로 로컬에서만 서빙합니다(폴더 밖 경로와 미디어가 아닌 파일은 404). 이용 조건은 샘플을 받을 때의 약관을 따르세요.

## 실제 확인한 ExerciseDB V1 동작 (2026-12-13 호출 기준)

- 응답 구조: `{"success": true, "meta": {"total", "hasNextPage", "hasPreviousPage", "nextCursor", "previousCursor"}, "data": [...]}`
- 다음 페이지 커서 파라미터는 **`after`** 입니다(`cursor` 는 무시됨).
- `limit` 은 100이나 500을 보내도 **25개만** 반환합니다.
- `name` 은 부분일치가 아니라 **퍼지 검색**입니다(`bench` → "EZ-Bar Standing French Press" 포함). 그래서 앱이 받은 결과를 다시 부분일치로 거릅니다.
- `equipments`, `bodyParts` 필터가 동작합니다. 값은 `/api/v1/equipments`, `/api/v1/bodyparts` 의 표기를 쓰고 대소문자는 무시됩니다. `search`/`q`/`query` 는 무시됩니다.
- 단건 조회는 `/api/v1/exercises/{exerciseId}` 입니다.
- 짧은 시간에 요청이 몰리면 **HTTP 429(Cloudflare 1015)** 가 옵니다. 앱은 429를 받으면 60초 동안(`Retry-After` 가 있으면 그 시간) 업스트림 호출을 멈춥니다. 전체 목록을 받을 때는 페이지 사이에 1초 간격을 둡니다.

## 알려진 한계

- **ExerciseDB 검색 정확도**: 리포트를 한 번 생성해서 전체 목록(1,500건)이 캐시돼 있으면 그 목록에서 정확히 부분일치로 찾습니다. 캐시가 없으면 업스트림 퍼지 검색 결과 중 **최대 100건(4페이지)** 만 거르므로, 결과가 많은 검색어는 일부가 빠질 수 있습니다. 화면에 "상위 100건까지만 확인"으로 표시됩니다.
- **첫 리포트가 느립니다**: 25건씩 60페이지를 1초 간격으로 받아 약 70초 걸립니다. 이후 10분 동안은 캐시를 씁니다.
- **장애 시 응답 시간**: ExerciseDB가 응답하지 않으면 첫 요청은 10초 타임아웃까지 기다립니다. 그 뒤 15초 동안은 기다리지 않고 바로 "ExerciseDB 응답 없음"을 반환합니다. 소스 1은 계속 동작합니다.
- **기구 표기 매핑은 일부만 합니다**: `body weight`↔`bodyweight`, `ez barbell`↔`EZ bar`, `skierg machine`↔`ski ergometer` 만 같은 값으로 봅니다. 소스 1의 `band` 는 같은 GIF가 ExerciseDB에서 `resistance band` 로 되어 있는 경우가 있지만, 소스 1에 `resistance band` 도 따로 있어서 합치지 않았습니다.
- **muscle_group 어긋남 판정은 휴리스틱입니다**: target별 허용 muscle_group 집합(`app/report.py` 의 `TARGET_COMPAT`)으로 판정합니다. 결과를 보면 어긋난 1,215건 **모두** `muscle_group == secondary_muscles[0]` 이었습니다. 즉 이 필드는 주동근이 아니라 첫 번째 보조근이 들어간 것으로 보입니다.
- **이름 매칭**: 비교 모드는 이름 문자열만 씁니다. ExerciseDB에는 같은 이름이 서로 다른 ID로 여러 번 나오는 경우가 있습니다(195개 이름). 이때는 "동일 이름 N건"으로 표시하고 선택할 수 있게 했습니다. 참고로 소스 1의 `media_id` 는 ExerciseDB `exerciseId` 와 같은 값인 경우가 많습니다(예: barbell bench press = `EIeI8Vf`). ID 기반 매칭은 범위 밖으로 두었습니다.
- **선택 소스 3은 실제 샘플로 검증하지 못했습니다**: 작성 시점에 샘플 폴더가 없어서 구조를 미리 가정하지 않는 스캐너로 만들었습니다. 이름 키를 가진 객체 배열을 찾고, 키를 매핑하고, 미디어를 파일명으로 연결합니다. 합성 테스트 폴더로만 동작을 확인했습니다. 실제 샘플을 넣은 뒤 `/api/sample/scan` 에서 `fieldMapping` 이 맞는지 확인하고, 틀리면 `app/sources/exdb_sample.py` 의 `FIELD_CANDIDATES` 를 고치세요.
- **`--reload` 와 Windows**: uvicorn은 Windows에서 리로드할 때 콘솔 Ctrl+C 이벤트로 워커를 재시작합니다. 콘솔이 없는 환경(일부 IDE 백그라운드 실행, 에이전트 도구 등)에서는 "Reloading..." 후 멈출 수 있습니다. 그럴 때는 서버를 직접 재시작하세요. 일반 터미널에서 실행하면 해당되지 않습니다.
- 개인 평가용이라 인증, 테스트 코드, 영속 저장은 없습니다.

## 구조

```
exercise-sandbox/
  app/main.py                 # API 라우트, 정적/미디어 서빙, 앱 수명주기
  app/common.py               # 이름/기구/부위 정규화, GIF 헤더 크기 읽기
  app/report.py               # 데이터 품질 리포트 계산 (제안 구조에 추가: main.py를 라우트 전용으로 유지)
  app/sources/dataset.py      # 소스 1 로더
  app/sources/exdb.py         # 소스 2 클라이언트 (캐시, 429 쿨다운, 타임아웃)
  app/sources/exdb_sample.py  # 선택 소스 3 스캐너/로더 (제안 구조에 추가)
  static/index.html           # 단일 HTML + 순수 JS
  data/exercises-dataset/     # git clone 위치 (.gitignore)
  requirements.txt
```
