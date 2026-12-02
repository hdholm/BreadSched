"""The command line starts BreadSched and keeps what has no window: creating,
checking, backing up, and restoring a book, GnuCash conversion, import, and
export. Each test drives ``main()`` with an argv list and reads stdout, which is
exactly what a shell script or a cron job sees; it reads the book itself directly.
"""

import json
from datetime import date
from pathlib import Path

import pytest

from breadsched.cli.main import main
from breadsched.gen.db.sqlite import SCHEMA_VERSION, DbSQLite
from breadsched.gen.lib import (
    Money,
    Transaction,
)
from breadsched.gen.plug import remembered_import_source


@pytest.fixture
def book_path(tmp_path):
    return str(tmp_path / "household.breadsched")


def _post(path: str, when: date, description: str, debit: str, credit: str, amount: str):
    """Record a transaction in the book, as the desktop or the browser would."""
    db = DbSQLite()
    db.load(path)
    try:
        accounts = {db.full_name(item): item.handle for item in db.iter_accounts()}
        with db.transaction(description) as txn:
            db.add_transaction(
                Transaction.simple(when, description, accounts[debit], accounts[credit], amount),
                txn,
            )
    finally:
        db.close()


def _edit_account(path: str, full_name: str, **changes) -> None:
    """Change an account through the account service, as its editor does."""
    from breadsched.gen.services import SaveAccount, save_account

    db = DbSQLite()
    db.load(path)
    try:
        account = db.get_account_by_name(full_name)
        for field, value in changes.items():
            setattr(account, field, value)
        assert save_account(db, SaveAccount(account, existing_handle=account.handle)).ok
    finally:
        db.close()


def _read(path: str) -> DbSQLite:
    db = DbSQLite()
    db.load(path, mode="r")
    return db


def run(capsys, *argv) -> tuple[int, str]:
    code = main([str(a) for a in argv])
    return code, capsys.readouterr().out


def run_json(capsys, *argv):
    code, out = run(capsys, *argv, "--json")
    assert code == 0, out
    return json.loads(out)


class TestInit:
    def test_creates_a_book_with_top_level_accounts(self, capsys, book_path):
        code, out = run(capsys, "init", book_path)
        assert code == 0
        assert Path(book_path).exists()
        db = _read(book_path)
        try:
            root = db.root_account().handle
            names = {item.name for item in db.iter_accounts() if item.parent == root}
        finally:
            db.close()
        assert names == {
            "Assets",
            "Liabilities",
            "Income",
            "Expenses",
            "Equity",
        }

    def test_refuses_to_overwrite(self, capsys, book_path):
        run(capsys, "init", book_path)
        assert main(["init", book_path]) == 2

    def test_version(self, capsys):
        code, out = run(capsys, "--version")
        assert code == 0 and out.startswith("breadsched ")
        assert f"native schema {SCHEMA_VERSION}" in out
        assert f"supports 13–{SCHEMA_VERSION}" in out


class TestExport:
    @pytest.fixture
    def stocked(self, capsys, book_path):
        run(capsys, "init", book_path)
        _post(book_path, date(2026, 1, 1), "Opening balance", "Assets", "Equity", "5000.00")
        _post(book_path, date(2026, 1, 5), "Rent", "Expenses", "Assets", "1800.00")
        return book_path

    def test_export_writes_a_row_per_split(self, capsys, stocked, tmp_path):
        out_file = tmp_path / "txns.csv"
        result = run_json(capsys, "export", stocked, str(out_file))
        assert result["rows"] == 4
        assert "Opening balance" in out_file.read_text()

    def test_export_writes_a_new_gnucash_book_and_says_what_is_left_out(
        self, capsys, stocked, tmp_path
    ):
        out_file = tmp_path / "moved.gnucash"
        result = run_json(capsys, "export", stocked, str(out_file), "--format", "gnucash")
        assert (result["transactions"], result["output"]) == (2, str(out_file))
        assert result["left_out"][-1].startswith("In every book:")
        assert out_file.read_bytes()[:2] == b"\x1f\x8b"
        # It never writes over a file without being told to.
        code = main(["export", stocked, str(out_file), "--format", "gnucash"])
        assert code != 0 and "already exists" in capsys.readouterr().err
        assert (
            run_json(capsys, "export", stocked, str(out_file), "--format", "gnucash", "--replace")[
                "transactions"
            ]
            == 2
        )
        code = main(["export", stocked, str(out_file), "--format", "gnucash", "--start", "2026-01"])
        assert code != 0 and "CSV export" in capsys.readouterr().err


