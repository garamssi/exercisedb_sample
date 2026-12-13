"""소스 1: exercises-dataset (hasaneyldrm/exercises-dataset) 로더.

data/exercises-dataset/data/exercises.json 을 앱 시작 시 한 번만 메모리에 올린다.
실제 파일에서 확인한 필드: id, name, category, body_part, equipment, target, muscle_group,
secondary_muscles, instructions{lang: str}, instruction_steps{lang: list[str]}, image, gif_url,
media_id, created_at, attribution  (created_at 은 요구사항 목록에 없던 추가 필드)
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from app.common import body_key, equip_key, gif_size_from_file, norm_name

log = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATASET_DIR = PROJECT_ROOT / "data" / "exercises-dataset"
JSON_PATH = DATASET_DIR / "data" / "exercises.json"
MEDIA_PREFIX = "/media/dataset"  # main.py 에서 images/, videos/ 를 이 경로 아래로 서빙
ATTRIBUTION = "© Gym visual — https://gymvisual.com/"
LANG_PREF = ("ko", "en")


class DatasetSource:
    name = "dataset"
    label = "exercises-dataset"

    def __init__(self) -> None:
        self.items: list[dict] = []
        self.by_id: dict[str, dict] = {}
        self.error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and bool(self.items)

    def load(self) -> None:
        if not JSON_PATH.exists():
            self.error = (
                f"{JSON_PATH} 없음. README의 설치 절차대로 "
                "git clone --depth 1 https://github.com/hasaneyldrm/exercises-dataset data/exercises-dataset 를 실행하세요."
            )
            log.warning(self.error)
            return
        with open(JSON_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            self.error = "exercises.json 최상위가 배열이 아님"
            return
        self.items = data
        self.by_id = {str(x.get("id")): x for x in data}
        log.info("exercises-dataset: %d개 로드", len(data))

    # ---------- 변환 ----------
    @staticmethod
    def pick_steps(x: dict) -> tuple[str | None, list[str]]:
        """ko 우선, 없으면 en. instruction_steps 가 비면 instructions 문자열로 대체."""
        steps = x.get("instruction_steps") or {}
        texts = x.get("instructions") or {}
        for lang in LANG_PREF:
            v = steps.get(lang)
            if isinstance(v, list) and any(str(s).strip() for s in v):
                return lang, [str(s) for s in v if str(s).strip()]
        for lang in LANG_PREF:
            v = texts.get(lang)
            if isinstance(v, str) and v.strip():
                return lang, [v.strip()]
        return None, []

    def media_url(self, rel: str | None) -> str | None:
        return f"{MEDIA_PREFIX}/{rel}" if rel else None

    def to_card(self, x: dict, detail: bool = False) -> dict:
        card = {
            "source": self.name,
            "id": str(x.get("id")),
            "name": x.get("name", ""),
            "gif": self.media_url(x.get("gif_url")),
            "thumb": self.media_url(x.get("image")),
            "equipment": [x["equipment"]] if x.get("equipment") else [],
            "bodyParts": [x["body_part"]] if x.get("body_part") else [],
            "target": [x["target"]] if x.get("target") else [],
            "secondary": list(x.get("secondary_muscles") or []),
            "attribution": x.get("attribution") or ATTRIBUTION,
            "extra": {"muscle_group": x.get("muscle_group"), "category": x.get("category")},
        }
        if detail:
            lang, steps = self.pick_steps(x)
            card["stepsLang"] = lang
            card["steps"] = steps
            en = (x.get("instruction_steps") or {}).get("en") or []
            card["stepsEn"] = en if lang != "en" else []
            card["availableLangs"] = sorted((x.get("instruction_steps") or {}).keys())
            size = gif_size_from_file(DATASET_DIR / x["gif_url"]) if x.get("gif_url") else None
            card["mediaFileSize"] = {"width": size[0], "height": size[1]} if size else None
        return card

    # ---------- 조회 ----------
    def search(self, q: str = "", equip: str = "", body: str = "") -> list[dict]:
        qn = norm_name(q)
        out = []
        for x in self.items:
            name = norm_name(x.get("name", ""))
            if qn and qn not in name:
                continue
            if equip and equip_key(x.get("equipment", "")) != equip:
                continue
            if body and body_key(x.get("body_part", "")) != body:
                continue
            out.append(x)
        if qn:
            out.sort(key=lambda x: (norm_name(x["name"]) != qn, len(x["name"]), x["name"]))
        return out

    def equipment_values(self) -> list[str]:
        return sorted({x.get("equipment") for x in self.items if x.get("equipment")})

    def body_values(self) -> list[str]:
        return sorted({x.get("body_part") for x in self.items if x.get("body_part")})
