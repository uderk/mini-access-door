"""The web backend as test steps that log in words, like DoorClient does for the door (rule 5).

A plain module, not a test file: conftest.py builds WebSteps in its fixtures, and the tests call them.

One WebSteps is one browser: it keeps its own session cookie. After login() it sends the session's
CSRF token with every change, as the web pages will. another_browser() opens a second one on the
same backend, e.g. to act as a standard user next to the admin. Every log line says whose browser
it is. Passwords are never logged.
"""

from __future__ import annotations

import logging

from fastapi.testclient import TestClient
from httpx2 import Response

from door_web.auth import CSRF_HEADER
from door_web.door_sync import DoorSync

log = logging.getLogger("web")

# The admin every test backend starts with (created like the first admin from the environment).
TEST_ADMIN_USERNAME = "admin"
TEST_ADMIN_PASSWORD = "test-admin-password"


class WebSteps:
    def __init__(self, http: TestClient, sync: DoorSync):
        self._http = http
        self._sync = sync
        self._who = "not logged in"

    def another_browser(self) -> WebSteps:
        """A second browser on the same backend, not logged in yet."""
        return WebSteps(TestClient(self._http.app), self._sync)

    # ---- logging in and out -------------------------------------------------------------
    def login(self, username: str, password: str) -> dict:
        response = self.try_login(username, password)
        assert response.status_code == 200, f"{username} could not log in: {response.json()}"
        return response.json()["user"]

    def try_login(self, username: str, password: str) -> Response:
        self._log("log in as %s", username)
        response = self._http.post("/api/login", json={"username": username, "password": password})
        if response.status_code == 200:
            self._http.headers[CSRF_HEADER] = response.json()["csrf_token"]
            self._who = username
            self._log("logged in as %s", self._summary(response.json()["user"]))
        else:
            self._refused(response)
        return response

    def logout(self) -> None:
        self._log("log out")
        response = self._http.post("/api/logout")
        assert response.status_code == 204, f"logging out was refused: {response.text}"
        self._who = "logged out"

    def try_session(self) -> Response:
        """Who this browser is logged in as (200), or 401."""
        self._log("ask who is logged in")
        response = self._http.get("/api/session")
        if response.status_code == 200:
            self._log("logged in as %s", self._summary(response.json()["user"]))
        else:
            self._refused(response)
        return response

    def send_csrf_token(self, token: str) -> None:
        """Send this CSRF token with changes from now on (e.g. one from another session)."""
        self._log("send changes with another %s header from now on", CSRF_HEADER)
        self._http.headers[CSRF_HEADER] = token

    def without_csrf_token(self) -> None:
        """Stop sending the CSRF token, like a request started by another site."""
        self._log("send changes without the %s header from now on", CSRF_HEADER)
        self._http.headers.pop(CSRF_HEADER, None)

    # ---- the logged-in user's own account ---------------------------------------------------
    def change_me(self, **changes) -> dict:
        response = self.try_change_me(**changes)
        assert response.status_code == 200, f"changing my own account was refused: {response.json()}"
        return response.json()

    def try_change_me(self, **changes) -> Response:
        self._log("change my own account: %s", self._describe(changes))
        return self._answered(self._http.patch("/api/me", json=changes))

    # ---- managing users (admins) ------------------------------------------------------------
    def add_user(
        self,
        name: str,
        role: str = "standard",
        pin: str | None = None,
        username: str | None = None,
        password: str | None = None,
    ) -> dict:
        response = self.try_add_user(name, role, pin, username, password)
        assert response.status_code == 201, f"adding {name} was refused: {response.json()}"
        return response.json()

    def change_user(self, user: dict, **changes) -> dict:
        response = self.try_change_user(user, **changes)
        assert response.status_code == 200, f"changing {user['name']} was refused: {response.json()}"
        return response.json()

    def get_user(self, user: dict) -> dict:
        response = self.try_get_user(user["id"])
        assert response.status_code == 200, f"{user['name']} was not found: {response.json()}"
        return response.json()

    def remove_user(self, user: dict) -> None:
        response = self.try_remove_user(user)
        assert response.status_code == 204, f"removing {user['name']} was refused: {response.text}"

    def users(self) -> list[dict]:
        response = self.try_list_users()
        assert response.status_code == 200, f"listing the users was refused: {response.json()}"
        return response.json()

    def door_sync_status(self) -> dict:
        response = self.try_door_sync_status()
        assert response.status_code == 200, f"the sync status was refused: {response.json()}"
        return response.json()

    def try_door_sync_status(self) -> Response:
        response = self._http.get("/api/door/sync")
        if response.status_code == 200:
            self._log("door sync status is %s", self._describe(response.json()))
        else:
            self._log("ask for the door sync status")
            self._refused(response)
        return response

    def sync_door(self) -> int:
        """One sync of the saved PINs into the door, as the backend's thread does every second."""
        written = self._sync.sync_once()
        log.info("backend synced the saved PINs to the door: %d slot(s) written", written)
        return written

    # ---- steps that may be refused ----------------------------------------------------------
    def try_add_user(
        self,
        name: str,
        role: str = "standard",
        pin: str | None = None,
        username: str | None = None,
        password: str | None = None,
    ) -> Response:
        optional = {"pin": pin, "username": username, "password": password}
        body = {"name": name, "role": role} | {key: value for key, value in optional.items() if value is not None}
        self._log("add user %s", self._describe(body))
        response = self._http.post("/api/users", json=body)
        if response.status_code == 201:
            self._logged(response.json())
            return response
        return self._answered(response)

    def try_change_user(self, user: dict, **changes) -> Response:
        self._log("change %s: %s", user["name"], self._describe(changes))
        return self._answered(self._http.patch(f"/api/users/{user['id']}", json=changes))

    def try_remove_user(self, user: dict) -> Response:
        self._log("remove user %s", user["name"])
        response = self._http.delete(f"/api/users/{user['id']}")
        if response.status_code != 204:
            self._refused(response)
        return response

    def try_get_user(self, user_id: int) -> Response:
        self._log("look up the user with id %d", user_id)
        return self._answered(self._http.get(f"/api/users/{user_id}"))

    def try_list_users(self) -> Response:
        response = self._http.get("/api/users")
        if response.status_code == 200:
            self._log("users are %s", ", ".join(self._summary(user) for user in response.json()) or "none")
        else:
            self._log("list the users")
            self._refused(response)
        return response

    def _answered(self, response: Response) -> Response:
        if response.status_code == 200:
            self._logged(response.json())
        else:
            self._refused(response)
        return response

    # ---- logging -----------------------------------------------------------------------------
    def _log(self, message: str, *args) -> None:
        log.info(f"web ({self._who}): {message}", *args)

    def _refused(self, response: Response) -> None:
        self._log("refused with %d: %s", response.status_code, response.json()["detail"])

    def _logged(self, user: dict) -> dict:
        self._log("saved %s", self._summary(user))
        return user

    @staticmethod
    def _summary(user: dict) -> str:
        pin = f"PIN in door slot {user['slot']}" if user["has_pin"] else "no PIN"
        login = f"login {user['username']}" if user.get("username") else "no login"
        return f"{user['name']} ({user['role']}, {pin}, {login})"

    @staticmethod
    def _describe(fields: dict) -> str:
        def shown(key: str, value) -> str:
            if "password" in key and value is not None:
                return "***"  # never in the report
            return "removed" if value is None else str(value)

        return ", ".join(f"{key}={shown(key, value)}" for key, value in fields.items())
