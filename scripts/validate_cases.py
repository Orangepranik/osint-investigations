#!/usr/bin/env python3
"""Проверка дел: схема case.yml, состав файлов, целостность, «красные линии».

    python3 scripts/validate_cases.py                 # все дела
    python3 scripts/validate_cases.py cases/2026/2026-001-slug
    python3 scripts/validate_cases.py --strict        # предупреждения = ошибки

Ошибки (ERR) блокируют CI. Предупреждения (WARN) — нет, но их нужно читать.
Зависимости: PyYAML.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

try:
    import yaml
except ModuleNotFoundError:
    print("ОШИБКА: нужен PyYAML → pip install -r scripts/requirements.txt", file=sys.stderr)
    sys.exit(2)

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "schema" / "case.schema.json"
CASES = ROOT / "cases"

REQUIRED_FILES = (
    "README.md",
    "case.yml",
    "timeline.md",
    "evidence/README.md",
    "evidence/evidence-log.csv",
    "evidence/MANIFEST.sha256",
)

EVIDENCE_COLUMNS = [
    "id", "type", "description", "source", "source_url", "archive_url",
    "captured_at", "captured_by", "file", "sha256", "disclosure", "notes",
]

SECTION_TITLES = 14

# Грубый скан «красных линий» (POLICY.md). Задача — ловить очевидные утечки,
# а не заменять чтение диффа глазами.
RED_LINES: list[tuple[str, str, str]] = [
    (r"(?<!\d)(?:\+7|8)[ \-(]?9\d{2}[ \-)]?\d{3}[ \-]?\d{2}[ \-]?\d{2}(?!\d)",
     "ERR", "похоже на номер мобильного телефона"),
    (r"\bкв\.\s*\d+", "ERR", "похоже на номер квартиры"),
    (r"\bд\.\s*\d+[а-яА-Я]?\s*,?\s*кв", "ERR", "похоже на адрес с квартирой"),
    (r"\b(?:ул|улица|пр-?кт|проспект|пер|переулок)\.?\s+[А-ЯЁ][а-яё]+[а-яё\s]*,\s*(?:д\.?\s*)?\d+",
     "ERR", "похоже на адрес с номером дома"),
    (r"(?<!\d)\d{2}\s?\d{2}\s\d{6}(?!\d)", "ERR", "похоже на серию и номер паспорта"),
    (r"\b\d{3}-\d{3}-\d{3}\s?\d{2}\b", "ERR", "похоже на СНИЛС"),
    (r"\b\d{4}[ -]\d{4}[ -]\d{4}[ -]\d{4}\b|(?<!\d)\d{16}(?!\d)",
     "WARN", "похоже на номер банковской карты"),
    (r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}", "WARN", "адрес электронной почты в тексте дела"),
    (r"\b(?:убить|прикончить|расправ\w+|поехали\s+к\s+нему|найдём\s+и)\b",
     "WARN", "формулировка, похожая на призыв — проверьте CODE_OF_CONDUCT.md"),
]

RED_LINE_ALLOW = "policy-allow"  # комментарий-исключение в строке


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def err(self, where: str, msg: str) -> None:
        self.errors.append(f"ERR  {where}: {msg}")

    def warn(self, where: str, msg: str) -> None:
        self.warnings.append(f"WARN {where}: {msg}")


# ─────────────────────────── валидатор схемы ───────────────────────────

TYPE_MAP = {
    "string": str, "integer": int, "number": (int, float),
    "boolean": bool, "array": list, "object": dict,
}


def type_ok(value, name: str) -> bool:
    if name == "null":
        return value is None
    if name == "boolean":
        return isinstance(value, bool)
    if name in ("integer", "number") and isinstance(value, bool):
        return False
    return isinstance(value, TYPE_MAP[name])


def check_schema(value, schema: dict, path: str, rep: Report, where: str) -> None:
    if "enum" in schema:
        if value not in schema["enum"]:
            rep.err(where, f"{path}: недопустимое значение {value!r}; "
                           f"допустимо: {', '.join(map(str, schema['enum']))}")
        return

    types = schema.get("type")
    if types is not None:
        names = [types] if isinstance(types, str) else types
        if not any(type_ok(value, n) for n in names):
            rep.err(where, f"{path}: ожидается тип {'|'.join(names)}, получено {type(value).__name__}")
            return

    if value is None:
        return

    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            rep.err(where, f"{path}: значение {value!r} не соответствует формату {schema['pattern']}")
        if "minLength" in schema and len(value) < schema["minLength"]:
            rep.err(where, f"{path}: короче {schema['minLength']} символов")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            rep.err(where, f"{path}: длиннее {schema['maxLength']} символов")

    if isinstance(value, int) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            rep.err(where, f"{path}: меньше минимума {schema['minimum']}")

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            rep.err(where, f"{path}: нужно минимум {schema['minItems']} элемент(ов)")
        item_schema = schema.get("items")
        if item_schema:
            for i, item in enumerate(value):
                check_schema(item, item_schema, f"{path}[{i}]", rep, where)

    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                rep.err(where, f"{path}: отсутствует обязательное поле «{key}»")
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    rep.err(where, f"{path}: неизвестное поле «{key}» (опечатка? см. docs/TAXONOMY.md)")
        for key, sub in props.items():
            if key in value:
                child = f"{path}.{key}" if path else key
                check_schema(value[key], sub, child, rep, where)


# ─────────────────────────── проверки дела ───────────────────────────

def normalize_dates(node):
    """PyYAML разбирает 2026-02-27 в datetime.date. Схема работает со строками,
    поэтому даты приводятся к ISO-строкам — и кавычки в case.yml необязательны."""
    if isinstance(node, dict):
        return {k: normalize_dates(v) for k, v in node.items()}
    if isinstance(node, list):
        return [normalize_dates(v) for v in node]
    if isinstance(node, dt.datetime):
        return node.date().isoformat()
    if isinstance(node, dt.date):
        return node.isoformat()
    return node


def parse_date(value, path: str, rep: Report, where: str):
    if not value:
        return None
    try:
        return dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        rep.err(where, f"{path}: не разбирается как дата (YYYY-MM-DD): {value!r}")
        return None


def check_evidence_log(case_dir: Path, data: dict, rep: Report, where: str) -> None:
    log = case_dir / "evidence" / "evidence-log.csv"
    if not log.is_file():
        return
    with log.open(encoding="utf-8", newline="") as fh:
        reader = csv.reader(fh)
        try:
            header = next(reader)
        except StopIteration:
            rep.err(where, "evidence-log.csv пуст, нет даже заголовка")
            return
        if [c.strip() for c in header] != EVIDENCE_COLUMNS:
            rep.err(where, "evidence-log.csv: заголовок не совпадает с docs/EVIDENCE.md; "
                           f"ожидается: {','.join(EVIDENCE_COLUMNS)}")
            return
        rows = [r for r in reader if r and any(c.strip() for c in r)]

    seen: set[str] = set()
    public_rows = 0
    for n, row in enumerate(rows, start=2):
        cell = dict(zip(EVIDENCE_COLUMNS, [c.strip() for c in row]))
        eid = cell.get("id", "")
        if not re.fullmatch(r"E-\d{2,3}[a-z]?", eid):
            rep.err(where, f"evidence-log.csv:{n}: ID «{eid}» не в формате E-NN")
        if eid in seen:
            rep.err(where, f"evidence-log.csv:{n}: повтор ID «{eid}»")
        seen.add(eid)
        if cell.get("disclosure") not in ("public", "le_only", "ngo_only", "sealed"):
            rep.err(where, f"evidence-log.csv:{n}: недопустимое disclosure «{cell.get('disclosure')}»")
        if cell.get("disclosure") == "public":
            public_rows += 1
        if cell.get("file") and not cell.get("sha256"):
            rep.err(where, f"evidence-log.csv:{n}: у файла нет sha256 (docs/EVIDENCE.md)")
        if not cell.get("captured_at"):
            rep.warn(where, f"evidence-log.csv:{n}: не указано время фиксации")
        if cell.get("source_url") and not cell.get("archive_url"):
            rep.warn(where, f"evidence-log.csv:{n}: есть исходная ссылка, но нет архивной копии")

    declared = data.get("evidence", {}).get("count")
    if isinstance(declared, int) and declared != len(rows):
        rep.warn(where, f"evidence.count={declared}, а в evidence-log.csv строк: {len(rows)}")
    if data.get("public") and public_rows == 0 and rows:
        rep.warn(where, "дело публичное, но ни одно доказательство не помечено disclosure: public")


def check_manifest(case_dir: Path, rep: Report, where: str) -> None:
    manifest = case_dir / "evidence" / "MANIFEST.sha256"
    if not manifest.is_file():
        return
    listed: dict[str, str] = {}
    for line in manifest.read_text("utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            rep.err(where, f"MANIFEST.sha256: не разбирается строка {line!r}")
            continue
        digest, rel = parts[0], parts[1].lstrip("*").strip()
        listed[rel] = digest.lower()

    for rel, digest in listed.items():
        target = case_dir / rel
        if not target.is_file():
            rep.warn(where, f"MANIFEST.sha256: файл {rel} указан, но отсутствует")
            continue
        actual = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual != digest:
            rep.err(where, f"MANIFEST.sha256: хеш {rel} не совпадает — файл изменён после фиксации")

    evidence_dir = case_dir / "evidence"
    for path in sorted(evidence_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(case_dir).as_posix()
        if path.name in ("MANIFEST.sha256", "README.md", "evidence-log.csv"):
            continue
        if rel not in listed:
            rep.warn(where, f"{rel}: файл не внесён в MANIFEST.sha256")


def check_report(case_dir: Path, data: dict, rep: Report, where: str) -> None:
    readme = case_dir / "README.md"
    if not readme.is_file():
        return
    text = readme.read_text("utf-8")

    for n in range(1, SECTION_TITLES + 1):
        if not re.search(rf"^##\s+{n}\.\s+\S", text, re.M):
            rep.err(where, f"README.md: отсутствует раздел «## {n}.» "
                           "(docs/REPORT_FORMAT.md — все 14 разделов обязательны)")

    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        rep.err(where, "README.md: нет YAML-фронтматтера с id/title/status")
    else:
        try:
            front = yaml.safe_load(m.group(1)) or {}
        except yaml.YAMLError as exc:
            rep.err(where, f"README.md: фронтматтер не разбирается: {exc}")
            front = {}
        if str(front.get("id", "")) != data.get("id"):
            rep.err(where, f"README.md: id во фронтматтере ({front.get('id')!r}) "
                           f"не совпадает с case.yml ({data.get('id')!r})")
        if front.get("status") != data.get("status"):
            rep.warn(where, f"README.md: status ({front.get('status')!r}) "
                            f"не совпадает с case.yml ({data.get('status')!r})")

    if data.get("status") == "retracted" and "ДЕЛО ОТОЗВАНО" not in text:
        rep.err(where, "статус retracted, но в README.md нет баннера «ДЕЛО ОТОЗВАНО» "
                       "(POLICY.md → «Исправления и отзыв дела»)")

    if data.get("public"):
        for word in ("виновен", "виновный", "живодёр ", "живодер "):
            if re.search(rf"\b{re.escape(word)}", text, re.I):
                rep.warn(where, f"README.md: формулировка «{word.strip()}» — "
                                "до приговора корректно «предполагаемый» (POLICY.md → «Язык отчёта»)")


def scan_red_lines(paths: list[Path], rep: Report, where: str) -> None:
    for path in paths:
        if not path.is_file():
            continue
        try:
            lines = path.read_text("utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        rel = path.relative_to(ROOT).as_posix()
        for n, line in enumerate(lines, start=1):
            if RED_LINE_ALLOW in line:
                continue
            # контрольные суммы содержат длинные цифровые серии и дают ложные срабатывания
            line = re.sub(r"\b[0-9a-f]{32,64}\b", "<hash>", line, flags=re.I)
            for pattern, level, msg in RED_LINES:
                if re.search(pattern, line, re.I):
                    hit = f"{rel}:{n}: {msg}"
                    if level == "ERR":
                        rep.err(where, hit + " — см. POLICY.md → «Красные линии»")
                    else:
                        rep.warn(where, hit)
                    break


def git_tracked_handover(case_dir: Path, rep: Report, where: str) -> None:
    handover = case_dir / "handover"
    try:
        out = subprocess.run(
            ["git", "ls-files", "--", str(handover.relative_to(ROOT))],
            cwd=ROOT, capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return
    tracked = [line for line in out.stdout.splitlines() if line.strip()]
    if tracked:
        rep.err(where, "handover/ попал под контроль версий — там установочные данные. "
                       f"Немедленно: git rm --cached {tracked[0]} и см. "
                       "POLICY.md → «Удаление персональных данных из истории git»")


def check_case(case_dir: Path, schema: dict, rep: Report, today: dt.date) -> dict | None:
    where = case_dir.relative_to(ROOT).as_posix()

    for rel in REQUIRED_FILES:
        if not (case_dir / rel).is_file():
            rep.err(where, f"отсутствует обязательный файл {rel}")

    case_file = case_dir / "case.yml"
    if not case_file.is_file():
        return None
    try:
        data = yaml.safe_load(case_file.read_text("utf-8")) or {}
    except yaml.YAMLError as exc:
        rep.err(where, f"case.yml не разбирается: {exc}")
        return None
    if not isinstance(data, dict):
        rep.err(where, "case.yml: ожидается отображение (ключ: значение)")
        return None
    data = normalize_dates(data)

    check_schema(data, schema, "", rep, where)

    expected_dir = f"{data.get('id')}-{data.get('slug')}"
    if case_dir.name != expected_dir:
        rep.err(where, f"имя папки должно быть «{expected_dir}» (id-slug)")
    if isinstance(data.get("id"), str) and case_dir.parent.name != data["id"][:4]:
        rep.err(where, f"дело должно лежать в cases/{data['id'][:4]}/")

    opened = parse_date(data.get("opened"), "opened", rep, where)
    updated = parse_date(data.get("updated"), "updated", rep, where)
    incident = parse_date(data.get("incident_date"), "incident_date", rep, where)
    if opened and updated and updated < opened:
        rep.err(where, f"updated ({updated}) раньше opened ({opened})")
    if updated and updated > today:
        rep.warn(where, f"updated ({updated}) в будущем")
    if incident and opened and incident > opened:
        rep.err(where, f"incident_date ({incident}) позже opened ({opened})")
    if incident is None and data.get("incident_precision") not in (None, "unknown"):
        rep.warn(where, "incident_date не задана, но incident_precision не «unknown»")

    for field in ("region", "city"):
        if str(data.get(field, "")).strip().lower() in ("не указано", "—", "-", "?"):
            if data.get("public"):
                rep.err(where, f"{field}: значение из шаблона не заменено, а дело публичное")
            else:
                rep.warn(where, f"{field}: значение из шаблона не заменено")

    if data.get("public") and data.get("status") == "draft":
        rep.err(where, "public: true при status: draft — черновик не публикуется")
    if data.get("public") and data.get("confidence") == "unverified":
        rep.warn(where, "публичное дело с confidence: unverified — проверьте порог публикации "
                        "(docs/REPORT_FORMAT.md §8)")

    ev = data.get("evidence") or {}
    if isinstance(ev.get("count"), int) and isinstance(ev.get("archived"), int):
        if ev["archived"] > ev["count"]:
            rep.err(where, f"evidence.archived ({ev['archived']}) больше evidence.count ({ev['count']})")
    if data.get("public") and ev.get("count") == 0:
        rep.err(where, "публичное дело без доказательств (docs/REPORT_FORMAT.md §8)")

    refs = [s.get("ref") for s in (data.get("subjects") or []) if isinstance(s, dict)]
    if len(refs) != len(set(refs)):
        rep.err(where, "повторяющиеся ref у фигурантов")
    for subject in data.get("subjects") or []:
        if not isinstance(subject, dict):
            continue
        if subject.get("disclosure") == "public" and subject.get("type") == "private_person":
            rep.warn(where, f"{subject.get('ref')}: disclosure: public для частного лица — "
                            "требуется обоснование в разделе 8 (POLICY.md → «Уровни раскрытия»)")

    for i, report in enumerate(data.get("reports") or []):
        if not isinstance(report, dict):
            continue
        submitted = parse_date(report.get("submitted"), f"reports[{i}].submitted", rep, where)
        deadline = parse_date(report.get("deadline"), f"reports[{i}].deadline", rep, where)
        if submitted and deadline and deadline < submitted:
            rep.err(where, f"reports[{i}]: deadline раньше submitted")
        if report.get("outcome") == "pending" and deadline and deadline < today:
            rep.warn(where, f"reports[{i}] «{report.get('authority')}»: срок ответа истёк "
                            f"{deadline} — пора подавать жалобу (docs/LEGAL_RU.md → «Отказ»)")
        if report.get("outcome") == "refused" and not report.get("appealed"):
            rep.warn(where, f"reports[{i}]: отказ не обжалован — отказ это стадия, а не финал")

    check_evidence_log(case_dir, data, rep, where)
    check_manifest(case_dir, rep, where)
    check_report(case_dir, data, rep, where)
    git_tracked_handover(case_dir, rep, where)
    scan_red_lines(
        [case_dir / "README.md", case_dir / "timeline.md",
         case_dir / "evidence" / "evidence-log.csv", case_dir / "evidence" / "README.md"],
        rep, where,
    )
    return data


def discover(targets: list[str]) -> list[Path]:
    if targets:
        out = []
        for t in targets:
            p = Path(t)
            p = p if p.is_absolute() else ROOT / p
            out.append(p.resolve())
        return out
    return sorted(p.parent for p in CASES.glob("*/*/case.yml"))


def main() -> int:
    ap = argparse.ArgumentParser(description="Проверка дел")
    ap.add_argument("targets", nargs="*", help="Папки дел; по умолчанию — все")
    ap.add_argument("--strict", action="store_true", help="Считать предупреждения ошибками")
    args = ap.parse_args()

    schema = json.loads(SCHEMA_PATH.read_text("utf-8"))
    rep = Report()
    today = dt.date.today()

    case_dirs = discover(args.targets)
    if not case_dirs:
        print("Дел не найдено — проверять нечего.")
        return 0

    ids: dict[str, str] = {}
    all_data: dict[str, dict] = {}
    for case_dir in case_dirs:
        if not case_dir.is_dir():
            rep.err(str(case_dir), "папка не найдена")
            continue
        data = check_case(case_dir, schema, rep, today)
        if not data:
            continue
        cid = data.get("id")
        if isinstance(cid, str):
            if cid in ids:
                rep.err(case_dir.relative_to(ROOT).as_posix(),
                        f"ID {cid} уже используется в {ids[cid]} — номера не переиспользуются")
            ids[cid] = case_dir.relative_to(ROOT).as_posix()
            all_data[cid] = data

    for cid, data in all_data.items():
        for rel in data.get("related") or []:
            if rel not in all_data:
                rep.warn(ids[cid], f"related: дело {rel} не найдено в архиве")

    for line in rep.errors:
        print(line)
    for line in rep.warnings:
        print(line)

    print()
    print(f"Проверено дел: {len(case_dirs)}. Ошибок: {len(rep.errors)}. "
          f"Предупреждений: {len(rep.warnings)}.")

    if rep.errors:
        return 1
    if args.strict and rep.warnings:
        print("--strict: предупреждения считаются ошибками.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
