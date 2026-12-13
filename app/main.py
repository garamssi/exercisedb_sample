"""exercise-sandbox: 운동 데이터 소스 비교용 로컬 앱.

실행: uvicorn app.main:app --reload   →  http://localhost:8000
"""
from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from app import report as rpt
from app.common import body_key, equip_key, norm_name
from app.sources.dataset import DATASET_DIR, MEDIA_PREFIX as DS_MEDIA, DatasetSource
from app.sources.exdb import ERROR_MESSAGE, ExdbClient, ExdbError
from app.sources.exdb_sample import SampleSource

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("exercise-sandbox")

STATIC_DIR = Path(__file__).resolve().parents[1] / "static"
DATASET_RESULT_CAP = 200
COMPARE_CANDIDATE_CAP = 30

# CDN(Vercel 엣지) 캐시: 성공한 응답만 10분간 모든 사용자·인스턴스가 공유한다.
# ExerciseDB JSON 캐시 상한(10분)과 맞춤. 브라우저는 캐시하지 않음(max-age=0).
# 실패(ExerciseDB 응답 없음/429 등)가 섞인 응답은 no-store — 오류가 10분간 고정되지 않게.
CDN_TTL_S = 600
CDN_CACHE = f"public, max-age=0, s-maxage={CDN_TTL_S}"
NO_STORE = "no-store"

dataset = DatasetSource()
sample = SampleSource()
exdb: ExdbClient | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    global exdb
    dataset.load()  # 시작 시 1회만 메모리 로드
    sample.load()   # EXDB_SAMPLE_DIR 없으면 조용히 건너뜀
    exdb = ExdbClient()
    try:
        yield
    finally:
        await exdb.aclose()


app = FastAPI(title="exercise-sandbox", lifespan=lifespan)

# 소스 1 미디어(저장소에 포함된 180×180 파일)만 정적 서빙. 저장소의 나머지 파일은 노출하지 않는다.
for sub in ("images", "videos"):
    d = DATASET_DIR / sub
    if d.is_dir():
        app.mount(f"{DS_MEDIA}/{sub}", StaticFiles(directory=d), name=f"dataset-{sub}")


@app.middleware("http")
async def ensure_dataset(request, call_next):
    """시작 시 로드가 실패했으면(예: 원격 일시 장애) API 요청 때 다시 시도한다 (30초 간격)."""
    if not dataset.ok and request.url.path.startswith("/api/"):
        await run_in_threadpool(dataset.load)
    return await call_next(request)


def _respond(payload, cacheable: bool) -> JSONResponse:
    return JSONResponse(payload, headers={"Cache-Control": CDN_CACHE if cacheable else NO_STORE})


def _all_ok(sources: dict) -> bool:
    return all(v.get("ok") is not False for v in sources.values())


def _exdb_fail(e: Exception) -> dict:
    log.warning("ExerciseDB 실패: %s", e)
    return {"ok": False, "error": ERROR_MESSAGE, "detail": str(e), "items": []}


# ---------------------------------------------------------------- pages / media
@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/media/sample/{rel:path}", include_in_schema=False)
async def sample_media(rel: str):
    p = sample.media_path(rel)
    if not p:
        raise HTTPException(404)
    return FileResponse(p)


# ---------------------------------------------------------------- API
@app.get("/api/status")
async def status():
    return _respond({
        "dataset": {"ok": dataset.ok, "count": len(dataset.items), "mode": dataset.mode, "error": dataset.error},
        "exdb": {"endpoint": "https://oss.exercisedb.dev/api/v1/exercises",
                 "catalogCached": exdb.cached_catalog() is not None},
        "sample": {"ok": sample.ok, "count": len(sample.items),
                   "enabled": sample.scan_info.get("enabled", False)},
    }, cacheable=False)