class TestGnuCashSubcommands:
    def test_info_reports_the_container_format(self, capsys, gnucash_sqlite_path):
        result = run_json(capsys, "gnucash", "info", gnucash_sqlite_path.path)
        assert result["format"] == "sqlite"

    def test_reads_accounts_without_importing(self, capsys, gnucash_sqlite_path):
        rows = run_json(capsys, "gnucash", "accounts", gnucash_sqlite_path.path)
        assert "Assets:Checking Account" in {r["full_name"] for r in rows}

    def test_reads_transactions_without_importing(self, capsys, gnucash_sqlite_path):
        rows = run_json(capsys, "gnucash", "transactions", gnucash_sqlite_path.path)
        assert len(rows) == 3

    def test_filters_transactions_by_date(self, capsys, gnucash_sqlite_path):
        rows = run_json(
            capsys,
            "gnucash",
            "transactions",
            gnucash_sqlite_path.path,
            "--start",
            "2026-01-20",
            "--end",
            "2026-01-31",
        )
        assert [r["description"] for r in rows] == ["Payroll deposit"]

    def test_an_xml_book_is_directed_to_import(self, gnucash_xml_path):
        assert main(["gnucash", "accounts", gnucash_xml_path.path]) == 2


class TestImport:
    def test_detects_the_format_and_imports(self, capsys, book_path, gnucash_sqlite_path):
        run(capsys, "init", book_path)
        code, out = run(capsys, "import", book_path, gnucash_sqlite_path.path)
        assert code == 0
        assert "3 transactions" in out
        db = DbSQLite()
        db.load(book_path)
        try:
            assert remembered_import_source(db) == str(Path(gnucash_sqlite_path.path).resolve())
        finally:
            db.close()

    def test_imports_a_compressed_xml_book(self, capsys, book_path, gnucash_xml_path):
        run(capsys, "init", book_path)
        result = run_json(capsys, "import", book_path, gnucash_xml_path.path)
        assert result["transactions"] == 2

    def test_an_import_keeps_each_accounts_provenance(self, capsys, book_path, gnucash_sqlite_path):
        run(capsys, "init", book_path)
        run(capsys, "import", book_path, gnucash_sqlite_path.path)
        db = _read(book_path)
        try:
            checking = db.get_account_by_name("Assets:Checking Account")
        finally:
            db.close()
        assert checking.source_guid == gnucash_sqlite_path.ids.checking
        assert checking.source_type == "BANK"
        assert checking.notes == "Generic account note"
        assert checking.source_fields[0].name == "account:non-standard-scu"

    def test_imported_accounts_are_editable_and_a_reimport_keeps_the_edits(
        self, capsys, book_path, gnucash_sqlite_path
    ):
        """GnuCash is not the system of record: an imported account's name and hidden
        flag can be changed here, and a later import keeps those changes while still
        bringing what changed only in GnuCash."""
        import sqlite3

        run(capsys, "init", book_path)
        run(capsys, "import", book_path, gnucash_sqlite_path.path)
        # Changed here, as the desktop's or the browser's account editor does.
        _edit_account(
            book_path, "Assets:Checking Account", name="Everyday", hidden=True, group="Cash:Daily"
        )
        # Meanwhile in GnuCash: a new description (only there), and a new name too.
        conn = sqlite3.connect(gnucash_sqlite_path.path)
        conn.execute(
            "UPDATE accounts SET description = 'Joint account', name = 'Checking (old)'"
            " WHERE guid = ?",
            (gnucash_sqlite_path.ids.checking,),
        )
        conn.commit()
        conn.close()
        code, out = run(capsys, "import", book_path, gnucash_sqlite_path.path)
        assert code == 0
        assert "kept BreadSched's value of 1 account field(s)" in out

        db = DbSQLite()
        db.load(book_path, mode="r")
        try:
            assert db.get_account_by_name("Assets:Checking Account") is None
            checking = db.get_account_by_name("Assets:Everyday")
            assert checking is not None
            assert (checking.hidden, checking.group) == (True, "Cash:Daily")
            assert checking.description == "Joint account"
            assert checking.imported_values["name"] == "Checking (old)"
        finally:
            db.close()
        # And shown again, from here.
        _edit_account(book_path, "Assets:Everyday", hidden=False)
        db = DbSQLite()
        db.load(book_path, mode="r")
        try:
            assert db.get_account_by_name("Assets:Everyday").hidden is False
        finally:
            db.close()

    def test_an_unreadable_file_is_a_clean_error(self, book_path, tmp_path, capsys):
        run(capsys, "init", book_path)
        junk = tmp_path / "notes.txt"
        junk.write_text("hello")
        assert main(["import", book_path, str(junk)]) == 2

    def test_importers_are_listed_among_the_breadlets(self, capsys):
        listed = run_json(capsys, "breadlets", "--kind", "importer")
        assert {"gnucash-sqlite", "gnucash-xml"} <= {r["id"] for r in listed["breadlets"]}


