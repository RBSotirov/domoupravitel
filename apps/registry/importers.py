import csv
import io
import re
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import DatabaseError, transaction

from .models import Building, Entrance, Unit
from .reports import IdealShareReport, ideal_share_report

COLUMNS_REQUIRED = ("number", "floor", "kind", "area_m2", "ideal_share_pct", "residents_count")
COLUMNS_OPTIONAL = ("entrance",)
MAX_IMPORT_BYTES = 1_000_000

_UNIT_FIELDS = ("floor", "kind", "area_m2", "ideal_share_pct", "residents_count")
_NUMBER_RE = re.compile(r"[0-9]+(\.[0-9]+)?", re.ASCII)
_INT_RE = re.compile(r"-?[0-9]+", re.ASCII)
_RACE_MESSAGE = "Регистърът се промени по време на импорта, опитайте отново."


class _RaceError(DatabaseError):
    pass


@dataclass(frozen=True)
class RowError:
    line: int  # physical line in the file (header = 1); 0 = the whole file
    field: str | None
    message: str


@dataclass
class ImportResult:
    dry_run: bool
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    entrances_created: list[str] = field(default_factory=list)
    inactive_touched: list[str] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)
    share_report: IdealShareReport | None = None

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass(frozen=True)
class _Row:
    line: int
    entrance: str
    number: str
    values: dict
    defaulted: bool = False


def _parse_int(raw: str, low: int, high: int) -> int | None:
    if not _INT_RE.fullmatch(raw):
        return None
    value = int(raw)
    return value if low <= value <= high else None


def _parse_decimal(raw: str, places: int) -> tuple[Decimal | None, str | None]:
    text = raw.replace(",", ".")
    if not _NUMBER_RE.fullmatch(text):
        return None, "Очаква се число (например 63,45), без знак, интервали и степени."
    if "." in text and len(text.split(".")[1]) > places:
        return None, f"Най-много {places} знака след запетаята."
    return Decimal(text), None


def _kind_lookup() -> dict[str, str]:
    lookup = {}
    for key, label in Unit.Kind.choices:
        lookup[key.lower()] = key
        lookup[str(label).lower()] = key
    return lookup


def _parse_header(header: list[str]) -> tuple[list[str], list[RowError]]:
    names = [cell.strip().lower() for cell in header]
    errors = []
    seen = set()
    for name in names:
        if not name:
            continue
        if name in seen:
            errors.append(RowError(1, name, "Колоната се повтаря."))
        elif name not in COLUMNS_REQUIRED and name not in COLUMNS_OPTIONAL:
            errors.append(RowError(1, name, "Непозната колона."))
        seen.add(name)
    for name in COLUMNS_REQUIRED:
        if name not in seen:
            errors.append(RowError(1, name, "Липсва задължителна колона."))
    return names, errors


def _parse_rows(
    reader, names: list[str], default_entrance: str | None, entrance_count: int
) -> tuple[list[_Row], list[RowError]]:
    kinds = _kind_lookup()
    allowed_kinds = ", ".join(f"{key} ({label})" for key, label in Unit.Kind.choices)
    rows: list[_Row] = []
    errors: list[RowError] = []
    seen: dict[tuple[str, str], int] = {}
    for cells in reader:
        line = reader.line_num
        if not any(cell.strip() for cell in cells):
            continue
        if len(cells) != len(names):
            errors.append(
                RowError(line, None, f"Очаквани {len(names)} колони, намерени {len(cells)}.")
            )
            continue
        data = {}
        stray = False
        for name, cell in zip(names, cells, strict=True):
            if name:
                data[name] = cell.strip()
            elif cell.strip():
                stray = True
        if stray:
            errors.append(RowError(line, None, "Данни в колона без име."))
            continue
        row_errors: list[RowError] = []

        def bad(column: str, message: str, line=line, row_errors=row_errors) -> None:
            row_errors.append(RowError(line, column, message))

        entrance = data.get("entrance", "")
        defaulted = False
        if not entrance:
            if default_entrance is not None:
                entrance = default_entrance
                defaulted = True
            else:
                bad("entrance", f"Посочете вход (сградата има {entrance_count} входа).")
        elif len(entrance) > Entrance._meta.get_field("name").max_length:
            bad("entrance", "Името на входа е над 50 знака.")
        number = data["number"]
        if not number:
            bad("number", "Номерът е задължителен.")
        elif len(number) > Unit._meta.get_field("number").max_length:
            bad("number", "Номерът е над 20 знака.")
        floor = _parse_int(data["floor"], -32768, 32767)
        if floor is None:
            bad("floor", "Очаква се цяло число (0 = партер, отрицателно = сутерен).")
        kind = kinds.get(data["kind"].lower())
        if kind is None:
            bad("kind", f"Непознат вид. Позволени: {allowed_kinds}.")
        area, message = _parse_decimal(data["area_m2"], 2)
        if message:
            bad("area_m2", message)
        elif not Decimal("0") < area < Decimal("1000000"):
            bad("area_m2", "Площта трябва да е над 0 и под 1 000 000.")
        share, message = _parse_decimal(data["ideal_share_pct"], 4)
        if message:
            bad("ideal_share_pct", message)
        elif share > Decimal("100"):
            bad("ideal_share_pct", "Идеалните части трябва да са между 0 и 100.")
        if data["residents_count"]:
            residents = _parse_int(data["residents_count"], 0, 32767)
            if residents is None:
                bad("residents_count", "Очаква се цяло число между 0 и 32767.")
        else:
            residents = 0
        if not row_errors:
            key = (entrance, number)
            if key in seen:
                bad("number", f"Повтаря ред {seen[key]}.")
            else:
                seen[key] = line
        errors.extend(row_errors)
        if not row_errors:
            rows.append(
                _Row(
                    line,
                    entrance,
                    number,
                    {
                        "floor": floor,
                        "kind": kind,
                        "area_m2": area,
                        "ideal_share_pct": share,
                        "residents_count": residents,
                    },
                    defaulted,
                )
            )
    return rows, errors


