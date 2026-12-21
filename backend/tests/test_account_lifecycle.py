"""Account lifecycle: password reset, password change, email verification, delete.

Every flow is exercised through the real HTTP API. Outgoing mail is captured
instead of sent, so the tests also prove what the link in the email contains.
"""

import json
import uuid

import pytest
from fastapi.testclient import TestClient

import main
from services import email_service
from services.task_repository import (
    initialize_database,
    create_task,
    get_user_by_id,
    get_user_by_email,
    get_password_reset_token,
    list_user_tasks,
)
from services.auth_service import hash_account_token

client = TestClient(main.app)

initialize_database()


@pytest.fixture(autouse=True)
def _db():
    initialize_database()
    yield


def _register(password="ValidPassword123!"):
    """Registers a fresh account and returns (user, token, headers, password)."""
    email = f"lifecycle_{uuid.uuid4().hex[:10]}@example.com"
    response = client.post(
        "/auth/register",
        json={"name": "Lifecycle Tester", "email": email, "password": password},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    headers = {"Authorization": f"Bearer {body['token']}"}
    return body["user"], body["token"], headers, password


@pytest.fixture
def captured_mail(monkeypatch):
    """Captures account emails instead of sending them."""
    sent = []
    monkeypatch.setattr(
        email_service,
        "send_password_reset_email",
        lambda to, name, url, minutes: sent.append({"kind": "reset", "to": to, "url": url}) or True,
    )
    monkeypatch.setattr(
        email_service,
        "send_verification_email",
        lambda to, name, url, hours: sent.append({"kind": "verify", "to": to, "url": url}) or True,
    )
    return sent


def _token_from_url(url: str) -> str:
    return url.split("token=", 1)[1]


def _mails_of_kind(captured, kind):
    return [mail for mail in captured if mail["kind"] == kind]


# --------------------------------------------------------------------------
# Password reset
# --------------------------------------------------------------------------
def test_forgot_password_is_generic_for_unknown_email(captured_mail):
    response = client.post("/auth/forgot-password", json={"email": "ghost@example.com"})
    assert response.status_code == 200
    assert "If an account with that email exists" in response.json()["message"]
    assert captured_mail == []


def test_forgot_password_sends_link_for_known_email(captured_mail):
    user, _, _, _ = _register()
    response = client.post("/auth/forgot-password", json={"email": user["email"]})
    assert response.status_code == 200
    resets = _mails_of_kind(captured_mail, "reset")
    assert len(resets) == 1
    assert resets[0]["to"] == user["email"]
    assert "/reset-password?token=" in resets[0]["url"]

    stored = get_password_reset_token(hash_account_token(_token_from_url(resets[0]["url"])))
    assert stored is not None
    assert stored["user_id"] == user["id"]


def test_reset_password_full_flow(captured_mail):
    user, _, _, old_password = _register()
    client.post("/auth/forgot-password", json={"email": user["email"]})
    token = _token_from_url(_mails_of_kind(captured_mail, "reset")[0]["url"])

    response = client.post(
        "/auth/reset-password", json={"token": token, "new_password": "BrandNewPass456!"}
    )
    assert response.status_code == 200

    old_login = client.post(
        "/auth/login", json={"email": user["email"], "password": old_password}
    )
    assert old_login.status_code == 401

    new_login = client.post(
        "/auth/login", json={"email": user["email"], "password": "BrandNewPass456!"}
    )
    assert new_login.status_code == 200


def test_reset_token_is_single_use(captured_mail):
    user, _, _, _ = _register()
    client.post("/auth/forgot-password", json={"email": user["email"]})
    token = _token_from_url(_mails_of_kind(captured_mail, "reset")[0]["url"])

    first = client.post(
        "/auth/reset-password", json={"token": token, "new_password": "FirstNewPass123!"}
    )
    assert first.status_code == 200

    second = client.post(
        "/auth/reset-password", json={"token": token, "new_password": "SecondNewPass123!"}
    )
    assert second.status_code == 400
    assert "invalid or has expired" in second.json()["detail"]


def test_reset_token_expires_after_thirty_minutes(captured_mail):
    user, _, _, _ = _register()
    client.post("/auth/forgot-password", json={"email": user["email"]})
    token = _token_from_url(_mails_of_kind(captured_mail, "reset")[0]["url"])

    # Simulate the clock moving past the token's lifetime.
    from services.task_repository import _get_connection

    stored = get_password_reset_token(hash_account_token(token))
    with _get_connection() as conn:
        conn.execute(
            "UPDATE password_reset_tokens SET expires_at = ? WHERE id = ?",
            ("2020-01-01T00:00:00+00:00", stored["id"]),
        )
        conn.commit()

    response = client.post(
        "/auth/reset-password", json={"token": token, "new_password": "TooLatePass123!"}
    )
    assert response.status_code == 400
    assert "invalid or has expired" in response.json()["detail"]


def test_reset_password_rejects_unknown_and_weak_values(captured_mail):
    user, _, _, _ = _register()

    unknown = client.post(
        "/auth/reset-password", json={"token": "not-a-real-token", "new_password": "SomePass123!"}
    )
    assert unknown.status_code == 400

    client.post("/auth/forgot-password", json={"email": user["email"]})
    token = _token_from_url(_mails_of_kind(captured_mail, "reset")[0]["url"])
    weak = client.post("/auth/reset-password", json={"token": token, "new_password": "short"})
    assert weak.status_code == 400
    assert "8 characters" in weak.json()["detail"]


# --------------------------------------------------------------------------
# Change password (signed in)
# --------------------------------------------------------------------------
def test_change_password_requires_the_current_password():
    user, _, headers, password = _register()
    response = client.post(
        "/auth/change-password",
        json={"current_password": "WrongPassword1!", "new_password": "AnotherPass123!"},
        headers=headers,
    )
    assert response.status_code == 400
    assert "current password is incorrect" in response.json()["detail"].lower()

    # The original password still works.
    assert client.post(
        "/auth/login", json={"email": user["email"], "password": password}
    ).status_code == 200


def test_change_password_updates_login_credentials():
    user, _, headers, old_password = _register()
    response = client.post(
        "/auth/change-password",
        json={"current_password": old_password, "new_password": "ChangedPass789!"},
        headers=headers,
    )
    assert response.status_code == 200

    assert client.post(
        "/auth/login", json={"email": user["email"], "password": old_password}
    ).status_code == 401
    assert client.post(
        "/auth/login", json={"email": user["email"], "password": "ChangedPass789!"}
    ).status_code == 200


def test_change_password_rejects_reuse_and_weak_password():
    _, _, headers, password = _register()
    same = client.post(
        "/auth/change-password",
        json={"current_password": password, "new_password": password},
        headers=headers,
    )
    assert same.status_code == 400

    weak = client.post(
        "/auth/change-password",
        json={"current_password": password, "new_password": "123"},
        headers=headers,
    )
    assert weak.status_code == 400


def test_change_password_requires_authentication():
    response = client.post(
        "/auth/change-password",
        json={"current_password": "x", "new_password": "SomeValidPass123!"},
    )
    assert response.status_code in (401, 403)


# --------------------------------------------------------------------------
# Email verification (non-blocking)
# --------------------------------------------------------------------------
def test_register_starts_unverified_but_usable(captured_mail):
    user, token, headers, password = _register()
    assert user["email_verified"] is False
    verifications = _mails_of_kind(captured_mail, "verify")
    assert len(verifications) == 1
    assert "/verify-email?token=" in verifications[0]["url"]

    # Non-blocking: an unverified account can still sign in and use the API.
    login = client.post("/auth/login", json={"email": user["email"], "password": password})
    assert login.status_code == 200
    assert login.json()["user"]["email_verified"] is False
    assert client.get("/auth/me", headers=headers).status_code == 200


def test_verify_email_marks_the_account_verified(captured_mail):
    user, _, headers, _ = _register()
    token = _token_from_url(_mails_of_kind(captured_mail, "verify")[0]["url"])

    response = client.post("/auth/verify-email", json={"token": token})
    assert response.status_code == 200
    assert response.json()["user"]["email_verified"] is True

    me = client.get("/auth/me", headers=headers).json()["user"]
    assert me["email_verified"] is True

    # Single use.
    again = client.post("/auth/verify-email", json={"token": token})
    assert again.status_code == 400


def test_verify_email_rejects_bad_token():
    response = client.post("/auth/verify-email", json={"token": "nope"})
    assert response.status_code == 400
    assert "invalid or has expired" in response.json()["detail"]


def test_resend_verification(captured_mail):
    user, _, headers, _ = _register()
    assert len(_mails_of_kind(captured_mail, "verify")) == 1

    resend = client.post("/auth/resend-verification", headers=headers)
    assert resend.status_code == 200
    assert resend.json()["email_sent"] is True
    verifications = _mails_of_kind(captured_mail, "verify")
    assert len(verifications) == 2

    # Verify, then a resend says it is already done and sends nothing.
    client.post("/auth/verify-email", json={"token": _token_from_url(verifications[1]["url"])})
    after = client.post("/auth/resend-verification", headers=headers)
    assert after.json()["email_verified"] is True
    assert after.json()["email_sent"] is False
    assert len(_mails_of_kind(captured_mail, "verify")) == 2


# --------------------------------------------------------------------------
# Account deletion
# --------------------------------------------------------------------------
def test_delete_account_requires_the_password():
    user, _, headers, _ = _register()
    response = client.post(
        "/auth/account/delete", json={"password": "WrongPassword1!"}, headers=headers
    )
    assert response.status_code == 400
    assert get_user_by_id(user["id"]) is not None


def test_delete_account_removes_user_data_and_files():
    user, token, headers, password = _register()

    # One lecture owned only by this account, with a generated study pack.
    video_id = f"deltest{uuid.uuid4().hex[:6]}"
    json_path = main.OUTPUT_DIR / f"{video_id}.json"
    pdf_path = main.OUTPUT_DIR / f"{video_id}.pdf"
    json_path.write_text(json.dumps({"video_id": video_id, "title": "Delete me"}), encoding="utf-8")
    pdf_path.write_bytes(b"%PDF-1.4 test")
    task_id = str(uuid.uuid4())
    create_task(task_id, status="completed", url=f"https://youtu.be/{video_id}", user_id=user["id"], video_id=video_id)

    response = client.post("/auth/account/delete", json={"password": password}, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["deleted_lectures"] == 1
    assert body["deleted_files"] == 2

    assert get_user_by_id(user["id"]) is None
    assert get_user_by_email(user["email"]) is None
    assert list_user_tasks(user["id"]) == []
    assert not json_path.exists()
    assert not pdf_path.exists()

    # The old token no longer authenticates.
    assert client.get("/auth/me", headers=headers).status_code == 401
    assert client.post(
        "/auth/login", json={"email": user["email"], "password": password}
    ).status_code == 401


def test_delete_account_keeps_study_packs_other_accounts_use():
    """A lecture shared with another account survives that account's deletion."""
    from services.auth_service import ensure_demo_user

    demo = ensure_demo_user()
    user, _, headers, password = _register()

    video_id = f"shared{uuid.uuid4().hex[:6]}"
    json_path = main.OUTPUT_DIR / f"{video_id}.json"
    json_path.write_text(json.dumps({"video_id": video_id, "title": "Shared"}), encoding="utf-8")

    demo_task = str(uuid.uuid4())
    user_task = str(uuid.uuid4())
    create_task(demo_task, status="completed", url=f"https://youtu.be/{video_id}", user_id=demo["id"], video_id=video_id)
    create_task(user_task, status="completed", url=f"https://youtu.be/{video_id}", user_id=user["id"], video_id=video_id)

    try:
        response = client.post(
            "/auth/account/delete", json={"password": password}, headers=headers
        )
        assert response.status_code == 200
        assert response.json()["deleted_files"] == 0
        assert json_path.exists()
    finally:
        from services.task_repository import delete_task

        delete_task(demo_task)
        if json_path.exists():
            json_path.unlink()
