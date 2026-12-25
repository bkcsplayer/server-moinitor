"""Self-check for capabilities_for (truth table). Run: python agent/test_collect_linux.py"""
import importlib.util
import os
from pathlib import Path
from unittest import mock

_spec = importlib.util.spec_from_file_location(
    "collect_linux", Path(__file__).resolve().parent / "collect-linux.py"
)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)

ALL_FALSE = {"reboot": False, "shutdown": False, "system_update": False, "runtime_update": False}


def test_root_with_apt_declares_everything() -> None:
    assert mod.capabilities_for(True, True) == {
        "reboot": True, "shutdown": True, "system_update": True, "runtime_update": True,
    }


def test_root_without_apt_only_loses_system_update() -> None:
    assert mod.capabilities_for(True, False) == {
        "reboot": True, "shutdown": True, "system_update": False, "runtime_update": True,
    }


def test_unprivileged_declares_nothing() -> None:
    assert mod.capabilities_for(False, True) == ALL_FALSE
    assert mod.capabilities_for(False, False) == ALL_FALSE


def test_parse_gpu() -> None:
    assert mod.parse_gpu("NVIDIA GeForce RTX 5070 Ti, 24.48, 0, 18, 16303\n") == {
        "name": "NVIDIA GeForce RTX 5070 Ti", "temp": 24, "util_pct": 0,
        "mem_used": "18 MiB", "mem_total": "16303 MiB",
    }
    assert mod.parse_gpu("") is None
    assert mod.parse_gpu("NVIDIA GB10, 40, 0, [N/A], [N/A]") is None


def test_runtimes_start_no_python() -> None:
    started = []
    with mock.patch.object(mod, "_probe_cmd", lambda name, command, manager: started.append(command[0])):
        found = mod.collect_runtimes()
    assert found[0]["id"] == "python" and not {"python3", "pip3"} & set(started)


def _run_main(actions: str) -> tuple[dict, list]:
    sent, claimed = [], []
    stubs = {name: lambda: [] for name in (
        "collect_pools", "collect_disks", "collect_runtimes", "collect_containers",
        "collect_services", "collect_network", "collect_logs")}
    stubs.update(collect_system=dict, collect_gpu=lambda: None, ensure_nezha_agent=lambda: None,
                 maybe_apply_patches=lambda: None, can_sudo=lambda: True,
                 http_json=lambda url, token, payload: sent.append(payload) or {"status": "ok"},
                 process_actions=lambda *args: claimed.append(args))
    env = {"MONITOR_URL": "http://x/api/ingest", "MONITOR_TOKEN": "t",
           "MONITOR_SERVER_KEY": "k", "MONITOR_ACTIONS": actions}
    with mock.patch.multiple(mod, **stubs), mock.patch.dict(os.environ, env):
        assert mod.main() == 0
    return sent[0], claimed


def test_actions_off_declares_and_claims_nothing() -> None:
    payload, claimed = _run_main("off")
    assert payload["capabilities"] == ALL_FALSE and claimed == []


def test_actions_default_still_claims() -> None:
    payload, claimed = _run_main("")
    assert payload["capabilities"]["reboot"] is True and len(claimed) == 1


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    assert len(tests) >= 3, tests
    for name, fn in tests:
        fn()
        print(f"PASS {name}")
    print("all checks passed")
