"""데이터 품질 점검 리포트."""
from __future__ import annotations

from collections import Counter

from app.common import norm_name

# target 값별로 '어긋나지 않는다'고 보는 muscle_group 값.
# 판정 기준: muscle_group 이 target 과 같은 근육(동의어/하위 근육)을 가리키면 일치로 본다.
# cardiovascular system 은 특정 근육이 아니므로 판정 제외.
TARGET_COMPAT: dict[str, set[str]] = {
    "pectorals": {"chest", "pectorals"},
    "delts": {"shoulders", "deltoids", "delts", "rotator cuff"},
    "biceps": {"biceps"},
    "triceps": {"triceps"},
    "abs": {"abs", "abdominals", "core", "obliques"},
    "glutes": {"glutes"},
    "quads": {"quadriceps", "quads"},
    "hamstrings": {"hamstrings"},
    "calves": {"calves", "soleus"},
    "lats": {"lats", "latissimus dorsi"},
    "upper back": {"upper back", "rhomboids", "trapezius", "traps", "lats", "latissimus dorsi"},
    "traps": {"traps", "trapezius"},
    "forearms": {"forearms", "wrist flexors", "wrist extensors", "wrists", "hands"},
    "spine": {"lower back", "spine"},
    "adductors": {"adductors"},
    "abductors": {"abductors"},
    "serratus anterior": {"serratus anterior"},
    "levator scapulae": {"levator scapulae", "traps", "trapezius"},
}
SKIP_TARGETS = {"cardiovascular system"}


def _sorted_counts(c: Counter) -> dict:
    return dict(sorted(c.items(), key=lambda kv: (-kv[1], kv[0])))


def dataset_report(items: list[dict]) -> dict:
    by_equipment = Counter(x.get("equipment") or "(없음)" for x in items)
    by_body = Counter(x.get("body_part") or "(없음)" for x in items)

    ko_missing = []
    step_mismatch = []
    for x in items:
        instr = x.get("instructions") or {}
        steps = x.get("instruction_steps") or {}
        ko_text = (instr.get("ko") or "").strip() if isinstance(instr.get("ko"), str) else ""
        ko_steps = [s for s in (steps.get("ko") or []) if str(s).strip()]
        en_steps = [s for s in (steps.get("en") or []) if str(s).strip()]
        if not ko_text or not ko_steps:
            ko_missing.append({"id": x["id"], "name": x["name"],
                               "instructions_ko": bool(ko_text), "instruction_steps_ko": bool(ko_steps)})
        if len(ko_steps) != len(en_steps):
            step_mismatch.append({"id": x["id"], "name": x["name"], "ko": len(ko_steps), "en": len(en_steps)})

    mismatches = []
    unchecked = Counter()
    for x in items:
        target = (x.get("target") or "").lower()
        mg = (x.get("muscle_group") or "").lower()
        if target in SKIP_TARGETS or target not in TARGET_COMPAT:
            unchecked[target or "(없음)"] += 1
            continue
        if mg not in TARGET_COMPAT[target]:
            sec = [s.lower() for s in x.get("secondary_muscles") or []]
            mismatches.append({
                "id": x["id"], "name": x["name"], "target": x.get("target"),
                "muscle_group": x.get("muscle_group"), "secondary_muscles": x.get("secondary_muscles"),
                "muscle_group_equals_first_secondary": bool(sec) and sec[0] == mg,
            })

    return {
        "total": len(items),
        "byEquipment": _sorted_counts(by_equipment),
        "byBodyPart": _sorted_counts(by_body),
        "koMissing": {"count": len(ko_missing), "items": ko_missing},
        "koEnStepCountMismatch": {"count": len(step_mismatch), "items": step_mismatch},
        "muscleGroupVsTarget": {
            "rule": "target별 허용 muscle_group 집합(동의어·하위 근육)에 없으면 '어긋남'. "
                    "cardiovascular system 은 판정 제외.",
            "allowed": {k: sorted(v) for k, v in TARGET_COMPAT.items()},
            "checked": len(items) - sum(unchecked.values()),
            "unchecked": dict(unchecked),
            "count": len(mismatches),
            "equalsFirstSecondaryCount": sum(m["muscle_group_equals_first_secondary"] for m in mismatches),
            "equalsFirstSecondaryOverall": sum(
                1 for x in items
                if (x.get("secondary_muscles") or [None])[0] is not None
                and str(x["secondary_muscles"][0]).lower() == (x.get("muscle_group") or "").lower()),
            "items": mismatches,
        },
    }


def exdb_report(items: list[dict], meta_total: int | None) -> dict:
    by_equipment = Counter(v for x in items for v in (x.get("equipments") or ["(없음)"]))
    by_body = Counter(v for x in items for v in (x.get("bodyParts") or ["(없음)"]))
    names = Counter(norm_name(x.get("name", "")) for x in items)
    dup = {n: c for n, c in names.items() if c > 1}
    return {
        "total": len(items),
        "metaTotal": meta_total,
        "uniqueIds": len({x.get("exerciseId") for x in items}),
        "uniqueNames": len(names),
        "duplicateNames": {"count": len(dup), "items": dict(sorted(dup.items()))},
        "byEquipment": _sorted_counts(by_equipment),
        "byBodyPart": _sorted_counts(by_body),
        "note": "기구/부위는 배열이므로 한 운동이 여러 항목에 집계될 수 있음",
    }


def sample_report(cards: list[dict]) -> dict:
    return {
        "total": len(cards),
        "byEquipment": _sorted_counts(Counter(v for c in cards for v in (c["equipment"] or ["(없음)"]))),
        "byBodyPart": _sorted_counts(Counter(v for c in cards for v in (c["bodyParts"] or ["(없음)"]))),
    }


def common_names(a: list[str], b: list[str]) -> dict:
    common = sorted({norm_name(n) for n in a} & {norm_name(n) for n in b})
    return {"rule": "소문자 변환 + 공백 정리 후 완전일치", "count": len(common), "items": common}
