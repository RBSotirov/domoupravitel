import pytest
from django.urls import reverse
from django_otp.oath import totp
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

BACKEND = "apps.accounts.backends.UsernameOrEmailBackend"


@pytest.fixture
def staff(django_user_model):
    return django_user_model.objects.create_user("boss", password="x", is_staff=True)


def current_code(device):
    value = totp(device.bin_key, device.step, device.t0, device.digits, device.drift)
    return f"{value:0{device.digits}d}"


def test_owner_gets_403_on_admin_paths(client, django_user_model):
    user = django_user_model.objects.create_user("plain", password="x")
    client.force_login(user, backend=BACKEND)
    assert client.get("/admin/").status_code == 403
    assert client.get(reverse("admin:registry_person_changelist")).status_code == 403


def test_anonymous_admin_redirects_to_shared_login(client, db):
    response = client.get("/admin/")
    assert response.status_code == 302 and "/admin/login/" in response.url
    follow = client.get(response.url)
    assert follow.status_code == 302 and follow.url.startswith("/accounts/login/")


def test_admin_login_redirects_and_keeps_safe_next(client, db):
    response = client.get("/admin/login/?next=/admin/registry/")
    assert response.url == "/accounts/login/?next=%2Fadmin%2Fregistry%2F"


def test_admin_login_drops_unsafe_next(client, db):
    response = client.get("/admin/login/?next=https://evil.example/")
    assert response.url == "/accounts/login/"


def test_staff_without_device_redirected_to_setup(client, staff):
    client.force_login(staff, backend=BACKEND)
    response = client.get("/admin/")
    assert response.status_code == 302
    assert response.url.startswith("/accounts/2fa/setup/?next=")


def test_staff_with_device_unverified_redirected_to_verify(client, staff):
    TOTPDevice.objects.create(user=staff, name="default", confirmed=True)
    client.force_login(staff, backend=BACKEND)
    response = client.get("/admin/")
    assert response.url.startswith("/accounts/2fa/verify/?next=")


def test_verified_staff_reaches_admin(admin_client):
    assert admin_client.get("/admin/").status_code == 200


def test_setup_confirms_device_and_shows_10_backup_codes_once(client, staff):
    client.force_login(staff, backend=BACKEND)
    page = client.get("/accounts/2fa/setup/")
    assert page.status_code == 200 and "<svg" in page.content.decode()
    device = TOTPDevice.objects.get(user=staff)
    assert device.confirmed is False
    response = client.post("/accounts/2fa/setup/", {"token": current_code(device)})
    assert response.status_code == 200
    device.refresh_from_db()
    assert device.confirmed is True
    assert StaticToken.objects.filter(device__user=staff).count() == 10
    code = StaticToken.objects.filter(device__user=staff).first().token
    assert code in response.content.decode()
    assert client.get("/admin/").status_code == 200
    assert code not in client.get("/accounts/2fa/setup/").content.decode()


def test_setup_refused_when_device_exists_and_not_verified(client, staff):
    TOTPDevice.objects.create(user=staff, name="default", confirmed=True)
    client.force_login(staff, backend=BACKEND)
    response = client.get("/accounts/2fa/setup/")
    assert response.status_code == 302 and response.url.startswith("/accounts/2fa/verify/")
    assert TOTPDevice.objects.filter(user=staff).count() == 1


def test_verify_with_wrong_token_stays_blocked(client, staff):
    TOTPDevice.objects.create(user=staff, name="default", confirmed=True)
    client.force_login(staff, backend=BACKEND)
    response = client.post("/accounts/2fa/verify/", {"token": "000000"})
    assert response.status_code == 200
    assert client.get("/admin/").status_code == 302


def test_verify_with_valid_token_opens_admin(client, staff):
    device = TOTPDevice.objects.create(user=staff, name="default", confirmed=True)
    client.force_login(staff, backend=BACKEND)
    response = client.post("/accounts/2fa/verify/?next=/admin/", {"token": current_code(device)})
    assert response.status_code == 302 and response.url == "/admin/"
    assert client.get("/admin/").status_code == 200


def test_backup_code_works_once(client, staff, django_user_model):
    TOTPDevice.objects.create(user=staff, name="default", confirmed=True)
    static = StaticDevice.objects.create(user=staff, name="backup")
    StaticToken.objects.create(device=static, token="abcd1234")
    client.force_login(staff, backend=BACKEND)
    assert client.post("/accounts/2fa/verify/", {"token": "abcd1234"}).status_code == 302
    assert client.get("/admin/").status_code == 200
    client.logout()
    client.force_login(staff, backend=BACKEND)
    assert client.post("/accounts/2fa/verify/", {"token": "abcd1234"}).status_code == 200


def test_otp_pages_404_for_non_staff(client, django_user_model):
    user = django_user_model.objects.create_user("plain", password="x")
    client.force_login(user, backend=BACKEND)
    assert client.get("/accounts/2fa/setup/").status_code == 404
    assert client.get("/accounts/2fa/verify/").status_code == 404


def test_staff_owner_sees_owner_views(
    client, staff, make_person, make_owner_account, make_unit, own, fixed_today
):
    person = make_person()
    account = make_owner_account(person)
    account.user.is_staff = True
    account.user.save()
    unit = make_unit()
    own(unit, person)
    client.force_login(account.user, backend=BACKEND)
    assert client.get(reverse("accounts:owner_unit", args=[unit.pk])).status_code == 200
