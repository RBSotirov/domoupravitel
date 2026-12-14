from datetime import date, datetime
from decimal import Decimal

import pytest

from apps.billing.models import Fund, Period
from apps.expenses.models import Expense, FundOpeningBalance
from apps.expenses.services import (
    ExpenseError,
    cancel_expense,
    record_expense,
    save_opening_balance,
)
from apps.registry.models import Building

pytestmark = pytest.mark.usefixtures("fixed_today")

D = Decimal


@pytest.fixture
def fund(make_fund):
    return make_fund()


def _new(fund, category, **extra):
    base = {
        "building": fund.building,
        "fund": fund,
        "category": category,
        "spent_on": date(2027, 5, 10),
        "amount": D("10.00"),
        "description": "Тестов разход",
    }
    return Expense(**{**base, **extra})


def test_record_expense_sets_created_by(fund, make_category, django_user_model):
    user = django_user_model.objects.create_user("clerk", password="x")
    result = record_expense(_new(fund, make_category()), user=user)
    assert result.expense.created_by == user
    assert Expense.objects.count() == 1


def test_record_closed_period_refused(fund, make_category):
    Period.objects.create(year=2027, month=5, is_closed=True)
    with pytest.raises(ExpenseError, match="затворен"):
        record_expense(_new(fund, make_category()), user=None)
    assert Expense.objects.count() == 0


def test_record_other_building_refused(building, fund, make_category):
    other = Building.objects.create(name="Друг блок", address="ул. Друга 2")
    foreign = Fund.objects.create(building=other, name="Чужд фонд")
    with pytest.raises(ExpenseError, match="друга сграда"):
        record_expense(_new(foreign, make_category(), building=building), user=None)
    assert Expense.objects.count() == 0


@pytest.mark.parametrize(
    ("opening", "amount", "warns"),
    [
        (D("100.00"), D("100.00"), False),  # 100.00 - 100.00 = 0.00, not negative
        (D("100.00"), D("100.01"), True),  # 100.00 - 100.01 = -0.01
        (None, D("5.00"), True),  # 0.00 - 5.00 = -5.00
        (D("200.00"), D("5.00"), False),  # 200.00 - 5.00 = 195.00
    ],
)
def test_negative_fund_warning_table(fund, make_category, opening, amount, warns):
    if opening is not None:
        FundOpeningBalance.objects.create(fund=fund, as_of=date(2027, 1, 1), amount=opening)
    result = record_expense(_new(fund, make_category(), amount=amount), user=None)
    assert bool(result.warnings) is warns
    assert Expense.objects.count() == 1
    if warns:
        assert "отрицателно салдо" in result.warnings[0]


@pytest.mark.parametrize("reason", ["", "   ", "x" * 301])
def test_cancel_expense_requires_reason(make_expense, fund, reason):
    expense = make_expense(fund, D("10.00"), date(2027, 5, 10))
    with pytest.raises(ExpenseError):
        cancel_expense(expense, user=None, reason=reason)
    assert not Expense.objects.get().is_cancelled


def test_cancel_expense_sets_fields_keeps_amount(make_expense, fund, set_now, django_user_model):
    user = django_user_model.objects.create_user("clerk", password="x")
    expense = make_expense(fund, D("10.00"), date(2027, 5, 10))
    moment = set_now(datetime(2027, 6, 1, 9, 0))
    cancel_expense(expense, user=user, reason=" грешка ")
    expense.refresh_from_db()
    assert expense.is_cancelled
    assert (expense.cancelled_by, expense.cancelled_at, expense.cancel_reason) == (
        user,
        moment,
        "грешка",
    )
    assert expense.amount == D("10.00")


def test_cancel_expense_twice_refused(make_expense, fund):
    expense = make_expense(fund, D("10.00"), date(2027, 5, 10))
    cancel_expense(expense, user=None, reason="грешка")
    with pytest.raises(ExpenseError, match="вече е анулиран"):
        cancel_expense(expense, user=None, reason="пак")


def test_cancel_expense_closed_period_refused(make_expense, fund):
    expense = make_expense(fund, D("10.00"), date(2027, 5, 10))
    Period.objects.filter(year=2027, month=5).update(is_closed=True)
    with pytest.raises(ExpenseError, match="затворен"):
        cancel_expense(expense, user=None, reason="грешка")
    assert not Expense.objects.get().is_cancelled


@pytest.mark.parametrize(
    ("new_as_of", "previous"),
    [
        (date(2027, 1, 15), None),  # the new date is in a closed period
        (date(2027, 2, 1), date(2027, 1, 15)),  # the stored date is in a closed period
    ],
)
def test_save_opening_balance_closed(fund, new_as_of, previous):
    Period.objects.create(year=2027, month=1, is_closed=True)
    obj = FundOpeningBalance(fund=fund, as_of=new_as_of, amount=D("5.00"))
    with pytest.raises(ExpenseError, match="затворен"):
        save_opening_balance(obj, previous_as_of=previous)
    assert FundOpeningBalance.objects.count() == 0


def test_save_opening_balance_ok(fund):
    obj = FundOpeningBalance(fund=fund, as_of=date(2027, 2, 1), amount=D("5.00"))
    save_opening_balance(obj, previous_as_of=None)
    assert FundOpeningBalance.objects.get().amount == D("5.00")
