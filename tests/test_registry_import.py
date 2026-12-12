from decimal import Decimal

import pytest

from apps.registry.importers import import_units
from apps.registry.models import Entrance, Unit

HEADER = "entrance,number,floor,kind,area_m2,ideal_share_pct,residents_count\n"


def run(building, text, dry_run=False):
    data = text if isinstance(text, bytes) else text.encode("utf-8")
    return import_units(building, data, dry_run=dry_run)


def errors_of(result):
    return {(e.line, e.field) for e in result.errors}


def test_import_comma_delimiter(building, entrance):
    result = run(building, HEADER + "А,1,2,apartment,50.5,1.25,3\n")
    assert result.ok and result.created == 1
    unit = Unit.objects.get()
    assert (unit.floor, unit.residents_count) == (2, 3)


def test_import_semicolon_delimiter(building, entrance):
    result = run(building, HEADER.replace(",", ";") + "А;1;2;apartment;50,5;1,25;3\n")
    assert result.ok
    assert Unit.objects.get().area_m2 == Decimal("50.50")


def test_import_utf8_bom(building, entrance):
    result = run(building, b"\xef\xbb\xbf" + (HEADER + "А,1,2,apartment,50,1,0\n").encode())
    assert result.ok


def test_import_decimal_comma(building, entrance):
    result = run(building, HEADER.replace(",", ";") + "А;1;2;apartment;63,45;1,2500;1\n")
    assert result.ok
    unit = Unit.objects.get()
    assert isinstance(unit.area_m2, Decimal)
    assert (unit.area_m2, unit.ideal_share_pct) == (Decimal("63.45"), Decimal("1.2500"))


def test_import_kind_bulgarian_label(building, entrance):
    assert run(building, HEADER + "А,1,0,гараж,18,0.3,0\n").ok
    assert Unit.objects.get().kind == Unit.Kind.GARAGE


def test_import_upsert_updates_existing(building, entrance, make_unit):
    make_unit(number="1", floor=1)
    result = run(building, HEADER + "А,1,5,apartment,50,1,0\nА,2,5,apartment,50,1,0\n")
    assert (result.created, result.updated, result.unchanged) == (1, 1, 0)
    assert Unit.objects.get(number="1").floor == 5
    again = run(building, HEADER + "А,1,5,apartment,50,1,0\n")
    assert (again.created, again.updated, again.unchanged) == (0, 0, 1)


def test_import_creates_missing_entrance(building, entrance):
    result = run(building, HEADER + "Б,1,1,apartment,50,1,0\n")
    assert result.entrances_created == ["Б"]
    assert Entrance.objects.filter(building=building).count() == 2


def test_import_does_not_touch_absent_units(building, entrance, make_unit):
    make_unit(number="9")
    run(building, HEADER + "А,1,1,apartment,50,1,0\n")
    assert Unit.objects.filter(number="9", is_active=True).exists()


def test_import_keeps_is_active_and_note(building, entrance, make_unit):
    make_unit(number="1", is_active=False, note="важно")
    result = run(building, HEADER + "А,1,7,apartment,50,1,0\n")
    unit = Unit.objects.get()
    assert (unit.is_active, unit.note, unit.floor) == (False, "важно", 7)
    assert result.inactive_touched == [str(unit)]


def test_import_blank_entrance_single_entrance(building, entrance):
    assert run(building, HEADER + ",1,1,apartment,50,1,0\n").ok
    assert Unit.objects.get().entrance == entrance


def test_import_entrance_column_optional(building, entrance):
    text = "number,floor,kind,area_m2,ideal_share_pct,residents_count\n1,1,apartment,50,1,0\n"
    assert run(building, text).ok


@pytest.mark.parametrize("extra", [0, 2])
def test_import_blank_entrance_multi_entrance_errors(building, extra):
    for i in range(extra):
        Entrance.objects.create(building=building, name=f"В{i}")
    result = run(building, HEADER + ",1,1,apartment,50,1,0\n")
    assert errors_of(result) == {(2, "entrance")}


def test_import_bad_row_writes_nothing(building, entrance):
    result = run(building, HEADER + "Нов,1,1,apartment,50,1,0\nНов,2,x,apartment,50,1,0\n")
    assert not result.ok
    assert Unit.objects.count() == 0
    assert Entrance.objects.count() == 1


def test_import_errors_report_line_and_field(building, entrance):
    text = HEADER + "А,1,x,boat,0,101,-1\n"
    result = run(building, text)
    assert errors_of(result) == {
        (2, "floor"),
        (2, "kind"),
        (2, "area_m2"),
        (2, "ideal_share_pct"),
        (2, "residents_count"),
    }


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "1e2", "63,455"])
def test_import_rejects_nan_and_extra_decimals(building, entrance, bad):
    result = run(building, HEADER.replace(",", ";") + f"А;1;1;apartment;{bad};1;0\n")
    assert errors_of(result) == {(2, "area_m2")}
    assert Unit.objects.count() == 0


def test_import_duplicate_row_in_file(building, entrance):
    result = run(building, HEADER + "А,1,1,apartment,50,1,0\nА,1,1,apartment,50,1,0\n")
    assert errors_of(result) == {(3, "number")}
    assert "2" in result.errors[0].message


def test_import_unknown_column(building, entrance):
    result = run(building, HEADER.strip() + ",colour\nА,1,1,apartment,50,1,0,red\n")
    assert errors_of(result) == {(1, "colour")}


def test_import_missing_required_column(building, entrance):
    result = run(building, "number,floor\n1,1\n")
    assert (1, "kind") in errors_of(result)


def test_import_non_utf8(building, entrance):
    result = run(building, "А".encode("cp1251"))
    assert errors_of(result) == {(0, None)}


def test_import_wrong_column_count_row(building, entrance):
    result = run(building, HEADER + "А,1,1,apartment,63,45,1,0\n")
    assert errors_of(result) == {(2, None)}
    assert "Очаквани 7 колони, намерени 8" in result.errors[0].message


def test_import_trailing_empty_columns_ignored(building, entrance):
    text = HEADER.strip().replace(",", ";") + ";;\nА;1;1;apartment;50;1;0;;\n\n;;;;;;;;\n"
    result = run(building, text)
    assert result.ok and result.created == 1


def test_import_entrance_name_too_long(building, entrance):
    result = run(building, HEADER + f"{'А' * 51},1,1,apartment,50,1,0\n")
    assert errors_of(result) == {(2, "entrance")}


def test_import_no_data_rows(building, entrance):
    assert errors_of(run(building, HEADER)) == {(0, None)}


def test_import_dry_run_writes_nothing_and_reports_total(building, entrance):
    result = run(building, HEADER + "А,1,1,apartment,50,100,0\n", dry_run=True)
    assert result.ok and result.created == 1
    assert result.share_report.total == Decimal("100.0000") and result.share_report.ok
    assert Unit.objects.count() == 0


def test_import_default_entrance_changed_before_write(building, entrance, monkeypatch):
    from apps.registry import importers

    real_parse = importers._parse_rows

    def parse_then_rename(*args):
        parsed = real_parse(*args)
        Entrance.objects.filter(pk=entrance.pk).update(name="Преименуван")
        return parsed

    monkeypatch.setattr(importers, "_parse_rows", parse_then_rename)
    result = run(building, HEADER.replace("entrance,", "") + "1,2,apartment,50,1,0\n")
    assert [e.message for e in result.errors] == [importers._RACE_MESSAGE]
    assert not Unit.objects.exists()
    assert Entrance.objects.filter(building=building).count() == 1
