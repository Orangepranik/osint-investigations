#!/usr/bin/env python3
"""Создание каркаса нового дела из templates/case/.

    python3 scripts/new_case.py "Отравление собак в микрорайоне Западный"
    python3 scripts/new_case.py "..." --maintainer @nickname --year 2026

Скрипт сам подбирает следующий свободный номер в пределах года,
транслитерирует название в slug и подставляет даты.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "templates" / "case"
CASES = ROOT / "cases"

TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    # украинский/белорусский на случай смешанных названий
    "і": "i", "ї": "yi", "є": "ye", "ґ": "g", "ў": "u",
}

MAX_SLUG = 60


def slugify(title: str) -> str:
    out = []
    for ch in title.lower():
        if ch in TRANSLIT:
            out.append(TRANSLIT[ch])
        elif ch.isalnum() and ch.isascii():
            out.append(ch)
        else:
            out.append("-")
    slug = re.sub(r"-+", "-", "".join(out)).strip("-")
    if len(slug) > MAX_SLUG:
        slug = slug[:MAX_SLUG].rsplit("-", 1)[0].strip("-") or slug[:MAX_SLUG].strip("-")
    return slug


def next_id(year: int) -> str:
    """Максимальный использованный номер в году + 1. Номера не переиспользуются."""
    used = 0
    if CASES.is_dir():
        for path in CASES.glob("*/*"):
            if not path.is_dir():
                continue
            m = re.match(rf"^{year}-(\d{{3}})(?:-|$)", path.name)
            if m:
                used = max(used, int(m.group(1)))
    return f"{year}-{used + 1:03d}"


def substitute(text: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def main() -> int:
    ap = argparse.ArgumentParser(description="Создать каркас нового дела")
    ap.add_argument("title", help="Краткое название дела (без имён физлиц и без адресов)")
    ap.add_argument("--slug", help="Задать slug вручную")
    ap.add_argument("--id", help="Задать ID вручную, формат YYYY-NNN")
    ap.add_argument("--year", type=int, help="Год открытия дела (по умолчанию текущий)")
    ap.add_argument(
        "--maintainer",
        default=os.environ.get("CASE_MAINTAINER", "@Orangepranik"),
        help="GitHub-ник мейнтейнера дела, например @nickname",
    )
    args = ap.parse_args()

    if not TEMPLATE.is_dir():
        print(f"ОШИБКА: не найден шаблон {TEMPLATE}", file=sys.stderr)
        return 1

    today = dt.date.today()
    year = args.year or today.year

    case_id = args.id or next_id(year)
    if not re.fullmatch(r"\d{4}-\d{3}", case_id):
        print(f"ОШИБКА: некорректный ID «{case_id}», ожидается YYYY-NNN", file=sys.stderr)
        return 1
    year = int(case_id[:4])

    slug = args.slug or slugify(args.title)
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", slug):
        print(f"ОШИБКА: некорректный slug «{slug}»", file=sys.stderr)
        return 1

    dest = CASES / str(year) / f"{case_id}-{slug}"
    if dest.exists():
        print(f"ОШИБКА: {dest.relative_to(ROOT)} уже существует", file=sys.stderr)
        return 1

    maintainer = args.maintainer if args.maintainer.startswith("@") else "@" + args.maintainer

    values = {
        "ID": case_id,
        "SLUG": slug,
        "TITLE": args.title.replace('"', "'"),
        "TODAY": today.isoformat(),
        "TODAY_RU": today.strftime("%d.%m.%Y"),
        "YEAR": str(year),
        "MAINTAINER": maintainer,
    }

    dest.mkdir(parents=True)
    handover_template = TEMPLATE / "handover.README.md"

    for src in sorted(TEMPLATE.rglob("*")):
        rel = src.relative_to(TEMPLATE)
        if src == handover_template:
            continue
        target = dest / rel
        if src.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.write_text(substitute(src.read_text("utf-8"), values), "utf-8")
        except UnicodeDecodeError:
            shutil.copy2(src, target)

    # handover/ вне git — создаётся локально из отдельного файла шаблона
    handover = dest / "handover"
    handover.mkdir(exist_ok=True)
    if handover_template.is_file():
        (handover / "README.md").write_text(
            substitute(handover_template.read_text("utf-8"), values), "utf-8"
        )

    manifest = dest / "evidence" / "MANIFEST.sha256"
    manifest.parent.mkdir(exist_ok=True)
    if not manifest.exists():
        manifest.write_text(
            "# SHA-256 доказательств дела. Пересчёт: make manifest CASE="
            f"cases/{year}/{case_id}-{slug}\n",
            "utf-8",
        )

    rel_dest = dest.relative_to(ROOT)
    print(f"Дело создано: {rel_dest}")
    print()
    print("Дальше:")
    print(f"  1. Заполните {rel_dest}/case.yml (статусы — docs/TAXONOMY.md)")
    print(f"  2. Отчёт: {rel_dest}/README.md — все 14 разделов обязательны")
    print(f"  3. Доказательства: {rel_dest}/evidence/evidence-log.csv")
    print(f"  4. Установочные данные — только в {rel_dest}/handover/ (вне git)")
    print("  5. python3 scripts/validate_cases.py")
    print()
    print("Проверьте, что handover/ действительно не попадает в git:")
    print(f"  git check-ignore -v {rel_dest}/handover/README.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
