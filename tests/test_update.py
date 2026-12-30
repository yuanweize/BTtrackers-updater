import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from update_bt_trackers import (
    Config, Aria2RPC, is_valid_tracker, update_bt_trackers_config_only,
    update_bt_trackers_via_rpc, main,
)


class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.conf = Path(self.temp.name) / "aria2.conf"
        self.cfg = {"aria2_conf_path": str(self.conf), "backup_enabled": True}
        self.old = "https://example.invalid/announce"
        self.new = "udp://tracker.example.invalid:6969/announce"

    def tearDown(self):
        self.temp.cleanup()

    @patch("update_bt_trackers.fetch_trackers")
    def test_merge_crlf_multiple_lines_and_preserve_mode(self, fetch):
        second = "https://second.example.invalid/announce"
        raw = ("dir=/tmp\r\nbt-tracker=" + self.old + "\r\nbt-tracker=" + second + "\r\n").encode()
        self.conf.write_bytes(raw)
        self.conf.chmod(0o640)
        fetch.return_value = [self.new]
        self.assertTrue(update_bt_trackers_config_only(self.cfg))
        result = self.conf.read_bytes()
        self.assertEqual(result.count(b"bt-tracker="), 1)
        self.assertIn(self.old.encode(), result)
        self.assertIn(second.encode(), result)
        self.assertIn(self.new.encode(), result)
        self.assertTrue(result.startswith(b"dir=/tmp\r\n"))
        self.assertEqual(stat.S_IMODE(self.conf.stat().st_mode), 0o640)
        backup = Path(str(self.conf) + ".bak")
        self.assertEqual(backup.read_bytes(), raw)
        self.assertTrue(update_bt_trackers_config_only(self.cfg))
        self.assertEqual(backup.read_bytes(), raw)

    @patch("update_bt_trackers.fetch_trackers")
    def test_append_missing_newline(self, fetch):
        self.conf.write_text("dir=/tmp")
        fetch.return_value = [self.new]
        self.assertTrue(update_bt_trackers_config_only(self.cfg))
        self.assertEqual(self.conf.read_text(), "dir=/tmp\nbt-tracker=" + self.new + "\n")

    @patch("update_bt_trackers.fetch_trackers")
    def test_no_fetch_no_write_or_backup(self, fetch):
        self.conf.write_text("dir=/tmp")
        fetch.return_value = []
        self.assertFalse(update_bt_trackers_config_only(self.cfg))
        self.assertEqual(self.conf.read_text(), "dir=/tmp")
        self.assertFalse(Path(str(self.conf) + ".bak").exists())

    @patch("update_bt_trackers.fetch_trackers")
    def test_backup_failure_preserves_config(self, fetch):
        self.conf.write_text("dir=/tmp")
        fetch.return_value = [self.new]
        self.cfg["backup_suffix"] = ""
        self.assertFalse(update_bt_trackers_config_only(self.cfg))
        self.assertEqual(self.conf.read_text(), "dir=/tmp")

    @patch("update_bt_trackers.fetch_trackers")
    def test_failed_replace_preserves_original(self, fetch):
        self.conf.write_text("dir=/tmp")
        self.cfg["backup_enabled"] = False
        fetch.return_value = [self.new]
        with patch("update_bt_trackers.os.replace", side_effect=OSError("test")):
            self.assertFalse(update_bt_trackers_config_only(self.cfg))
        self.assertEqual(self.conf.read_text(), "dir=/tmp")
        self.assertFalse(list(self.conf.parent.glob(".tracker-*")))

    @patch("update_bt_trackers.fetch_trackers")
    def test_preserve_symlink(self, fetch):
        target = self.conf.with_name("target.conf")
        target.write_text("dir=/tmp")
        self.conf.symlink_to(target)
        fetch.return_value = [self.new]
        self.assertTrue(update_bt_trackers_config_only(self.cfg))
        self.assertTrue(self.conf.is_symlink())
        self.assertIn(self.new, target.read_text())

    def test_url_validation(self):
        for url in (self.old, self.new, "https://[::1]:443/announce"):
            self.assertTrue(is_valid_tracker(url), url)
        for url in ("http://", "udp://host/announce", "https://x:99999/", "http://x,a",
                    "https://user:pass@host/announce", "https://host/a b", "http://[xyz", "ftp://host"):
            self.assertFalse(is_valid_tracker(url), url)

    def test_invalid_config_fails_and_partial_rpc_merges(self):
        self.conf.write_text("{")
        with self.assertRaises(ValueError):
            Config(str(self.conf))
        self.conf.write_text(json.dumps({"rpc": {"enabled": True}}))
        self.assertTrue(Config(str(self.conf)).get("rpc")["verify_ssl"])

    def test_rpc_get_error_does_not_update(self):
        with patch("update_bt_trackers.Aria2RPC") as client:
            client.return_value.test_connection.return_value = True
            client.return_value.get_bt_tracker.side_effect = ValueError("RPC read failed")
            self.assertFalse(update_bt_trackers_via_rpc({"rpc": {"enabled": True}}))
            client.return_value.update_bt_tracker.assert_not_called()

    def test_rpc_id_and_result_validation(self):
        client = Aria2RPC({"secret": "fixture"})
        params = [{"bt-tracker": self.new}]
        self.assertEqual(client._build_request("x", params)["params"][0], "token:fixture")
        self.assertEqual(len(params), 1)
        with patch("update_bt_trackers.requests.post") as post:
            def fixture(url, **kwargs):
                response = Mock(status_code=200)
                response.json.return_value = {"jsonrpc": "2.0", "id": kwargs["json"]["id"], "result": "OK"}
                return response
            post.side_effect = fixture
            self.assertTrue(client.update_bt_tracker([self.new]))
        with patch.object(client, "change_global_option", return_value=None):
            self.assertFalse(client.update_bt_tracker([self.new]))

    def test_cli_rpc_failure_exit_status(self):
        self.conf.write_text(json.dumps({"rpc": {"enabled": False}, "log_file": None}))
        with patch("sys.argv", ["update_bt_trackers.py", "-c", str(self.conf), "--test-rpc"]):
            with self.assertRaises(SystemExit) as exc:
                main()
            self.assertEqual(exc.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
