"""Self-check for capabilities_for (truth table). Run: python agent/test_collect_linux.py"""
import importlib.util
from pathlib import Path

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


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    assert len(tests) >= 3, tests
    for name, fn in tests:
        fn()
        print(f"PASS {name}")
    print("all checks passed")
