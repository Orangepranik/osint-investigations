#!/usr/bin/env python3
"""Сборка индекса дел в README.md и cases/README.md.

    python3 scripts/build_index.py            # перезаписать индекс
    python3 scripts/build_index.py --check    # только проверить актуальность (для CI)

Индекс вставляется между маркерами:
    README.md         <!-- CASES:START --> … <!-- CASES:END -->
    cases/README.md   <!-- INDEX:START --> … <!-- INDEX:END -->
                      <!-- STATS:START --> … <!-- STATS:END -->
Зависимости: PyYAML.
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

try:
    import yaml
except ModuleNotFoundError:
    print("ОШИБКА: нужен PyYAML → pip install -r scripts/requirements.txt", file=sys.stderr)
    sys.exit(2)

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "cases"

STATUS_RU = {
    "draft": "черновик",
    "investigating": "в работе",
    "published": "опубликовано",
    "escalated": "в органах",
    "resolved": "есть итог",
    "cold": "приостановлено",
    "retracted": "отозвано",
}

CONFIDENCE_RU = {
    "confirmed": "подтверждено",
    "probable": "вероятно",
    "possible": "возможно",
    "unverified": "не проверено",
}

CATEGORY_RU = {
    "physical_abuse": "побои",
    "killing": "убийство",
    "poisoning": "отравление",
    "shooting": "стрельба",
    "trapping": "капканы",
    "torture_content": "контент жестокости",
    "monetized_cruelty": "жестокость за деньги",
    "animal_fighting": "бои",
    "neglect": "ненадлежащее содержание",
    "hoarding": "псевдоприют",
    "abandonment": "оставление",
    "illegal_breeding": "разведение",
    "unlawful_culling": "незаконный отлов",
    "ritual": "ритуальное",
    "threat": "угрозы",
    "distribution": "распространение",
    "other": "иное",
}

OUTCOME_RU = {
    "pending": "ожидается ответ",
    "registered": "зарегистрировано",
    "refused": "отказ",
    "case_opened": "дело возбуждено",
    "closed": "прекращено",
    "unknown": "неизвестно",
}


def load_cases() -> list[dict]:
    out = []
    for case_file in sorted(CASES.glob("*/*/case.yml")):
        try:
            data = yaml.safe_load(case_file.read_text("utf-8")) or {}
        except yaml.YAMLError as exc:
            print(f"ПРОПУСК {case_file.relative_to(ROOT)}: {exc}", file=sys.stderr)
            continue
        if not isinstance(data, dict) or not data.get("id"):
            continue
        data["_dir"] = case_file.parent.relative_to(ROOT).as_posix()
        out.append(data)
    return sorted(out, key=lambda d: str(d.get("id")), reverse=True)


def ru_date(value) -> str:
    if not value:
        return "—"
    try:
        return dt.date.fromisoformat(str(value)).strftime("%d.%m.%Y")
    except ValueError:
        return str(value)


def place(data: dict) -> str:
    city = str(data.get("city") or "—").strip()
    region = str(data.get("region") or "").strip()
    if city in ("", "—"):
        return region or "—"
    if region and region not in ("—", city):
        return f"{city}, {region}"
    return city


def latest_outcome(data: dict) -> str:
    reports = [r for r in (data.get("reports") or []) if isinstance(r, dict)]
    if not reports:
        return "не подавалось"
    last = sorted(reports, key=lambda r: str(r.get("submitted") or ""))[-1]
    label = OUTCOME_RU.get(last.get("outcome"), str(last.get("outcome")))
    return f"{label} (обжаловано)" if last.get("appealed") else label


def build_table(cases: list[dict], base: str = "") -> str:
    if not cases:
        return ("_Публичных дел пока нет. Черновики и дела в работе лежат "
                "в `cases/`, но в индекс не попадают до прохождения чек-листа "
                "(`docs/REPORT_FORMAT.md` §8)._")
    rows = [
        "| ID | Дело | Инцидент | Место | Категория | Тяжесть | Статус | Достоверность | Органы |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for c in cases:
        cats = ", ".join(CATEGORY_RU.get(x, str(x)) for x in (c.get("category") or []))
        title = str(c.get("title", "")).replace("|", "\\|")
        link = f"{base}{c['_dir']}/" if not base else f"{base}{c['_dir'].removeprefix('cases/')}/"
        rows.append(
            f"| [`{c['id']}`]({link}) | {title} | {ru_date(c.get('incident_date'))} "
            f"| {place(c)} | {cats} | `{c.get('severity', '—')}` "
            f"| {STATUS_RU.get(c.get('status'), str(c.get('status')))} "
            f"| {CONFIDENCE_RU.get(c.get('confidence'), str(c.get('confidence')))} "
            f"| {latest_outcome(c)} |"
        )
    return "\n".join(rows)


def build_stats(cases: list[dict]) -> str:
    public = [c for c in cases if c.get("public")]
    lines = [
        f"- **Всего дел в репозитории:** {len(cases)}",
        f"- **Публичных:** {len(public)}",
    ]

    by_status: dict[str, int] = {}
    for c in cases:
        by_status[str(c.get("status"))] = by_status.get(str(c.get("status")), 0) + 1
    if by_status:
        parts = ", ".join(
            f"{STATUS_RU.get(k, k)} — {v}"
            for k, v in sorted(by_status.items(), key=lambda kv: -kv[1])
        )
        lines.append(f"- **По статусу:** {parts}")

    reports = [r for c in cases for r in (c.get("reports") or []) if isinstance(r, dict)]
    if reports:
        by_outcome: dict[str, int] = {}
        for r in reports:
            key = str(r.get("outcome"))
            by_outcome[key] = by_outcome.get(key, 0) + 1
        parts = ", ".join(
            f"{OUTCOME_RU.get(k, k)} — {v}"
            for k, v in sorted(by_outcome.items(), key=lambda kv: -kv[1])
        )
        lines.append(f"- **Обращений в органы:** {len(reports)} ({parts})")
    else:
        lines.append("- **Обращений в органы:** 0")

    victims = sum(c.get("victims_count") or 0 for c in cases)
    if victims:
        lines.append(f"- **Пострадавших животных по делам архива:** не менее {victims}")

    evidence = sum((c.get("evidence") or {}).get("count") or 0 for c in cases)
    archived = sum((c.get("evidence") or {}).get("archived") or 0 for c in cases)
    lines.append(f"- **Доказательств зафиксировано:** {evidence}, с архивной копией: {archived}")

    return "\n".join(lines)


def replace_block(text: str, marker: str, content: str, path: Path) -> str:
    start, end = f"<!-- {marker}:START -->", f"<!-- {marker}:END -->"
    pattern = re.compile(re.escape(start) + r".*?" + re.escape(end), re.S)
    if not pattern.search(text):
        print(f"ОШИБКА: в {path.relative_to(ROOT)} нет маркеров {start} … {end}", file=sys.stderr)
        raise SystemExit(2)
    return pattern.sub(f"{start}\n{content}\n{end}", text)


def main() -> int:
    ap = argparse.ArgumentParser(description="Собрать индекс дел")
    ap.add_argument("--check", action="store_true",
                    help="Только проверить, что индекс актуален (ничего не пишет)")
    args = ap.parse_args()

    cases = load_cases()
    public = [c for c in cases if c.get("public")]

    root_readme = ROOT / "README.md"
    cases_readme = CASES / "README.md"

    updates: list[tuple[Path, str]] = []

    text = root_readme.read_text("utf-8")
    new_text = replace_block(text, "CASES", build_table(public), root_readme)
    new_text = re.sub(r"(дел_в_архиве-)\d+(-)", rf"\g<1>{len(public)}\g<2>", new_text)
    updates.append((root_readme, new_text))

    if cases_readme.is_file():
        ctext = cases_readme.read_text("utf-8")
        cnew = replace_block(ctext, "INDEX", build_table(public, base="./"), cases_readme)
        cnew = replace_block(cnew, "STATS", build_stats(cases), cases_readme)
        updates.append((cases_readme, cnew))

    stale = [path for path, content in updates if path.read_text("utf-8") != content]

    if args.check:
        if stale:
            for path in stale:
                print(f"Индекс устарел: {path.relative_to(ROOT)}")
            print("Запустите: python3 scripts/build_index.py")
            return 1
        print(f"Индекс актуален. Публичных дел: {len(public)} из {len(cases)}.")
        return 0

    for path, content in updates:
        path.write_text(content, "utf-8")
    changed = ", ".join(p.relative_to(ROOT).as_posix() for p in stale) or "изменений нет"
    print(f"Индекс собран. Публичных дел: {len(public)} из {len(cases)}. Обновлено: {changed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