@app.get("/api/filters")
async def filters():
    """기구/부위 필터 옵션. key 는 소스 간 표기 차이를 흡수한 정규화 키."""
    equip: dict[str, dict] = {}
    body: dict[str, dict] = {}

    def add(table, keyfn, src, values):
        for v in values:
            e = table.setdefault(keyfn(v), {"key": keyfn(v), "label": v, "sources": {}})
            e["sources"][src] = v

    add(equip, equip_key, "dataset", dataset.equipment_values())
    add(body, body_key, "dataset", dataset.body_values())
    exdb_error = None
    try:
        add(equip, equip_key, "exdb", await exdb.equipment_values())
        add(body, body_key, "exdb", await exdb.body_values())
    except ExdbError as e:
        exdb_error = ERROR_MESSAGE
        log.warning("filters: %s", e)
    if sample.ok:
        add(equip, equip_key, "sample", sorted({v for c in sample.items for v in c["equipment"]}))
        add(body, body_key, "sample", sorted({v for c in sample.items for v in c["bodyParts"]}))
    srt = lambda t: sorted(t.values(), key=lambda e: e["label"].lower())  # noqa: E731
    return _respond({"equipment": srt(equip), "bodyParts": srt(body), "exdbError": exdb_error,
                     "sampleEnabled": sample.ok},
                    cacheable=exdb_error is None and dataset.ok)


@app.get("/api/search")
async def search(
    q: str = Query("", description="운동 이름 (영문 부분일치)"),
    equipment: str = Query("", description="/api/filters 의 equipment key"),
    body_part: str = Query("", description="/api/filters 의 bodyParts key"),
    source: str = Query("all", pattern="^(all|dataset|exdb|sample)$"),
):
    out: dict = {"query": {"q": q, "equipment": equipment, "body_part": body_part, "source": source},
                 "sources": {}}
    want = lambda s: source in ("all", s)  # noqa: E731

    if want("dataset"):
        if dataset.ok:
            found = dataset.search(q, equipment, body_part)
            out["sources"]["dataset"] = {
                "ok": True, "total": len(found),
                "items": [dataset.to_card(x) for x in found[:DATASET_RESULT_CAP]],
            }
        else:
            out["sources"]["dataset"] = {"ok": False, "error": dataset.error, "items": []}

    if want("exdb"):
        t0 = time.perf_counter()
        try:
            r = await exdb.search(q, equipment, body_part)
            out["sources"]["exdb"] = {
                "ok": True, "total": len(r["items"]), "mode": r["mode"],
                "upstreamTotal": r["upstreamTotal"], "truncated": r["truncated"], "note": r.get("note"),
                "items": [ExdbClient.to_card(x) for x in r["items"]],
            }
        except ExdbError as e:
            out["sources"]["exdb"] = _exdb_fail(e)
        out["sources"]["exdb"]["elapsedMs"] = round((time.perf_counter() - t0) * 1000)

    if sample.ok and want("sample"):
        found = sample.search(q, equipment, body_part)
        out["sources"]["sample"] = {"ok": True, "total": len(found), "items": found[:DATASET_RESULT_CAP]}
    return _respond(out, cacheable=_all_ok(out["sources"]))


@app.get("/api/exercise/{source}/{exercise_id}")
async def exercise_detail(source: str, exercise_id: str):
    if source == "dataset":
        x = dataset.by_id.get(exercise_id)
        if not x:
            raise HTTPException(404, "not found")
        return _respond(dataset.to_card(x, detail=True), cacheable=True)
    if source == "exdb":
        try:
            return _respond(ExdbClient.to_card(await exdb.get_one(exercise_id), detail=True), cacheable=True)
        except ExdbError as e:
            raise HTTPException(502, f"{ERROR_MESSAGE} ({e})")
    if source == "sample":
        c = sample.by_id.get(exercise_id)
        if not c:
            raise HTTPException(404, "not found")
        return c
    raise HTTPException(404, "unknown source")


def _match(names_items: list[tuple[str, dict]], qn: str):
    exact = [it for n, it in names_items if n == qn]
    partial = [it for n, it in names_items if n != qn and (qn in n or (n and n in qn))]
    return exact, partial


