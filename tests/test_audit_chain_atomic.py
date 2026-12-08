"""Store.audit must read the chain head and append in one write transaction."""

import threading

from kirabridge.audit_manager import verify
from kirabridge.task_manager.store import Store


def test_audit_outside_transaction_keeps_chain_valid_under_concurrent_writers(tmp_path):
    path = tmp_path / "bridge.sqlite3"
    Store(path).close()
    errors = []

    def writer(name):
        store = Store(path)
        for index in range(60):
            try:
                store.audit("overview.refresh", name, None, {"n": index})
            except Exception as error:  # noqa: BLE001
                errors.append(error)
        store.close()

    threads = [threading.Thread(target=writer, args=(f"w{i}",)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors
    check = Store(path)
    result = verify(check)
    assert result["valid"] is True
    assert result["records"] >= 240


def test_audit_takes_write_lock_before_reading_head(tmp_path):
    store = Store(tmp_path / "bridge.sqlite3")
    seen = []

    class Spy:
        def __init__(self, db):
            self._db = db

        def execute(self, sql, *args):
            if sql.startswith("SELECT hash FROM audit"):
                seen.append(self._db.in_transaction)
            return self._db.execute(sql, *args)

        def __getattr__(self, name):
            return getattr(self._db, name)

    store.db = Spy(store.db)
    store.audit("overview.refresh", "local", None, {})
    assert seen == [True]