def _write(
    building: Building,
    rows: list[_Row],
    result: ImportResult,
    default_entrance: str | None,
) -> None:
    # Lock the entrances so the default resolved during validation cannot change underneath us.
    entrances = {
        e.name: e for e in Entrance.objects.select_for_update().filter(building=building)
    }
    if any(row.defaulted for row in rows) and set(entrances) != {default_entrance}:
        raise _RaceError
    for name in dict.fromkeys(row.entrance for row in rows):
        if name not in entrances:
            entrances[name], created = Entrance.objects.get_or_create(building=building, name=name)
            if created:
                result.entrances_created.append(name)
    existing = {
        (unit.entrance_id, unit.number): unit
        for unit in Unit.objects.filter(entrance__building=building)
    }
    for row in rows:
        entrance = entrances[row.entrance]
        unit = existing.get((entrance.pk, row.number))
        if unit is None:
            Unit.objects.create(entrance=entrance, number=row.number, **row.values)
            result.created += 1
        elif all(getattr(unit, name) == row.values[name] for name in _UNIT_FIELDS):
            result.unchanged += 1
        else:
            for name in _UNIT_FIELDS:
                setattr(unit, name, row.values[name])
            unit.save(update_fields=list(_UNIT_FIELDS))
            result.updated += 1
            if not unit.is_active:
                result.inactive_touched.append(str(unit))
    result.share_report = ideal_share_report(building)


def import_units(building: Building, data: bytes, *, dry_run: bool) -> ImportResult:
    result = ImportResult(dry_run=dry_run)
    if len(data) > MAX_IMPORT_BYTES:
        result.errors.append(RowError(0, None, "Файлът е по-голям от 1 MB."))
        return result
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        result.errors.append(RowError(0, None, "Файлът не е UTF-8."))
        return result

    first_line = text.split("\n", 1)[0]
    delimiter = ";" if ";" in first_line else ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    header = next(reader, None)
    if header is None:
        result.errors.append(RowError(0, None, "Няма редове с обекти."))
        return result
    names, header_errors = _parse_header(header)
    if header_errors:
        result.errors.extend(header_errors)
        return result

    entrance_names = list(Entrance.objects.filter(building=building).values_list("name", flat=True))
    default_entrance = entrance_names[0] if len(entrance_names) == 1 else None
    rows, row_errors = _parse_rows(reader, names, default_entrance, len(entrance_names))
    result.errors.extend(row_errors)
    if not rows and not result.errors:
        result.errors.append(RowError(0, None, "Няма редове с обекти."))
    if result.errors:
        return result

    try:
        with transaction.atomic():
            _write(building, rows, result, default_entrance)
            if dry_run:
                transaction.set_rollback(True)
    except DatabaseError:
        result = ImportResult(dry_run=dry_run)
        result.errors.append(RowError(0, None, _RACE_MESSAGE))
    return result
