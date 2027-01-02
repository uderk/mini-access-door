"""Logging in to the web backend, and what admins and standard users may do.

Every test backend starts with the test admin, logged in (conftest.py). Other users log in through
their own browser: `web_users.another_browser()`. These tests need PostgreSQL (see conftest.py).
"""

from __future__ import annotations

import datetime
import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from web_steps import TEST_ADMIN_PASSWORD, TEST_ADMIN_USERNAME

from door_web import app as app_module
from door_web import auth
from door_web.database import migrate, open_database

ANNA_PASSWORD = "anna-password"


@pytest.fixture
def anna(web_users):
    """Anna, a standard user with a login (no PIN yet), saved by the test admin."""
    return web_users.add_user("Anna", username="anna", password=ANNA_PASSWORD)


@pytest.fixture
def annas_browser(web_users, anna):
    """A second browser, logged in as Anna."""
    browser = web_users.another_browser()
    browser.login("anna", ANNA_PASSWORD)
    return browser


@pytest.fixture
def database(web_database):
    """A plain connection to this test's database, to look at what is really stored."""
    engine = create_engine(web_database)
    yield engine
    engine.dispose()


# ---- Logging in and out ---------------------------------------------------------------------------


def test_a_user_can_log_in_and_out(web_users, anna):
    """A user with a login can log in, and after logging out the browser is no longer logged in"""
    browser = web_users.another_browser()
    assert browser.try_session().status_code == 401  # before: not logged in
    browser.login("anna", ANNA_PASSWORD)
    assert browser.try_session().json()["user"]["name"] == "Anna"  # logged in as Anna
    browser.logout()
    assert browser.try_session().status_code == 401  # after: logged out


@pytest.mark.parametrize(
    ("username", "password"),
    [("anna", "not-her-password"), ("nobody", ANNA_PASSWORD)],
    ids=["wrong password", "unknown username"],
)
def test_a_wrong_login_is_refused_without_saying_which_part_was_wrong(web_users, anna, username, password):
    """A wrong password and an unknown username are refused with the same answer"""
    browser = web_users.another_browser()
    response = browser.try_login(username, password)
    assert response.status_code == 401
    assert response.json()["detail"] == "wrong username or password"
    assert browser.try_session().status_code == 401  # still not logged in


def test_nothing_can_be_done_before_logging_in(web_users):
    """Without logging in, nobody can see or change users"""
    before = web_users.users()
    browser = web_users.another_browser()
    assert browser.try_list_users().status_code == 401
    assert browser.try_add_user("Mallory", role="admin").status_code == 401
    assert browser.try_change_me(pin="1234").status_code == 401
    assert browser.try_door_sync_status().status_code == 401
    assert web_users.users() == before  # after: nothing changed


def test_the_session_cookie_cant_be_read_by_scripts_or_sent_by_other_sites(web_users, anna):
    """The login cookie is hidden from page scripts, not sent by other sites, and ends after 12 hours"""
    response = web_users.another_browser().try_login("anna", ANNA_PASSWORD)
    cookie = response.headers["set-cookie"].lower()
    assert f"{auth.SESSION_COOKIE}=" in cookie
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert f"max-age={int(auth.SESSION_LIFETIME.total_seconds())}" in cookie


def test_an_expired_session_is_refused(annas_browser, monkeypatch):
    """A login ends after 12 hours"""
    assert annas_browser.try_session().status_code == 200  # before
    later = datetime.datetime.now(datetime.UTC) + auth.SESSION_LIFETIME + datetime.timedelta(minutes=1)
    monkeypatch.setattr(auth, "_now", lambda: later)
    assert annas_browser.try_session().status_code == 401  # after


# ---- What a standard user may do -------------------------------------------------------------------


def test_a_standard_user_cant_manage_users(web_users, annas_browser, anna):
    """A standard user can't see, add, change or remove users, nor see the door sync"""
    before = web_users.users()
    assert annas_browser.try_list_users().status_code == 403
    assert annas_browser.try_get_user(anna["id"]).status_code == 403
    assert annas_browser.try_add_user("Mallory", role="admin").status_code == 403
    assert annas_browser.try_change_user(anna, role="admin").status_code == 403
    assert annas_browser.try_remove_user(anna).status_code == 403
    assert annas_browser.try_door_sync_status().status_code == 403
    assert web_users.users() == before  # after: nothing changed


def test_a_standard_user_can_set_their_own_pin_and_it_reaches_the_door(start_web_backend, door):
    """A standard user can set their own PIN, and it is written into the door"""
    admin = start_web_backend(door)
    admin.add_user("Anna", username="anna", password=ANNA_PASSWORD)
    annas_browser = admin.another_browser()
    annas_browser.login("anna", ANNA_PASSWORD)
    assert door.get_pins().count(2468) == 0  # before
    me = annas_browser.change_me(pin="2468")
    admin.sync_door()
    assert me["has_pin"] is True
    assert door.get_pin(me["slot"]) == 2468  # after


