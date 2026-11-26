from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.admin import AdminUser, require_admin
from app.database import get_db
from app.deps import CurrentUser, get_current_user
from app.main import app


class _ExecuteResult:
    def __init__(self, *, scalar_value=None, rowcount: int = 0):
        self._scalar_value = scalar_value
        self.rowcount = rowcount

    def scalar_one_or_none(self):
        return self._scalar_value


class _ClaimDB:
    def __init__(self):
        self.insert_rowcounts = [1, 0]
        self.execute_count = 0

    async def execute(self, _statement):
        self.execute_count += 1
        if self.execute_count % 2:
            return _ExecuteResult(scalar_value="11111111-1111-1111-1111-111111111111")
        return _ExecuteResult(rowcount=self.insert_rowcounts.pop(0))

    async def scalar(self, _statement):
        return 3

    async def flush(self):
        pass


@pytest.fixture
def pack_dependencies():
    original = app.dependency_overrides.copy()

    def install(db):
        async def fake_db():
            yield db

        app.dependency_overrides[get_db] = fake_db
        app.dependency_overrides[require_admin] = lambda: AdminUser(
            id="22222222-2222-2222-2222-222222222222",
            email="admin@example.test",
            full_name="Admin",
            user=SimpleNamespace(),
        )
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            id="33333333-3333-3333-3333-333333333333",
            email=None,
            full_name="Student",
            user=SimpleNamespace(),
        )

    yield install

    app.dependency_overrides.clear()
    app.dependency_overrides.update(original)


async def test_course_pack_admin_routes_require_authentication(client):
    response = await client.get("/api/v1/course-packs/admin/courses")

    assert response.status_code == 401


async def test_create_course_pack_rejects_duplicate_material_ids(
    client, pack_dependencies
):
    class FakeDB:
        async def get(self, _model, _id):
            return SimpleNamespace(id="44444444-4444-4444-4444-444444444444")

    pack_dependencies(FakeDB())
    response = await client.post(
        "/api/v1/course-packs",
        json={
            "course_id": "44444444-4444-4444-4444-444444444444",
            "title": "Lecture notes",
            "material_ids": [
                "55555555-5555-5555-5555-555555555555",
                "55555555-5555-5555-5555-555555555555",
            ],
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "A material can only appear once in a pack"


async def test_claim_course_pack_is_idempotent(client, pack_dependencies):
    pack_dependencies(_ClaimDB())
    pack_id = "11111111-1111-1111-1111-111111111111"
    url = f"/api/v1/course-packs/{pack_id}/claim"

    first_claim = await client.post(url)
    repeat_claim = await client.post(url)

    assert first_claim.status_code == 200
    assert first_claim.json() == {
        "pack_id": pack_id,
        "claimed": True,
        "item_count": 3,
    }
    assert repeat_claim.status_code == 200
    assert repeat_claim.json() == {
        "pack_id": pack_id,
        "claimed": False,
        "item_count": 3,
    }
