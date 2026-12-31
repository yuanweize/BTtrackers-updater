import json
import subprocess
import sys
import threading
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


class CliFixtureTests(unittest.TestCase):
    def test_config_and_rpc_cli(self):
        old = "https://local.example.invalid/announce"
        new = "udp://tracker.example.invalid:6969/announce"
        self.calls = []
        calls = self.calls

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write((new + "\n" + new + "\nhttps://bad:90000/\n").encode())

            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append(req)
                if req["method"] == "aria2.getVersion":
                    result = {"version": "fixture"}
                elif req["method"] == "aria2.getGlobalOption":
                    result = {"bt-tracker": old}
                elif req["method"] == "aria2.changeGlobalOption":
                    result = "OK"
                else:
                    self.send_error(400)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": result}).encode())

        http = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=http.serve_forever)
        thread.start()
        self.addCleanup(http.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)
        url = "http://127.0.0.1:" + str(http.server_port)
        script = Path(__file__).resolve().parents[1] / "update_bt_trackers.py"
        with tempfile.TemporaryDirectory() as temp:
            conf = Path(temp) / "aria2.conf"
            conf.write_text("bt-tracker=" + old + "\n")
            settings = Path(temp) / "settings.json"
            settings.write_text(json.dumps({
                "aria2_conf_path": str(conf), "log_file": None,
                "tracker_sources": [url + "/trackers.txt"], "rpc": {
                    "enabled": True, "url": url, "secret": "fixture-only"
                }, "fallback_to_config": False
            }))
            prefix = [sys.executable, str(script), "-c", str(settings)]
            subprocess.run(prefix + ["--dry-run"], check=True, capture_output=True)
            self.assertEqual(conf.read_text(), "bt-tracker=" + old + "\n")
            self.assertFalse(any(call["method"] == "aria2.changeGlobalOption" for call in calls))
            calls.clear()
            subprocess.run(prefix, check=True, capture_output=True)
            expected = "bt-tracker=" + old + "," + new + "\n"
            self.assertEqual(conf.read_text(), expected)
            self.assertFalse(any(call["method"] == "aria2.changeGlobalOption" for call in calls))
            calls.clear()
            subprocess.run(prefix + ["--update-mode", "rpc"], check=True, capture_output=True)
            self.assertEqual(conf.read_text(), expected)
            self.assertEqual(calls[-1]["method"], "aria2.changeGlobalOption")
            self.assertEqual(calls[-1]["params"], ["token:fixture-only", {"bt-tracker": old + "," + new}])


if __name__ == "__main__":
    unittest.main()
