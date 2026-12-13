from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction

from apps.billing.models import Fund, Period
from apps.expenses.models import (
    MAX_DOCUMENT_BYTES,
    Expense,
    ExpenseCategory,
    FundOpeningBalance,
    ReportSettings,
    validate_document_size,
)
from apps.registry.models import Building

pytestmark = pytest.mark.usefixtures("fixed_today")

D = Decimal


@pytest.fixture
def fund(make_fund):
    return make_fund()


@pytest.fixture
def category(make_category):
    return make_category()


def _expense(building, fund, category, **extra):
    base = {
        "building": building,
        "fund": fund,
        "category": category,
        "spent_on": date(2027, 5, 10),
        "amount": D("10.00"),
        "description": "Тестов разход",
    }
    return Expense(**{**base, **extra})


def test_verbose_names_bg():
    assert Expense._meta.verbose_name == "разход"
    assert ExpenseCategory._meta.verbose_name_plural == "категории разходи"
    assert FundOpeningBalance._meta.verbose_name == "начално салдо на фонд"
    assert ReportSettings._meta.verbose_name == "настройки на отчетите"


def test_expense_amount_positive_constraint(building, fund, category):
    with pytest.raises(IntegrityError), transaction.atomic():
        _expense(building, fund, category, amount=D("0.00")).save()


def test_expense_cancel_complete_constraint(building, fund, category):
    with pytest.raises(IntegrityError), transaction.atomic():
        _expense(building, fund, category, is_cancelled=True).save()


@pytest.mark.parametrize(
    ("case", "field"),
    [
        ("other_building", "fund"),
        ("future", "spent_on"),
        ("closed", "spent_on"),
        ("zero", "amount"),
    ],
)
def test_clean_table(building, fund, category, case, field):
    extra = {}
    _expense(building, fund, category).clean()
    if case == "other_building":
        other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
        extra["fund"] = Fund.objects.create(building=other, name="Чужд фонд")
    elif case == "future":
        extra["spent_on"] = date(2027, 7, 1)
    elif case == "closed":
        Period.objects.create(year=2027, month=5, is_closed=True)
    else:
        extra["amount"] = D("0.00")
    with pytest.raises(ValidationError) as caught:
        _expense(building, fund, category, **extra).clean()
    assert set(caught.value.message_dict) == {field}


def test_expense_document_validators():
    validators = Expense._meta.get_field("document_file").validators
    for validator in validators:
        validator(SimpleUploadedFile("scan.pdf", b"x"))
    with pytest.raises(ValidationError):
        for validator in validators:
            validator(SimpleUploadedFile("virus.exe", b"x"))
    validate_document_size(SimpleNamespace(size=MAX_DOCUMENT_BYTES))
    with pytest.raises(ValidationError, match="10 MB"):
        validate_document_size(SimpleNamespace(size=MAX_DOCUMENT_BYTES + 1))


def test_opening_balance_negative_ok(fund):
    balance = FundOpeningBalance(fund=fund, as_of=date(2027, 1, 1), amount=D("-25.00"))
    balance.full_clean()
    balance.save()
    assert FundOpeningBalance.objects.get().amount == D("-25.00")


def test_opening_balance_closed_period_refused(fund):
    Period.objects.create(year=2027, month=1, is_closed=True)
    with pytest.raises(ValidationError) as caught:
        FundOpeningBalance(fund=fund, as_of=date(2027, 1, 15), amount=D("1.00")).clean()
    assert set(caught.value.message_dict) == {"as_of"}


def test_opening_balance_one_per_fund(fund):
    FundOpeningBalance.objects.create(fund=fund, as_of=date(2027, 1, 1), amount=D("1.00"))
    with pytest.raises(IntegrityError), transaction.atomic():
        FundOpeningBalance.objects.create(fund=fund, as_of=date(2027, 2, 1), amount=D("2.00"))
