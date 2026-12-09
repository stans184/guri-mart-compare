import pytest


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    """모든 테스트가 실제 data/prices.db 대신 임시 DB를 쓰도록 한다."""
    db_path = tmp_path / "test_prices.db"
    monkeypatch.setenv("PRICES_DB_PATH", str(db_path))
    return db_path
