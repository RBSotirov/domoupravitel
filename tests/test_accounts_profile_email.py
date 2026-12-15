import pytest
from django.core import mail

from tests.conftest import OWNER_BACKEND

PROFILE = "/accounts/profile/"
PASSWORD = "Test-Parola-123!"

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def person(make_person):
    return make_person(email="old@example.com")


@pytest.fixture
def account(person, make_owner_account):
    return make_owner_account(person, username="ivan")


@pytest.fixture
def logged(client, account):
    client.force_login(account.user, backend=OWNER_BACKEND)
    return client


def change(client, email="new@example.com", password=PASSWORD):
    return client.post(PROFILE, {"form": "email", "email": email, "password": password})


def test_profile_requires_login(client):
    assert client.get(PROFILE).status_code == 302


def test_profile_shows_current_email(logged):
    assert "old@example.com" in logged.get(PROFILE).content.decode()


def test_change_email_requires_correct_password(logged, account):
    response = change(logged, password="wrong")
    assert "Грешна парола." in response.content.decode()
    account.user.refresh_from_db()
    assert account.user.email == "old@example.com"
    assert mail.outbox == []


def test_change_email_updates_user_not_person(logged, account, person):
    response = change(logged)
    assert response.status_code == 302
    account.user.refresh_from_db()
    person.refresh_from_db()
    assert account.user.email == "new@example.com"
    assert person.email == "old@example.com"


def test_email_change_notifies_old_address(logged):
    change(logged)
    assert len(mail.outbox) == 1
    sent = mail.outbox[0]
    assert sent.to == ["old@example.com"]
    assert "new@example.com" not in sent.body + sent.subject
    assert "ivan" not in sent.body
    assert "http" not in sent.body


def test_email_change_from_empty_no_notice(logged, account):
    account.user.email = ""
    account.user.save()
    change(logged)
    assert mail.outbox == []
    account.user.refresh_from_db()
    assert account.user.email == "new@example.com"


def test_same_email_rejected(logged):
    response = change(logged, email="OLD@example.com")
    assert "Това е текущият email." in response.content.decode()
    assert mail.outbox == []


def test_prefs_default_on_and_saved(logged, account):
    assert (account.email_announcements, account.email_issues, account.email_statements) == (
        True,
        True,
        True,
    )
    response = logged.post(PROFILE, {"form": "notifications", "email_issues": "on"})
    assert response.status_code == 302
    account.refresh_from_db()
    assert (account.email_announcements, account.email_issues, account.email_statements) == (
        False,
        True,
        False,
    )


def test_staff_profile_has_no_prefs_form(client, django_user_model):
    staff = django_user_model.objects.create_user("clerk", password="x", is_staff=True)
    client.force_login(staff, backend=OWNER_BACKEND)
    assert 'id="notifications"' not in client.get(PROFILE).content.decode()
    assert client.post(PROFILE, {"form": "notifications"}).status_code == 403