def test_a_standard_user_cant_take_another_users_pin(web_users, annas_browser):
    """A standard user can't set a PIN that another user already has"""
    web_users.add_user("Bob", pin="1234")
    response = annas_browser.try_change_me(pin="1234")
    assert response.status_code == 409
    assert annas_browser.try_session().json()["user"]["has_pin"] is False  # unchanged


def test_a_new_role_applies_right_away(web_users, annas_browser, anna):
    """A user made admin can manage users right away, without logging in again"""
    assert annas_browser.try_list_users().status_code == 403  # before
    web_users.change_user(anna, role="admin")
    assert annas_browser.try_list_users().status_code == 200  # after


# ---- Passwords -----------------------------------------------------------------------------------


def test_a_user_can_change_their_own_password(web_users, annas_browser):
    """A user can change their own password: the new one works, the old one no longer does"""
    annas_browser.change_me(current_password=ANNA_PASSWORD, new_password="annas-new-password")
    assert annas_browser.try_session().status_code == 200  # still logged in in this browser
    assert web_users.another_browser().try_login("anna", ANNA_PASSWORD).status_code == 401  # old one
    assert web_users.another_browser().try_login("anna", "annas-new-password").status_code == 200  # new one


def test_a_wrong_current_password_is_refused(web_users, annas_browser):
    """Changing the own password needs the current password"""
    response = annas_browser.try_change_me(current_password="a-guess-1234", new_password="annas-new-password")
    assert response.status_code == 403
    assert web_users.another_browser().try_login("anna", ANNA_PASSWORD).status_code == 200  # unchanged


def test_changing_the_own_password_logs_out_the_other_browsers(web_users, annas_browser):
    """After a user changes their password, their other browsers are logged out"""
    other_browser = web_users.another_browser()
    other_browser.login("anna", ANNA_PASSWORD)
    assert other_browser.try_session().status_code == 200  # before
    annas_browser.change_me(current_password=ANNA_PASSWORD, new_password="annas-new-password")
    assert other_browser.try_session().status_code == 401  # after: logged out
    assert annas_browser.try_session().status_code == 200  # the browser that changed it stays


@pytest.mark.parametrize(
    "change",
    [{"password": "set-by-the-admin"}, {"username": None}],
    ids=["new password from an admin", "login removed"],
)
def test_an_admin_change_to_a_login_logs_the_user_out(web_users, annas_browser, anna, change):
    """When an admin sets a new password or removes a login, the user is logged out"""
    assert annas_browser.try_session().status_code == 200  # before
    web_users.change_user(anna, **change)
    assert annas_browser.try_session().status_code == 401  # after


def test_removing_a_user_logs_them_out(web_users, annas_browser, anna):
    """A removed user is logged out right away"""
    assert annas_browser.try_session().status_code == 200  # before
    web_users.remove_user(anna)
    assert annas_browser.try_session().status_code == 401  # after


def test_a_password_is_never_shown_and_only_stored_as_a_hash(web_users, anna, database):
    """A password is never shown by the backend, and the database keeps only a hash of it"""
    assert not any("password" in key for key in anna)
    with database.connect() as connection:
        stored = connection.execute(text("SELECT password_hash FROM users WHERE username = 'anna'")).scalar_one()
    assert ANNA_PASSWORD not in stored
    assert stored.startswith("$argon2")


# ---- Rules for logins ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "login",
    [{"username": "anna"}, {"password": ANNA_PASSWORD}],
    ids=["username without password", "password without username"],
)
def test_a_login_needs_a_username_and_a_password(web_users, login):
    """A login needs both a username and a password"""
    assert "Anna" not in [user["name"] for user in web_users.users()]  # before
    response = web_users.try_add_user("Anna", **login)
    assert response.status_code == 400
    assert "Anna" not in [user["name"] for user in web_users.users()]


@pytest.mark.parametrize(
    "username",
    ["an", "Anna", "an na", "x" * 33],
    ids=["2 characters", "a capital letter", "a space", "33 characters"],
)
def test_a_username_must_be_3_to_32_small_letters_digits_or_dots(web_users, username):
    """A username has 3 to 32 characters: small letters, digits, dots, dashes or underscores"""
    response = web_users.try_add_user("Anna", username=username, password=ANNA_PASSWORD)
    assert response.status_code == 422
    assert "Anna" not in [user["name"] for user in web_users.users()]


def test_a_password_needs_at_least_8_characters(web_users):
    """A password needs at least 8 characters"""
    response = web_users.try_add_user("Anna", username="anna", password="x" * (auth.PASSWORD_MIN_LENGTH - 1))
    assert response.status_code == 422
    assert "Anna" not in [user["name"] for user in web_users.users()]


def test_two_users_cant_share_a_username(web_users, anna):
    """Two users can't have the same username"""
    response = web_users.try_add_user("Anna Maria", username="anna", password="another-password")
    assert response.status_code == 409
    assert "Anna Maria" not in [user["name"] for user in web_users.users()]


