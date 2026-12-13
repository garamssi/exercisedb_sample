"""선택 소스 3: ExerciseDB 유료 데이터셋의 무료 샘플 (사용자가 직접 내려받은 로컬 폴더).

환경변수 EXDB_SAMPLE_DIR 이 지정되고 폴더가 존재할 때만 동작하고, 아니면 조용히 건너뛴다.

폴더 구조를 미리 가정하지 않는다. 시작 시 폴더를 스캔해서
  1) 모든 *.json 을 열어 '이름(name) 키를 가진 객체의 배열'을 찾고 (최상위 배열 / 객체 안의 배열 / 파일당 객체 1개 모두 허용)
  2) 그 객체들의 실제 키 목록을 보고 필드를 매핑하며
  3) 미디어 파일(gif/png/jpg/webp/mp4)을 파일명(stem)으로 색인해 레코드와 연결한다.
스캔 결과(발견한 JSON 구조, 키, 매핑, 미디어 개수)는 /api/sample/scan 에서 그대로 확인할 수 있다.
작성 시점에는 샘플 폴더가 없어 실제 구조를 검증하지 못했다 → 매핑이 틀리면 scan 결과를 보고 FIELD_CANDIDATES 를 고칠 것.
"""
from __future__ import annotations

import json
import logging
import os
from collections import Counter
from pathlib import Path

from app.common import body_key, equip_key, norm_name
from app.sources.exdb import _STEP_PREFIX

log = logging.getLogger(__name__)

MEDIA_EXT = {".gif", ".png", ".jpg", ".jpeg", ".webp", ".mp4"}
MEDIA_PREFIX = "/media/sample"
MAX_JSON_BYTES = 200 * 1024 * 1024

# 표준 필드 -> 후보 키 (먼저 발견되는 것을 사용)
FIELD_CANDIDATES = {
    "id": ["exerciseId", "id", "_id", "uuid"],
    "name": ["name", "title", "exerciseName"],
    "gif": ["gifUrl", "gif_url", "gif", "gifPath", "videoUrl", "video_url", "imageUrl", "image"],
    "equipment": ["equipments", "equipment"],
    "bodyParts": ["bodyParts", "bodyPart", "body_part", "body_parts"],
    "target": ["targetMuscles", "target", "targetMuscle", "target_muscles"],
    "secondary": ["secondaryMuscles", "secondary_muscles", "secondaryMuscle"],
    "instructions": ["instructions", "instruction_steps", "steps"],
}


def _as_list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, list):
        return [str(s) for s in v if s not in (None, "")]
    return [str(v)]


def _instructions(v) -> tuple[str | None, list[str]]:
    lang, steps = _instructions_raw(v)
    return lang, [_STEP_PREFIX.sub("", s) for s in steps]


def _instructions_raw(v) -> tuple[str | None, list[str]]:
    if isinstance(v, dict):  # 언어별
        for lang in ("ko", "en"):
            if v.get(lang):
                return lang, _as_list(v[lang])
        for lang, val in v.items():
            return lang, _as_list(val)
        return None, []
    return "en", _as_list(v)