class TestVerify:
    def test_verify_clean_book(self, tmp_path, capsys):
        path = tmp_path / "clean.cp"
        assert main(["init", str(path)]) == 0
        capsys.readouterr()
        assert main(["verify", str(path)]) == 0
        output = capsys.readouterr().out.lower()
        assert f"native schema {SCHEMA_VERSION}" in output
        assert "verification passed" in output

    def test_verify_json_reports_build_and_schema_versions(self, tmp_path, capsys):
        import json

        from breadsched import __version__

        path = tmp_path / "versions.cp"
        assert main(["init", str(path)]) == 0
        capsys.readouterr()

        assert main(["verify", str(path), "--json"]) == 0
        payload = json.loads(capsys.readouterr().out)

        assert payload["application_version"] == __version__
        assert payload["native_schema_version"] == SCHEMA_VERSION
        assert payload["supported_schema_versions"] == {"minimum": 13, "maximum": SCHEMA_VERSION}

    def test_verify_json_reports_logical_damage(self, tmp_path, capsys):
        import json
        import sqlite3

        path = tmp_path / "damaged.cp"
        assert main(["init", str(path)]) == 0
        capsys.readouterr()
        conn = sqlite3.connect(path)
        try:
            row = conn.execute(
                "SELECT handle, blob FROM account WHERE parent IS NOT NULL LIMIT 1"
            ).fetchone()
            data = json.loads(row[1])
            data["parent"] = "missing-parent"
            conn.execute(
                "UPDATE account SET parent=?, blob=? WHERE handle=?",
                ("missing-parent", json.dumps(data, separators=(",", ":")), row[0]),
            )
            conn.commit()
        finally:
            conn.close()

        assert main(["verify", str(path), "--json"]) == 1
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is False
        assert any(issue["code"] == "account.missing_parent" for issue in payload["issues"])

    def test_verify_reports_malformed_objects_instead_of_crashing(self, tmp_path, capsys):
        import json
        import sqlite3

        path = tmp_path / "malformed.cp"
        assert main(["init", str(path)]) == 0
        capsys.readouterr()
        conn = sqlite3.connect(path)
        try:
            row = conn.execute("SELECT handle FROM account LIMIT 1").fetchone()
            conn.execute("UPDATE account SET blob='{bad-json' WHERE handle=?", (row[0],))
            conn.commit()
        finally:
            conn.close()

        assert main(["verify", str(path), "--json"]) == 1
        payload = json.loads(capsys.readouterr().out)
        assert any(issue["code"] == "account.malformed" for issue in payload["issues"])


class TestBackupAndRestore:
    def test_backup_and_restore_round_trip(self, capsys, book_path, tmp_path):
        run(capsys, "init", book_path)
        _post(book_path, date(2026, 1, 1), "Opening", "Assets", "Equity", "1234.00")
        backup = tmp_path / "household.backup"
        result = run_json(capsys, "backup", book_path, backup)
        assert result["backup"] == str(backup)
        assert backup.exists()

        restored = tmp_path / "restored.breadsched"
        result = run_json(capsys, "restore", backup, restored)
        assert result["book"] == str(restored)
        db = _read(str(restored))
        try:
            assets = db.get_account_by_name("Assets")
            held = [
                split.value
                for item in db.iter_transactions()
                for split in item.splits
                if split.account == assets.handle
            ]
            assert sum(held, Money(0)) == Money("1234.00")
        finally:
            db.close()

    def test_restore_refuses_to_overwrite_without_flag(self, capsys, book_path, tmp_path):
        run(capsys, "init", book_path)
        backup = tmp_path / "book.backup"
        run(capsys, "backup", book_path, backup)
        destination = tmp_path / "existing.breadsched"
        run(capsys, "init", destination)
        assert main(["restore", str(backup), str(destination)]) == 2

    def test_overwriting_restore_preserves_previous_book(self, capsys, book_path, tmp_path):
        run(capsys, "init", book_path)
        backup = tmp_path / "book.backup"
        run(capsys, "backup", book_path, backup)
        destination = tmp_path / "existing.breadsched"
        run(capsys, "init", destination)

        code, _ = run(capsys, "restore", backup, destination, "--overwrite")
        assert code == 0
        assert Path(str(destination) + ".pre-restore.bak").exists()


class TestBreadletPackages:
    def test_a_package_is_added_listed_and_removed(self, capsys, tmp_path):
        from breadlet_fixtures import make_wheel

        from breadsched.gen.plug import PluginManager

        wheel = make_wheel(tmp_path)
        try:
            added = run_json(capsys, "breadlets", "add", str(wheel))
            assert (added["name"], added["breadlets"]) == ("hello-breadlet", ["report:hello"])
            listed = run_json(capsys, "breadlets", "--kind", "report")
            assert [item["name"] for item in listed["packages"]] == ["hello-breadlet"]
            assert any(
                item["source"] == "added: hello-breadlet 1.0" for item in listed["breadlets"]
            )
            # Adding it again is refused unless it is to replace it.
            assert main(["breadlets", "add", str(wheel)]) != 0
            assert "already added" in capsys.readouterr().err
            assert run_json(capsys, "breadlets", "add", str(wheel), "--replace")["version"] == "1.0"
        finally:
            removed = run_json(capsys, "breadlets", "remove", "hello-breadlet")
            PluginManager.reload()
        assert removed["name"] == "hello-breadlet"
        assert run_json(capsys, "breadlets")["packages"] == []
        assert main(["breadlets", "remove", "hello-breadlet"]) != 0
        assert "not an added package" in capsys.readouterr().err