@app.get("/api/compare")
async def compare(name: str = Query(..., min_length=1)):
    """두(세) 소스에서 같은 운동명을 찾는다: 소문자+공백 정리 후 완전일치, 없으면 부분일치 후보."""
    qn = norm_name(name)
    out: dict = {"query": name, "normalized": qn, "sources": {}}

    def side(exact_cards, cand_cards, extra=None):
        d = {"ok": True, "matchType": "exact" if exact_cards else ("partial" if cand_cards else "none"),
             "exact": exact_cards, "candidates": cand_cards[:COMPARE_CANDIDATE_CAP],
             "candidateTotal": len(cand_cards)}
        d.update(extra or {})
        return d

    # 소스 1
    if dataset.ok:
        pairs = [(norm_name(x["name"]), x) for x in dataset.items]
        ex, part = _match(pairs, qn)
        part.sort(key=lambda x: (len(x["name"]), x["name"]))
        out["sources"]["dataset"] = side([dataset.to_card(x, detail=True) for x in ex],
                                         [dataset.to_card(x) for x in part])
    else:
        out["sources"]["dataset"] = {"ok": False, "error": dataset.error}

    # 소스 2
    try:
        catalog = exdb.cached_catalog()
        if catalog is not None:
            pool, mode = catalog, "catalog-cache"
        else:
            r = await exdb.query(name=name.strip())
            pool, mode = r["items"], "upstream-name-search"
        pairs = [(norm_name(x.get("name", "")), x) for x in pool]
        ex, part = _match(pairs, qn)
        part.sort(key=lambda x: (len(x["name"]), x["name"].lower()))
        out["sources"]["exdb"] = side([ExdbClient.to_card(x, detail=True) for x in ex],
                                      [ExdbClient.to_card(x) for x in part], {"mode": mode})
    except ExdbError as e:
        out["sources"]["exdb"] = _exdb_fail(e)

    # 선택 소스 3
    if sample.ok:
        pairs = [(norm_name(c["name"]), c) for c in sample.items]
        ex, part = _match(pairs, qn)
        part.sort(key=lambda c: len(c["name"]))
        out["sources"]["sample"] = side(ex, part)
    return _respond(out, cacheable=_all_ok(out["sources"]))


@app.get("/api/report")
async def report(refresh: bool = False):
    out: dict = {"generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"), "sources": {}}
    out["sources"]["dataset"] = (rpt.dataset_report(dataset.items) if dataset.ok
                                 else {"ok": False, "error": dataset.error})
    exdb_names: list[str] | None = None
    t0 = time.perf_counter()
    try:
        items, total = await exdb.catalog(refresh=refresh)
        out["sources"]["exdb"] = rpt.exdb_report(items, total)
        out["sources"]["exdb"]["fetchMs"] = round((time.perf_counter() - t0) * 1000)
        out["sources"]["exdb"]["cacheTtlSeconds"] = 600
        exdb_names = [x.get("name", "") for x in items]
    except ExdbError as e:
        out["sources"]["exdb"] = {"ok": False, "error": ERROR_MESSAGE, "detail": str(e)}

    ds_names = [x["name"] for x in dataset.items]
    out["common"] = {"dataset_exdb": rpt.common_names(ds_names, exdb_names) if exdb_names is not None
                     else {"error": ERROR_MESSAGE}}
    if sample.ok:
        out["sources"]["sample"] = rpt.sample_report(sample.items)
        sn = [c["name"] for c in sample.items]
        out["common"]["dataset_sample"] = rpt.common_names(ds_names, sn)
        if exdb_names is not None:
            out["common"]["exdb_sample"] = rpt.common_names(exdb_names, sn)
    # refresh=true 는 '새로 수집' 요청이므로 CDN에 남기지 않는다
    return _respond(out, cacheable=not refresh and _all_ok(out["sources"]))


@app.get("/api/sample/scan")
async def sample_scan():
    """선택 소스 3 폴더 스캔 결과 (발견한 JSON 구조, 키, 필드 매핑, 미디어 수)."""
    return _respond(sample.scan_info, cacheable=False)