# ---- At least one admin -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "action",
    ["remove", "make standard", "remove the login"],
    ids=["remove", "make standard", "remove the login"],
)
def test_the_last_admin_who_can_log_in_is_kept(web_users, action):
    """The last admin who can log in can't be removed, made a standard user, or lose their login"""
    admin = next(user for user in web_users.users() if user["username"] == TEST_ADMIN_USERNAME)
    if action == "remove":
        response = web_users.try_remove_user(admin)
    elif action == "make standard":
        response = web_users.try_change_user(admin, role="standard")
    else:
        response = web_users.try_change_user(admin, username=None)
    assert response.status_code == 409
    assert "last admin" in response.json()["detail"]
    assert web_users.another_browser().try_login(TEST_ADMIN_USERNAME, TEST_ADMIN_PASSWORD).status_code == 200


def test_with_a_second_admin_the_first_can_be_removed(web_users):
    """Once a second admin can log in, the first one can be removed"""
    web_users.add_user("Boss", role="admin", username="boss", password="boss-password")
    admin = next(user for user in web_users.users() if user["username"] == TEST_ADMIN_USERNAME)
    web_users.remove_user(admin)
    boss_browser = web_users.another_browser()
    boss_browser.login("boss", "boss-password")
    assert [user["name"] for user in boss_browser.users()] == ["Boss"]


# ---- Cross-site request forgery ------------------------------------------------------------------


def test_a_change_without_the_csrf_token_is_refused(web_users):
    """A change without the session's CSRF token is refused, as if another site had started it"""
    before = web_users.users()
    web_users.without_csrf_token()
    response = web_users.try_add_user("Mallory", role="admin", username="mallory", password="mallory-password")
    assert response.status_code == 403
    assert web_users.users() == before  # after: nothing saved (reading needs no token)


def test_a_csrf_token_of_another_session_is_refused(web_users, annas_browser, anna):
    """A CSRF token only works with its own session"""
    annas_token = annas_browser.try_session().json()["csrf_token"]
    web_users.send_csrf_token(annas_token)
    response = web_users.try_change_user(anna, role="admin")
    assert response.status_code == 403
    assert web_users.get_user(anna)["role"] == "standard"  # unchanged


# ---- The first admin and older databases ---------------------------------------------------------


def test_the_first_admin_comes_from_the_environment(monkeypatch, web_database, built_apps):
    """The first admin is created from the environment when no admin can log in yet"""
    monkeypatch.setenv("DOOR_WEB_DATABASE_URL", web_database)
    monkeypatch.setenv("DOOR_WEB_FIRST_ADMIN", "boss")
    monkeypatch.setenv("DOOR_WEB_FIRST_PASSWORD", "boss-password")
    app = app_module.app_from_environment()
    built_apps.append(app)
    response = TestClient(app).post("/api/login", json={"username": "boss", "password": "boss-password"})
    assert response.status_code == 200
    assert response.json()["user"]["role"] == "admin"


def test_the_first_admin_setting_is_ignored_once_an_admin_exists(monkeypatch, web_database, built_apps):
    """Once an admin exists, changing the first-admin setting creates no one and changes no password"""
    monkeypatch.setenv("DOOR_WEB_DATABASE_URL", web_database)
    monkeypatch.setenv("DOOR_WEB_FIRST_ADMIN", "boss")
    monkeypatch.setenv("DOOR_WEB_FIRST_PASSWORD", "boss-password")
    built_apps.append(app_module.app_from_environment())  # creates boss
    monkeypatch.setenv("DOOR_WEB_FIRST_ADMIN", "intruder")
    monkeypatch.setenv("DOOR_WEB_FIRST_PASSWORD", "intruder-password")
    app = app_module.app_from_environment()
    built_apps.append(app)
    client = TestClient(app)
    assert client.post("/api/login", json={"username": "intruder", "password": "intruder-password"}).status_code == 401
    assert client.post("/api/login", json={"username": "boss", "password": "boss-password"}).status_code == 200


def test_a_warning_says_when_no_admin_can_log_in(monkeypatch, web_database, built_apps, caplog):
    """Without any admin who can log in, the backend warns how to create the first one"""
    monkeypatch.setenv("DOOR_WEB_DATABASE_URL", web_database)
    monkeypatch.delenv("DOOR_WEB_FIRST_ADMIN", raising=False)
    monkeypatch.delenv("DOOR_WEB_FIRST_PASSWORD", raising=False)
    with caplog.at_level(logging.WARNING, logger="web"):
        built_apps.append(app_module.app_from_environment())
    assert "no admin can log in" in caplog.text


def test_a_database_from_before_logins_is_upgraded_and_keeps_its_users(web_database, database):
    """A database saved before logins existed is brought up to date, and its users stay"""
    migrate(database, "0001")  # the table as PR #34 made it, with no migration history
    with database.begin() as connection:
        connection.execute(text("DROP TABLE alembic_version"))
        connection.execute(text("INSERT INTO users (name, role, pin, slot) VALUES ('Vera', 'admin', 1234, 0)"))
    sessions = open_database(web_database)  # what the backend does at every start
    sessions.kw["bind"].dispose()
    with database.connect() as connection:
        row = connection.execute(text("SELECT name, role, pin, slot, username FROM users")).one()
    assert tuple(row) == ("Vera", "admin", 1234, 0, None)  # kept, and can't log in yet
