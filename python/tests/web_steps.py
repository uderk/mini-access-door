"""The web backend as test steps that log in words, like DoorClient does for the door (rule 5).

A plain module, not a test file: conftest.py builds WebSteps in its fixtures, and the tests call them.
"""

from __future__ import annotations

import logging

from fastapi.testclient import TestClient
from httpx2 import Response

from door_web.door_sync import DoorSync

log = logging.getLogger("web")


class WebSteps:
    def __init__(self, http: TestClient, sync: DoorSync):
        self._http = http
        self._sync = sync

    # ---- steps that must succeed -----------------------------------------------
    def add_user(self, name: str, role: str = "standard", pin: str | None = None) -> dict:
        response = self.try_add_user(name, role, pin)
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
        users = self._http.get("/api/users").json()
        log.info("web: users are %s", ", ".join(self._summary(user) for user in users) or "none")
        return users

    def door_sync_status(self) -> dict:
        status = self._http.get("/api/door/sync").json()
        log.info("web: door sync status is %s", self._describe(status))
        return status

    def sync_door(self) -> int:
        """One sync of the saved PINs into the door, as the backend's thread does every second."""
        written = self._sync.sync_once()
        log.info("backend synced the saved PINs to the door: %d slot(s) written", written)
        return written

    # ---- steps that may be refused -------------------------------------------
    def try_add_user(self, name: str, role: str = "standard", pin: str | None = None) -> Response:
        body = {"name": name, "role": role} | ({} if pin is None else {"pin": pin})
        log.info("web: add user %s", self._describe(body))
        response = self._http.post("/api/users", json=body)
        if response.status_code == 201:
            self._logged(response.json())
            return response
        return self._answered(response)

    def try_change_user(self, user: dict, **changes) -> Response:
        log.info("web: change %s: %s", user["name"], self._describe(changes))
        return self._answered(self._http.patch(f"/api/users/{user['id']}", json=changes))

    def try_remove_user(self, user: dict) -> Response:
        log.info("web: remove user %s", user["name"])
        response = self._http.delete(f"/api/users/{user['id']}")
        if response.status_code != 204:
            log.info("web: refused with %d: %s", response.status_code, response.json()["detail"])
        return response

    def try_get_user(self, user_id: int) -> Response:
        log.info("web: look up the user with id %d", user_id)
        return self._answered(self._http.get(f"/api/users/{user_id}"))

    def _answered(self, response: Response) -> Response:
        if response.status_code == 200:
            self._logged(response.json())
        else:
            log.info("web: refused with %d: %s", response.status_code, response.json()["detail"])
        return response

    # ---- logging -----------------------------------------------------------------
    def _logged(self, user: dict) -> dict:
        log.info("web: saved %s", self._summary(user))
        return user

    @staticmethod
    def _summary(user: dict) -> str:
        pin = f"PIN in door slot {user['slot']}" if user["has_pin"] else "no PIN"
        return f"{user['name']} ({user['role']}, {pin})"

    @staticmethod
    def _describe(fields: dict) -> str:
        return ", ".join(f"{key}={'removed' if value is None else value}" for key, value in fields.items())
