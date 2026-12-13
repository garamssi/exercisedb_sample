"""소스 간 공통 정규화 도구."""
from __future__ import annotations

import re

_KEY_STRIP = re.compile(r"[\s\-_]+")

# 두 소스의 기구 표기 차이 중 실제 목록을 비교해 '같은 기구'라고 판단한 것만 매핑한다.
#   exercises-dataset          ExerciseDB V1 (/equipments)
#   "body weight"          ->  "bodyweight"     (공백 제거로 자동 일치)
#   "ez barbell"           ->  "EZ bar"
#   "skierg machine"       ->  "ski ergometer"
# "band" / "wheel roller" 처럼 대응이 불확실한 값은 매핑하지 않는다.
EQUIP_ALIASES = {
    "ezbarbell": "ezbar",
    "skiergmachine": "skiergometer",
}


def norm_name(s: str) -> str:
    """이름 비교용: 소문자 + 공백 정리."""
    return " ".join((s or "").lower().split())


def raw_key(s: str) -> str:
    return _KEY_STRIP.sub("", (s or "").lower())


def equip_key(s: str) -> str:
    k = raw_key(s)
    return EQUIP_ALIASES.get(k, k)


def body_key(s: str) -> str:
    return raw_key(s)


def gif_size_from_file(path) -> tuple[int, int] | None:
    """GIF 헤더(논리 화면 크기)에서 가로×세로를 읽는다. 로컬 파일 전용."""
    try:
        with open(path, "rb") as f:
            head = f.read(10)
    except OSError:
        return None
    if len(head) < 10 or head[:3] != b"GIF":
        return None
    return int.from_bytes(head[6:8], "little"), int.from_bytes(head[8:10], "little")