def _find_record_lists(obj, path="$"):
    """name 계열 키를 가진 dict 배열을 재귀 탐색 (깊이 제한 3)."""
    name_keys = FIELD_CANDIDATES["name"]
    if isinstance(obj, list):
        dicts = [x for x in obj if isinstance(x, dict)]
        if dicts and sum(any(k in d for k in name_keys) for d in dicts) >= max(1, len(dicts) // 2):
            yield path, dicts
            return
    if isinstance(obj, dict):
        if any(k in obj for k in name_keys) and path == "$":
            yield path, [obj]
            return
        if path.count(".") < 3:
            for k, v in obj.items():
                if isinstance(v, (list, dict)):
                    yield from _find_record_lists(v, f"{path}.{k}")


class SampleSource:
    name = "sample"
    label = "ExerciseDB 샘플(로컬)"

    def __init__(self) -> None:
        raw = os.environ.get("EXDB_SAMPLE_DIR", "").strip()
        self.root: Path | None = Path(raw).expanduser().resolve() if raw else None
        self.items: list[dict] = []  # 정규화된 카드(상세 포함)
        self.by_id: dict[str, dict] = {}
        self.media: dict[str, Path] = {}
        self.scan_info: dict = {"enabled": False}

    @property
    def ok(self) -> bool:
        return bool(self.items)

    def load(self) -> None:
        if not self.root or not self.root.is_dir():
            self.scan_info = {"enabled": False,
                              "reason": "EXDB_SAMPLE_DIR 미지정 또는 폴더 없음 (조용히 건너뜀)"}
            return
        try:
            self._scan_and_load()
        except Exception as e:  # 선택 기능이므로 앱 시작을 막지 않는다
            log.exception("샘플 폴더 로드 실패")
            self.scan_info = {"enabled": True, "root": str(self.root), "error": repr(e)}

    def _scan_and_load(self) -> None:
        ext_count: Counter = Counter()
        json_files: list[Path] = []
        for p in self.root.rglob("*"):
            if not p.is_file():
                continue
            ext = p.suffix.lower()
            ext_count[ext] += 1
            if ext == ".json":
                json_files.append(p)
            elif ext in MEDIA_EXT:
                self.media.setdefault(p.stem, p)
                self.media.setdefault(p.stem.lower(), p)

        json_report = []
        records: list[tuple[str, dict]] = []
        for jp in sorted(json_files):
            info: dict = {"file": str(jp.relative_to(self.root))}
            try:
                if jp.stat().st_size > MAX_JSON_BYTES:
                    info["skipped"] = "too large"
                    json_report.append(info)
                    continue
                with open(jp, encoding="utf-8-sig") as f:
                    obj = json.load(f)
            except Exception as e:
                info["error"] = repr(e)
                json_report.append(info)
                continue
            info["topLevel"] = type(obj).__name__
            info["recordLists"] = []
            for path, dicts in _find_record_lists(obj):
                keys = Counter(k for d in dicts for k in d)
                info["recordLists"].append({"path": path, "count": len(dicts),
                                            "keys": dict(keys.most_common(40))})
                records.extend((str(jp), d) for d in dicts)
            json_report.append(info)

        all_keys = Counter(k for _, d in records for k in d)
        mapping = {std: next((c for c in cands if c in all_keys), None)
                   for std, cands in FIELD_CANDIDATES.items()}

        seen = set()
        for src_file, d in records:
            card = self._to_card(d, mapping)
            if not card["name"]:
                continue
            uid = card["id"]
            if uid in seen:  # 여러 JSON에 같은 레코드가 있을 수 있음
                continue
            seen.add(uid)
            self.items.append(card)
            self.by_id[uid] = card

        self.scan_info = {
            "enabled": True,
            "root": str(self.root),
            "extensions": dict(ext_count.most_common()),
            "jsonFiles": json_report,
            "fieldMapping": mapping,
            "records": len(self.items),
            "recordsWithLocalMedia": sum(1 for c in self.items if c["gif"] and c["gif"].startswith(MEDIA_PREFIX)),
            "mediaFiles": len({str(p) for p in self.media.values()}),
        }
        log.info("ExerciseDB 샘플: %d건 로드, 매핑=%s", len(self.items), mapping)

    def _resolve_media(self, raw_gif: str | None, ident: str) -> str | None:
        candidates = []
        if raw_gif:
            stem = Path(raw_gif.split("?")[0]).stem
            candidates += [stem, stem.lower()]
        candidates += [ident, ident.lower()]
        for c in candidates:
            p = self.media.get(c)
            if p:
                return f"{MEDIA_PREFIX}/{p.relative_to(self.root).as_posix()}"
        # 로컬 파일이 없으면 원본 URL을 그대로 (http 로 시작할 때만)
        if raw_gif and raw_gif.startswith(("http://", "https://")):
            return raw_gif
        return None

    def _to_card(self, d: dict, m: dict) -> dict:
        get = lambda std: d.get(m[std]) if m.get(std) else None  # noqa: E731
        name = str(get("name") or "").strip()
        ident = str(get("id") or name)
        lang, steps = _instructions(get("instructions"))
        return {
            "source": self.name,
            "id": ident,
            "name": name,
            "gif": self._resolve_media(get("gif") if isinstance(get("gif"), str) else None, ident),
            "thumb": None,
            "equipment": _as_list(get("equipment")),
            "bodyParts": _as_list(get("bodyParts")),
            "target": _as_list(get("target")),
            "secondary": _as_list(get("secondary")),
            "attribution": None,
            "extra": {},
            "stepsLang": lang,
            "steps": steps,
            "stepsEn": [],
            "mediaFileSize": None,
        }

    def media_path(self, rel: str) -> Path | None:
        """경로 탈출 방지: 샘플 폴더 내부의 미디어 파일만 허용."""
        if not self.root:
            return None
        p = (self.root / rel).resolve()
        if self.root not in p.parents or p.suffix.lower() not in MEDIA_EXT or not p.is_file():
            return None
        return p

    def search(self, q: str = "", equip: str = "", body: str = "") -> list[dict]:
        qn = norm_name(q)
        out = [c for c in self.items
               if (not qn or qn in norm_name(c["name"]))
               and (not equip or any(equip_key(v) == equip for v in c["equipment"]))
               and (not body or any(body_key(v) == body for v in c["bodyParts"]))]
        if qn:
            out.sort(key=lambda c: (norm_name(c["name"]) != qn, len(c["name"])))
        return out
