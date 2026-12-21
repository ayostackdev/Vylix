from app.services import storage


def test_get_storage_uses_r2(monkeypatch):
    expected = object()
    monkeypatch.setattr(storage, "R2Storage", lambda: expected)

    assert storage.get_storage() is expected
