"""소스 2: ExerciseDB V1 공개 엔드포인트 프록시 클라이언트.

2026-12-13 실제 호출로 확인한 사항 (추측 파라미터 없음):
  GET /api/v1/exercises
    응답: {"success": true, "meta": {total, hasNextPage, hasPreviousPage, nextCursor?, previousCursor?}, "data": [...]}
    limit      : 페이지 크기. 100/500을 요청해도 25개만 반환됨 → 실질 최대 25
    after      : 다음 페이지 커서 (meta.nextCursor 값). 'cursor' 파라미터는 무시됨
    name       : 이름 검색. 부분일치가 아니라 퍼지 검색 ("bench" → "EZ-Bar Standing French Press" 포함)
    equipments : 기구 필터 (대소문자 무시, 값은 /equipments 목록 표기)
    bodyParts  : 부위 필터 (값은 /bodyparts 목록 표기)
    search/q/query 파라미터는 무시됨 → 사용하지 않음
  GET /api/v1/exercises/{exerciseId}  단건 조회
  GET /api/v1/equipments, /api/v1/bodyparts, /api/v1/muscles  → {"success":true,"data":[{"name":...}]}
  항목 필드: exerciseId, name, gifUrl, bodyParts, equipments, targetMuscles, secondaryMuscles, instructions
  (instructions 는 "Step:1 ..." 접두어가 붙은 문자열 배열)

이 모듈은 JSON 응답만 메모리에 최대 10분 캐시한다.
GIF 등 미디어는 절대 내려받거나 저장하지 않는다 — 프런트엔드가 gifUrl 원본 주소를 그대로 <img>로 쓴다.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import ssl
import time

import httpx

from app.common import body_key, equip_key, norm_name

try:  # OS 인증서 저장소 사용 (TLS 검증 유지)
    import truststore

    _VERIFY: ssl.SSLContext | bool = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
except ImportError:  # pragma: no cover
    _VERIFY = True

log = logging.getLogger(__name__)

# 테스트용 덮어쓰기(장애 재현 등). 기본값은 공개 V1 엔드포인트
BASE_URL = os.environ.get("EXDB_BASE_URL", "https://oss.exercisedb.dev/api/v1")
TIMEOUT_S = 10.0
CACHE_TTL_S = 600  # 10분
PAGE_LIMIT = 25  # 관측된 서버 최대 페이지 크기
SEARCH_MAX_PAGES = 4  # 검색 한 번에 최대 100건까지만 훑는다
CRAWL_MAX_PAGES = 120  # 전체 목록(리포트용) 안전 상한: 25 × 120 = 3000
CRAWL_DELAY_S = 1.0  # 전체 목록 수집 시 페이지 간 간격 (429 방지)
CRAWL_MAX_429_WAIT_S = 30  # 수집 중 429의 Retry-After 가 이 이하면 기다렸다 이어서 받음
CRAWL_MAX_429_RETRIES = 5
DEFAULT_COOLDOWN_S = 60  # 429 수신 시 Retry-After 가 없으면 이 시간만큼 업스트림 호출 중단
NETWORK_FAIL_COOLDOWN_S = 15  # 타임아웃/연결 실패 직후 이 시간 동안은 10초를 다시 기다리지 않고 즉시 실패
ERROR_MESSAGE = "ExerciseDB 응답 없음"

_STEP_PREFIX = re.compile(r"^\s*Step\s*:?\s*\d+\s*[:.)-]?\s*", re.I)


class ExdbError(Exception):
    def __init__(self, msg: str, retry_after: float | None = None):
        super().__init__(msg)
        self.retry_after = retry_after  # 429 이면 대기 권고 시간(초)


class ExdbClient:
    name = "exdb"
    label = "ExerciseDB V1"

    def __init__(self) -> None:
        self._client = httpx.AsyncClient(
            base_url=BASE_URL,
            timeout=TIMEOUT_S,
            verify=_VERIFY,
            headers={"User-Agent": "exercise-sandbox/0.1 (local evaluation)"},
        )
        self._cache: dict[tuple, tuple[float, dict]] = {}
        self._catalog: tuple[float, list[dict], int] | None = None
        self._crawl_lock = asyncio.Lock()
        self._index: dict[str, dict] = {}  # 받은 JSON에서 exerciseId -> 항목 (상세 재요청 방지)
        self._cooldown_until = 0.0

    async def aclose(self) -> None:
        await self._client.aclose()

    # ---------- HTTP + 캐시 ----------
    async def _get(self, path: str, params: dict | None = None) -> dict:
        params = {k: v for k, v in (params or {}).items() if v not in (None, "")}
        key = (path, tuple(sorted(params.items())))
        now = time.monotonic()
        hit = self._cache.get(key)
        if hit and now - hit[0] < CACHE_TTL_S:
            return hit[1]
        if now < self._cooldown_until:
            raise ExdbError(f"직전 실패로 잠시 호출 중단 ({int(self._cooldown_until - now) + 1}초 남음)",
                            retry_after=self._cooldown_until - now)
        try:
            # httpx 타임아웃은 단계별(connect/read)이므로 요청 전체에도 10초 상한을 건다
            r = await asyncio.wait_for(self._client.get(path, params=params), TIMEOUT_S)
        except (httpx.HTTPError, asyncio.TimeoutError) as e:
            self._cooldown_until = time.monotonic() + NETWORK_FAIL_COOLDOWN_S
            raise ExdbError(f"{type(e).__name__}: {e}".strip(": ")) from e
        if r.status_code == 429:
            ra = r.headers.get("Retry-After", "")
            wait = int(ra) if ra.isdigit() else DEFAULT_COOLDOWN_S
            self._cooldown_until = time.monotonic() + wait
            raise ExdbError(f"HTTP 429 요청 한도 초과 — {wait}초간 호출 중단", retry_after=wait)
        if r.status_code != 200:
            raise ExdbError(f"HTTP {r.status_code}")
        try:
            data = r.json()
        except ValueError as e:
            raise ExdbError("JSON이 아닌 응답") from e
        if not isinstance(data, dict) or not data.get("success"):
            raise ExdbError(f"success=false: {str(data)[:200]}")
        self._cache[key] = (now, data)
        payload = data.get("data")
        for x in payload if isinstance(payload, list) else [payload]:
            if isinstance(x, dict) and x.get("exerciseId"):
                self._index[x["exerciseId"]] = x
        if len(self._cache) > 500:  # 만료 항목 정리
            self._cache = {k: v for k, v in self._cache.items() if now - v[0] < CACHE_TTL_S}
        return data

    # ---------- 변환 ----------
    @staticmethod
    def to_card(x: dict, detail: bool = False) -> dict:
        card = {
            "source": "exdb",
            "id": x.get("exerciseId"),
            "name": x.get("name", ""),
            "gif": x.get("gifUrl"),  # 원본 URL 그대로 (재호스팅 금지)
            "thumb": None,
            "equipment": list(x.get("equipments") or []),
            "bodyParts": list(x.get("bodyParts") or []),
            "target": list(x.get("targetMuscles") or []),
            "secondary": list(x.get("secondaryMuscles") or []),
            "attribution": None,
            "extra": {},
        }
        if detail:
            card["stepsLang"] = "en"
            card["steps"] = [_STEP_PREFIX.sub("", s) for s in (x.get("instructions") or [])]
            card["stepsEn"] = []
            card["mediaFileSize"] = None  # 서버는 미디어를 받지 않으므로 브라우저에서 naturalWidth로 측정
        return card

    # ---------- 메타 목록 ----------
    async def equipment_values(self) -> list[str]:
        d = await self._get("/equipments")
        return sorted(x["name"] for x in d.get("data", []) if x.get("name"))

    async def body_values(self) -> list[str]:
        d = await self._get("/bodyparts")
        return sorted(x["name"] for x in d.get("data", []) if x.get("name"))

    async def raw_for_equip_key(self, key: str) -> str | None:
        for v in await self.equipment_values():
            if equip_key(v) == key:
                return v
        return None

    async def raw_for_body_key(self, key: str) -> str | None:
        for v in await self.body_values():
            if body_key(v) == key:
                return v
        return None

    # ---------- 조회 ----------
    async def get_one(self, exercise_id: str) -> dict:
        if exercise_id in self._index:  # 목록 응답에 이미 전체 필드가 있음
            return self._index[exercise_id]
        d = await self._get(f"/exercises/{exercise_id}")
        return d["data"]

    async def query(self, *, name: str = "", equipments: str = "", body_parts: str = "",
                    max_pages: int = SEARCH_MAX_PAGES) -> dict:
        """업스트림 필터로 최대 max_pages 페이지를 가져온다."""
        items: list[dict] = []
        cursor = None
        total = None
        has_next = False
        for _ in range(max_pages):
            d = await self._get("/exercises", {
                "limit": PAGE_LIMIT, "after": cursor, "name": name,
                "equipments": equipments, "bodyParts": body_parts,
            })
            meta = d.get("meta") or {}
            total = meta.get("total", total)
            items.extend(d.get("data") or [])
            has_next = bool(meta.get("hasNextPage"))
            cursor = meta.get("nextCursor")
            if not has_next or not cursor:
                has_next = False
                break
        return {"items": items, "upstreamTotal": total, "truncated": has_next}

    def cached_catalog(self) -> list[dict] | None:
        if self._catalog and time.monotonic() - self._catalog[0] < CACHE_TTL_S:
            return self._catalog[1]
        return None

    async def catalog(self, refresh: bool = False) -> tuple[list[dict], int | None]:
        """전체 운동 목록(JSON만)을 커서로 순회해 10분간 메모리에 보관. 리포트/공통 이름 계산용."""
        async with self._crawl_lock:
            if not refresh and self._catalog and time.monotonic() - self._catalog[0] < CACHE_TTL_S:
                return self._catalog[1], self._catalog[2]
            items: list[dict] = []
            cursor = None
            total = None
            retries = 0
            for page in range(CRAWL_MAX_PAGES):
                if page:
                    await asyncio.sleep(CRAWL_DELAY_S)
                while True:
                    try:
                        d = await self._get("/exercises", {"limit": PAGE_LIMIT, "after": cursor})
                        break
                    except ExdbError as e:
                        ra = e.retry_after
                        if ra is not None and ra <= CRAWL_MAX_429_WAIT_S and retries < CRAWL_MAX_429_RETRIES:
                            retries += 1
                            log.info("수집 중 429 — %.0f초 대기 후 재시도 (%d/%d)", ra, retries, CRAWL_MAX_429_RETRIES)
                            await asyncio.sleep(ra + 1)
                            continue
                        raise ExdbError(f"{e} (전체 목록 {len(items)}건 수집 후 중단)") from e
                meta = d.get("meta") or {}
                total = meta.get("total", total)
                items.extend(d.get("data") or [])
                cursor = meta.get("nextCursor")
                if not meta.get("hasNextPage") or not cursor:
                    break
            self._catalog = (time.monotonic(), items, total)
            log.info("ExerciseDB 전체 목록 %d건 (meta.total=%s)", len(items), total)
            return items, total

    async def search(self, q: str = "", equip: str = "", body: str = "") -> dict:
        """이름 영문 부분일치 + 기구/부위 필터.

        - 전체 목록이 캐시돼 있으면(리포트를 한 번 열었으면) 그걸로 로컬 필터 → 정확한 부분일치
        - 아니면 업스트림 name(퍼지)/equipments/bodyParts 필터로 최대 100건을 받아 로컬에서 부분일치로 거른다
        """
        qn = norm_name(q)
        catalog = self.cached_catalog()
        if catalog is not None:
            items = [x for x in catalog
                     if (not qn or qn in norm_name(x.get("name", "")))
                     and (not equip or any(equip_key(v) == equip for v in x.get("equipments") or []))
                     and (not body or any(body_key(v) == body for v in x.get("bodyParts") or []))]
            mode, upstream_total, truncated = "catalog-cache", len(catalog), False
        else:
            eq_raw = await self.raw_for_equip_key(equip) if equip else ""
            bp_raw = await self.raw_for_body_key(body) if body else ""
            if (equip and not eq_raw) or (body and not bp_raw):
                return {"items": [], "mode": "upstream", "upstreamTotal": 0, "truncated": False,
                        "note": "ExerciseDB에는 해당 기구/부위 값이 없음"}
            r = await self.query(name=q.strip(), equipments=eq_raw, body_parts=bp_raw)
            items = r["items"]
            if qn:
                items = [x for x in items if qn in norm_name(x.get("name", ""))]
            mode, upstream_total, truncated = "upstream", r["upstreamTotal"], r["truncated"]
        if qn:
            items.sort(key=lambda x: (norm_name(x["name"]) != qn, len(x["name"]), x["name"].lower()))
        return {"items": items, "mode": mode, "upstreamTotal": upstream_total, "truncated": truncated}
