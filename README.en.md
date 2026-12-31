# BTtrackers-updater

[简体中文](README.md) | English

A Python utility that retrieves public tracker lists, validates URLs and merges them into **aria2**'s existing tracker configuration without losing custom entries. It does not directly configure qBittorrent.

![Source-derived update flow](docs/flow.svg)

## Quick start

```bash
git clone https://github.com/yuanweize/BTtrackers-updater.git
cd BTtrackers-updater
python3 -m venv .venv
. .venv/bin/activate
python -m pip install requests
cp config.json config.local.json
chmod 600 config.local.json
# Edit config.local.json for your aria2 configuration path and tracker sources.
python update_bt_trackers.py -c config.local.json --dry-run
python update_bt_trackers.py -c config.local.json
```

The optional Linux installer writes system paths and sets up cron. Review it before running as root; do not pipe remote scripts into a root shell. The installer itself is not covered by the isolated unit tests.

| Mode | Behavior |
| --- | --- |
| `config` | Merge and deduplicate existing/new entries; replace the configuration atomically. |
| `rpc` | Update the aria2 global RPC option only (optional configured fallback). |
| `hybrid` | Attempt both operations, report each result separately; succeeds if at least one succeeds. |

Keep backups enabled; if a requested backup cannot be created, the configuration is not changed. The backup is stored beside the resolved configuration target. The updater requires write permission to the parent directory and should own the target file with its group (or be permitted to preserve its owner and group). On Linux, extended attributes including POSIX access ACLs are copied and verified for both the backup and replacement. If preservation fails, the original configuration is not replaced. No-change runs preserve the previous backup. Invalid JSON configuration fails instead of silently falling back to defaults.

## RPC connection

Enable the aria2 RPC service locally with `rpc-listen-all=false` and a secret. In `config.local.json`, set `rpc.enabled` to true, provide `rpc.url` and `rpc.secret`, and choose the desired mode. Keep the config file private. Use HTTPS or a trusted tunnel for remote RPC; HTTP sends the secret in plaintext. Do not copy real secrets into issue reports or process command lines.

```bash
python update_bt_trackers.py -c config.local.json --test-rpc
python update_bt_trackers.py -c config.local.json --update-mode rpc
```

RPC updates affect the global option; whether already running downloads consume new options depends on aria2 behavior. Preview currently compares local file contents only and does not send an RPC mutation.

## Verification

```bash
python -m unittest discover -s tests -v
```

Tests use temporary files and fixture RPC responses, not a production instance. See the [Chinese guide](README.md) for all CLI options and scheduling details.

MIT License.
