from tests.conftest import PASSWORD, new_owner


def test_register_login_me_and_wrong_password(client):
    o = new_owner(client)
    r = client.post("/api/v1/auth/login", json={"email": o.email, "password": PASSWORD})
    assert r.status_code == 200 and r.json()["token_type"] == "bearer"
    bad = client.post("/api/v1/auth/login", json={"email": o.email, "password": "wrong-password-1"})
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "unauthorized"
    me = o.get("/api/v1/auth/me").json()
    assert me["user"]["email"] == o.email and me["memberships"][0]["role"] == "owner"


def test_password_policy_enforced(client):
    r = client.post("/api/v1/auth/register", json={"email": "weak@example.com", "password": "short1", "full_name": "x", "workspace_name": "w"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    r = client.post("/api/v1/auth/register", json={"email": "weak@example.com", "password": "onlyletterspassword", "full_name": "x", "workspace_name": "w"})
    assert r.status_code == 422


def test_registration_confirmation_duplicate_and_default_workspace(client):
    body = {"email": "first@example.com", "password": PASSWORD, "confirm_password": PASSWORD, "full_name": "First User"}
    r = client.post("/api/v1/auth/register", json=body)
    assert r.status_code == 201
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).json()
    assert me["memberships"][0]["role"] == "owner" and me["memberships"][0]["workspace_name"] == "My Workspace"
    duplicate = client.post("/api/v1/auth/register", json=body)
    assert duplicate.status_code == 409 and "already exists" in duplicate.json()["error"]["message"]


def test_registration_rejects_mismatched_confirmation(client):
    r = client.post("/api/v1/auth/register", json={"email": "mismatch@example.com", "password": PASSWORD, "confirm_password": "different-password1", "full_name": "First User"})
    assert r.status_code == 422 and "match" in r.json()["error"]["message"]


def test_requires_authentication(client):
    assert client.get("/api/v1/accounts").status_code == 401
    assert client.get("/api/v1/accounts", headers={"Authorization": "Bearer not-a-token"}).status_code == 401


def test_account_lockout_after_repeated_failures(client):
    o = new_owner(client)
    for _ in range(5):
        client.post("/api/v1/auth/login", json={"email": o.email, "password": "wrong-password-1"})
    r = client.post("/api/v1/auth/login", json={"email": o.email, "password": PASSWORD})
    assert r.status_code == 429 and r.json()["error"]["code"] == "rate_limited"


def test_refresh_rotation_and_reuse_detection(client):
    o = new_owner(client)
    r1 = client.post("/api/v1/auth/refresh", json={"refresh_token": o.refresh})
    assert r1.status_code == 200
    new_refresh = r1.json()["refresh_token"]
    assert new_refresh != o.refresh
    # re-using the rotated (revoked) token must fail ...
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": o.refresh}).status_code == 401
    # ... and logout revokes the session
    assert client.post("/api/v1/auth/logout", json={"refresh_token": new_refresh}).status_code == 204


def test_password_reset_flow(client, monkeypatch):
    from app.services import identity

    sent = []
    monkeypatch.setattr(identity, "send_email", lambda to, subject, body: sent.append((to, body)))
    o = new_owner(client)
    assert client.post("/api/v1/auth/password-reset/request", json={"email": o.email}).status_code == 202
    assert client.post("/api/v1/auth/password-reset/request", json={"email": "nobody@example.com"}).status_code == 202  # no user enumeration
    assert len(sent) == 1
    token = sent[0][1].split("token=")[1].split()[0]
    assert client.post("/api/v1/auth/password-reset/confirm", json={"token": token, "new_password": "Brand-New-Passw0rd"}).status_code == 204
    assert client.post("/api/v1/auth/password-reset/confirm", json={"token": token, "new_password": "Another-Passw0rd-1"}).status_code == 422  # single use
    assert client.post("/api/v1/auth/login", json={"email": o.email, "password": "Brand-New-Passw0rd"}).status_code == 200
    assert client.post("/api/v1/auth/login", json={"email": o.email, "password": PASSWORD}).status_code == 401


def test_change_password(client):
    o = new_owner(client)
    assert o.post("/api/v1/auth/change-password", json={"current_password": "nope-nope-nope1", "new_password": "Another-Passw0rd-1"}).status_code in (401, 422)
    assert o.post("/api/v1/auth/change-password", json={"current_password": PASSWORD, "new_password": "Another-Passw0rd-1"}).status_code == 204
