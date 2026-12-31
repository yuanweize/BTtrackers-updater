import json
import os
import stat
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from update_bt_trackers import (
    Config, Aria2RPC, is_valid_tracker, _preserve_access_metadata, update_bt_trackers_config_only,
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
    def test_noop_reports_race(self, fetch):
        self.conf.write_text("bt-tracker=" + self.old + "\n")
        def concurrent_edit(_config):
            self.conf.write_text("dir=/tmp\n")
            return [self.old]
        fetch.side_effect = concurrent_edit
        self.assertFalse(update_bt_trackers_config_only(self.cfg))
        self.assertEqual(self.conf.read_text(), "dir=/tmp\n")
        self.assertFalse(Path(str(self.conf) + ".bak").exists())

    @patch("update_bt_trackers.fetch_trackers")
    def test_xattr_copy_failure_preserves_config(self, fetch):
        self.conf.write_text("dir=/tmp\n")
        self.cfg["backup_enabled"] = False
        fetch.return_value = [self.new]
        attr = "system.posix_acl_access"
        with patch("update_bt_trackers.os.listxattr", create=True,
                   side_effect=lambda path: [attr] if Path(path).resolve() == self.conf.resolve() else []), \
                patch("update_bt_trackers.os.getxattr", return_value=b"fixture", create=True), \
                patch("update_bt_trackers.os.setxattr", side_effect=PermissionError("fixture"), create=True):
            self.assertFalse(update_bt_trackers_config_only(self.cfg))
        self.assertEqual(self.conf.read_text(), "dir=/tmp\n")
        self.assertFalse(list(self.conf.parent.glob(".tracker-*")))

    def test_xattr_preservation_call_and_verify(self):
        self.conf.write_text("fixture")
        target = self.conf.with_name("target")
        target.write_text("fixture updated")
        attr = "system.posix_acl_access"
        inherited = "user.default"
        attrs = {str(self.conf): {attr: b"acl", "user.example": b"metadata"},
                 str(target): {inherited: b"extra"}}
        with patch("update_bt_trackers.os.listxattr", create=True,
                   side_effect=lambda path: list(attrs[str(path)])), \
                patch("update_bt_trackers.os.getxattr", create=True,
                      side_effect=lambda path, name: attrs[str(path)][name]), \
                patch("update_bt_trackers.os.setxattr", create=True,
                      side_effect=lambda path, name, value: attrs[str(path)].update({name: value})), \
                patch("update_bt_trackers.os.removexattr", create=True,
                      side_effect=lambda path, name: attrs[str(path)].pop(name)):
            _preserve_access_metadata(self.conf, target)
        self.assertEqual(attrs[str(target)], attrs[str(self.conf)])

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "setxattr"),
                         "Linux POSIX ACL integration")
    @patch("update_bt_trackers.fetch_trackers")
    def test_linux_acl_and_xattrs_survive_backups_and_replacement(self, fetch):
        self.conf.write_text("dir=/tmp\n")
        # Linux POSIX ACL xattr format: user_obj, named user, group_obj, mask, other.
        named_uid = 65534 if os.getuid() != 65534 else 65533
        acl = struct.pack("<I", 2) + b"".join(
            struct.pack("<HHI", tag, perms, ident) for tag, perms, ident in
            [(1, 6, 0xffffffff), (2, 4, named_uid), (4, 0, 0xffffffff),
             (16, 4, 0xffffffff), (32, 0, 0xffffffff)])
        try:
            os.setxattr(self.conf, "system.posix_acl_access", acl)
            os.setxattr(self.conf, "user.fixture", b"fixture-data")
        except OSError as error:
            self.skipTest("Test filesystem cannot store fixture ACL: " + str(error))
        expected = {name: os.getxattr(self.conf, name) for name in os.listxattr(self.conf)}
        self.assertIn("system.posix_acl_access", expected)
        mode = stat.S_IMODE(self.conf.stat().st_mode)
        fetch.return_value = [self.new]
        self.assertTrue(update_bt_trackers_config_only(self.cfg))
        for path in (self.conf, Path(str(self.conf) + ".bak")):
            self.assertEqual({name: os.getxattr(path, name) for name in os.listxattr(path)}, expected)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)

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
        for variant in ("wrong_id", "missing_result", "bad_version", "not_object"):
            with self.subTest(variant=variant), patch("update_bt_trackers.requests.post") as post:
                def malformed(url, **kwargs):
                    response = Mock(status_code=200)
                    message = {"jsonrpc": "2.0", "id": kwargs["json"]["id"], "result": "OK"}
                    if variant == "wrong_id":
                        message["id"] = "other"
                    elif variant == "missing_result":
                        del message["result"]
                    elif variant == "bad_version":
                        message["jsonrpc"] = "1.0"
                    else:
                        message = ["OK"]
                    response.json.return_value = message
                    return response
                post.side_effect = malformed
                with self.assertRaises(ValueError):
                    client._make_request("aria2.changeGlobalOption", params)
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
