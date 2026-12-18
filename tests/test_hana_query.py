import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
from pathlib import Path
from unittest.mock import call, patch

from hdbcli import dbapi

from hana_query import main


CONFIG = """\
[PRD]
host = "hana.example.invalid"
port = 30015
user = "reader"
password = "secret-for-test"

[QAS]
host = "qas.example.invalid"
port = 30041
user = "qas_reader"
password = "other-secret"
"""


class HanaQueryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        previous = Path.cwd()
        os.chdir(temporary.name)
        self.addCleanup(os.chdir, previous)
        Path("systems.toml").write_text(CONFIG, encoding="utf-8")
        Path("consulta.sql").write_text("SELECT * FROM DUMMY", encoding="utf-8")
        self.connect = self.enterContext(patch("hdbcli.dbapi.connect"))
        self.clock = self.enterContext(patch("time.perf_counter", return_value=10.0))
        self.connection = self.connect.return_value
        self.cursor = self.connection.cursor.return_value
        self.cursor.description = [
            ("TOTAL", None, None, None, None, None, None),
            ("NOTA", None, None, None, None, None, None),
        ]
        self.cursor.__iter__.return_value = iter([(Decimal("123.4500"), None)])

    def run_cli(self, *arguments):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["hana-query", *arguments]):
            with redirect_stdout(stdout), redirect_stderr(stderr):
                try:
                    main()
                except SystemExit as error:
                    code = error.code
                else:
                    code = 0
        return code, stdout.getvalue(), stderr.getvalue()

    def test_prints_columns_and_preserves_decimal_precision(self):
        code, output, errors = self.run_cli("PRD", "consulta.sql")
        self.assertEqual(code, 0)
        self.assertEqual(output, "TOTAL\tNOTA\n123.4500\tNULL\n")
        self.assertEqual(errors, "")
        self.connect.assert_called_once_with(
            address="hana.example.invalid", port=30015,
            user="reader", password="secret-for-test",
        )
        self.cursor.execute.assert_called_once_with("SELECT * FROM DUMMY")
        self.cursor.close.assert_called_once()
        self.connection.close.assert_called_once()

    def test_selects_named_system(self):
        code, _, _ = self.run_cli("QAS", "consulta.sql")
        self.assertEqual(code, 0)
        self.connect.assert_called_once()
        self.assertEqual(self.connect.call_args.kwargs["address"], "qas.example.invalid")
        self.assertEqual(self.connect.call_args.kwargs["port"], 30041)

    def test_sets_cds_client_before_query_without_changing_output(self):
        Path("systems.toml").write_text(CONFIG + '\ncds_client = "100"\n', encoding="utf-8")
        code, output, errors = self.run_cli("QAS", "consulta.sql")
        self.assertEqual(code, 0)
        self.assertEqual(output, "TOTAL\tNOTA\n123.4500\tNULL\n")
        self.assertEqual(errors, "")
        self.assertEqual(self.cursor.execute.call_args_list, [
            call("SET 'CDS_CLIENT' = '100'"),
            call("SELECT * FROM DUMMY"),
        ])
        self.assertNotIn("cds_client", self.connect.call_args.kwargs)

    def test_invalid_cds_client_does_not_connect(self):
        for value in ('100', 'true', '""', '" "', '"10"', '"1000"',
                      '"abc"', '"１００"', '"100\\n"', '"100\' OR \'1\'=\'1"'):
            with self.subTest(value=value):
                Path("systems.toml").write_text(
                    CONFIG + f"\ncds_client = {value}\n", encoding="utf-8"
                )
                code, output, errors = self.run_cli("QAS", "consulta.sql")
                self.assertEqual(code, 1)
                self.assertEqual(output, "")
                self.assertIn("cds_client", errors)
                self.connect.assert_not_called()

    def test_cds_client_failure_stops_query_and_closes_resources(self):
        Path("systems.toml").write_text(CONFIG + '\ncds_client = "100"\n', encoding="utf-8")
        self.cursor.execute.side_effect = dbapi.Error("secret-for-test")
        code, output, errors = self.run_cli("QAS", "consulta.sql")
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertTrue(errors)
        self.assertNotIn("secret-for-test", errors)
        self.cursor.execute.assert_called_once_with("SET 'CDS_CLIENT' = '100'")
        self.cursor.close.assert_called_once()
        self.connection.close.assert_called_once()

    def test_log_copies_output_and_appends_to_existing_file(self):
        Path("consulta.log").write_text("execução anterior\n", encoding="utf-8")
        code, output, errors = self.run_cli(
            "PRD", "consulta.sql", "--log", "consulta.log"
        )
        self.assertEqual(code, 0)
        self.assertEqual(output, "TOTAL\tNOTA\n123.4500\tNULL\n")
        self.assertEqual(errors, "")
        self.assertEqual(
            Path("consulta.log").read_text(encoding="utf-8"),
            "execução anterior\n\nTOTAL\tNOTA\n123.4500\tNULL\n"
            "Tempo da consulta: 0.000 s\n",
        )

    def test_log_records_query_and_fetch_time_but_not_setup_or_cleanup(self):
        Path("systems.toml").write_text(CONFIG + '\ncds_client = "100"\n', encoding="utf-8")

        def execute(query):
            self.clock.return_value = 20.0 if query.startswith("SET ") else 20.25

        def rows():
            yield (Decimal("123.4500"), None)
            self.clock.return_value = 21.237

        self.cursor.execute.side_effect = execute
        self.cursor.__iter__.side_effect = rows
        self.cursor.close.side_effect = lambda: setattr(self.clock, "return_value", 99.0)
        code, output, errors = self.run_cli("QAS", "consulta.sql", "--log", "consulta.log")
        self.assertEqual(code, 0)
        self.assertEqual(output, "TOTAL\tNOTA\n123.4500\tNULL\n")
        self.assertEqual(errors, "")
        self.assertEqual(
            Path("consulta.log").read_text(encoding="utf-8"),
            output + "Tempo da consulta: 1.237 s\n",
        )

    def test_log_separates_consecutive_executions_without_leading_blank_line(self):
        Path("consulta.log").touch()
        self.cursor.__iter__.side_effect = lambda: iter([(Decimal("123.4500"), None)])
        for _ in range(2):
            code, output, errors = self.run_cli("PRD", "consulta.sql", "--log", "consulta.log")
            self.assertEqual(code, 0)
            self.assertEqual(errors, "")
        entry = output + "Tempo da consulta: 0.000 s\n"
        self.assertEqual(
            Path("consulta.log").read_text(encoding="utf-8"), entry + "\n" + entry
        )

    def test_log_records_time_for_empty_result(self):
        self.cursor.__iter__.return_value = iter([])
        code, output, errors = self.run_cli("PRD", "consulta.sql", "--log", "consulta.log")
        self.assertEqual(code, 0)
        self.assertEqual(output, "TOTAL\tNOTA\n")
        self.assertEqual(errors, "")
        self.assertEqual(
            Path("consulta.log").read_text(encoding="utf-8"),
            output + "Tempo da consulta: 0.000 s\n",
        )

    def test_log_separates_failed_executions(self):
        for _ in range(2):
            code, output, errors = self.run_cli("MISSING", "consulta.sql", "--log", "consulta.log")
            self.assertEqual(code, 1)
            self.assertEqual(output, "")
        self.assertEqual(
            Path("consulta.log").read_text(encoding="utf-8"), errors + "\n" + errors
        )

    def test_log_copies_errors_without_leaking_credentials(self):
        for failure in ("connection", "query", "config"):
            with self.subTest(failure=failure):
                self.connect.side_effect = (
                    dbapi.Error("secret-for-test") if failure == "connection" else None
                )
                self.cursor.execute.side_effect = (
                    dbapi.Error("secret-for-test") if failure == "query" else None
                )
                system = "MISSING" if failure == "config" else "PRD"
                log = Path(f"{failure}.log")
                code, output, errors = self.run_cli(
                    system, "consulta.sql", "--log", str(log)
                )
                self.assertEqual(code, 1)
                self.assertEqual(output, "")
                self.assertTrue(errors)
                timing = "Tempo da consulta: 0.000 s\n" if failure == "query" else ""
                self.assertEqual(log.read_text(encoding="utf-8"), timing + errors)
                self.assertNotIn("secret-for-test", errors)

    def test_log_keeps_partial_output_before_fetch_error(self):
        def rows():
            yield (Decimal("123.4500"), None)
            raise dbapi.Error("secret-for-test")

        self.cursor.__iter__.side_effect = rows
        code, output, errors = self.run_cli(
            "PRD", "consulta.sql", "--log", "consulta.log"
        )
        self.assertEqual(code, 1)
        self.assertEqual(output, "TOTAL\tNOTA\n123.4500\tNULL\n")
        self.assertTrue(errors)
        self.assertEqual(
            Path("consulta.log").read_text(encoding="utf-8"),
            output + "Tempo da consulta: 0.000 s\n" + errors,
        )
        self.assertNotIn("secret-for-test", errors)

    def test_unwritable_log_does_not_connect(self):
        code, output, errors = self.run_cli(
            "PRD", "consulta.sql", "--log", "missing/consulta.log"
        )
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertIn("log", errors)
        self.connect.assert_not_called()

    def test_empty_result_still_prints_headers(self):
        self.cursor.__iter__.return_value = iter([])
        code, output, errors = self.run_cli("PRD", "consulta.sql")
        self.assertEqual(code, 0)
        self.assertEqual(output, "TOTAL\tNOTA\n")
        self.assertEqual(errors, "")

    def test_unknown_system_does_not_connect(self):
        code, output, errors = self.run_cli("MISSING", "consulta.sql")
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertIn("Sistema", errors)
        self.connect.assert_not_called()

    def test_missing_files_do_not_connect(self):
        for filename in ("systems.toml", "consulta.sql"):
            with self.subTest(filename=filename):
                path = Path(filename)
                contents = path.read_bytes()
                path.unlink()
                code, output, errors = self.run_cli("PRD", "consulta.sql")
                path.write_bytes(contents)
                self.assertEqual(code, 1)
                self.assertEqual(output, "")
                self.assertTrue(errors)
                self.connect.assert_not_called()

    def test_invalid_config_does_not_leak_contents(self):
        for config in (
            '[PRD]\npassword = "secret-for-test" invalid',
            'PRD = "secret-for-test"',
            CONFIG.replace('host = "hana.example.invalid"', 'host = ""'),
            CONFIG.replace('user = "reader"', 'user = "  "'),
            CONFIG.replace('password = "secret-for-test"', 'password = ""'),
            CONFIG.replace('host = "hana.example.invalid"', "host = 123"),
            CONFIG.replace("port = 30015", 'port = "30015"'),
            CONFIG.replace("port = 30015", "port = true"),
            CONFIG.replace("port = 30015", "port = 0"),
            CONFIG.replace("port = 30015", "port = 65536"),
            CONFIG.replace('user = "reader"\n', ""),
        ):
            with self.subTest(config=config):
                Path("systems.toml").write_text(config, encoding="utf-8")
                code, output, errors = self.run_cli("PRD", "consulta.sql")
                self.assertEqual(code, 1)
                self.assertEqual(output, "")
                self.assertTrue(errors)
                self.assertNotIn("secret-for-test", errors)
                self.connect.assert_not_called()

    def test_empty_query_does_not_connect(self):
        Path("consulta.sql").write_text(" \n\t", encoding="utf-8")
        code, _, errors = self.run_cli("PRD", "consulta.sql")
        self.assertEqual(code, 1)
        self.assertIn("vazio", errors)
        self.connect.assert_not_called()

    def test_connection_error_does_not_leak_credentials(self):
        self.connect.side_effect = dbapi.Error("secret-for-test")
        code, output, errors = self.run_cli("PRD", "consulta.sql")
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertIn("conectar", errors)
        self.assertNotIn("secret-for-test", errors)

    def test_query_error_closes_resources_without_leaking_sql(self):
        self.cursor.execute.side_effect = dbapi.Error("secret-for-test")
        code, output, errors = self.run_cli("PRD", "consulta.sql")
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertTrue(errors)
        self.assertNotIn("secret-for-test", errors)
        self.cursor.close.assert_called_once()
        self.connection.close.assert_called_once()

    def test_cursor_creation_failure_closes_connection(self):
        self.connection.cursor.side_effect = dbapi.Error("cursor failed")
        code, _, errors = self.run_cli("PRD", "consulta.sql")
        self.assertEqual(code, 1)
        self.assertTrue(errors)
        self.connection.close.assert_called_once()

    def test_cursor_close_failure_still_closes_connection(self):
        self.cursor.close.side_effect = dbapi.Error("close failed")
        code, _, errors = self.run_cli("PRD", "consulta.sql")
        self.assertEqual(code, 1)
        self.assertTrue(errors)
        self.connection.close.assert_called_once()

    def test_fetch_error_closes_resources(self):
        self.cursor.__iter__.side_effect = dbapi.Error("read failed")
        code, _, errors = self.run_cli("PRD", "consulta.sql")
        self.assertEqual(code, 1)
        self.assertTrue(errors)
        self.cursor.close.assert_called_once()
        self.connection.close.assert_called_once()

    def test_statement_without_result_set_is_reported(self):
        self.cursor.description = None
        code, _, errors = self.run_cli("PRD", "consulta.sql")
        self.assertEqual(code, 1)
        self.assertTrue(errors)
        self.connection.close.assert_called_once()

    def test_missing_arguments_show_usage_without_connecting(self):
        code, _, errors = self.run_cli()
        self.assertEqual(code, 2)
        self.assertIn("usage:", errors)
        self.connect.assert_not_called()

    def test_help_does_not_connect(self):
        code, output, errors = self.run_cli("--help")
        self.assertEqual(code, 0)
        self.assertIn("systems.toml", output)
        self.assertEqual(errors, "")
        self.connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
