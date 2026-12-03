"""Self-check for collect-macos.py. Run: python agent/test_collect_macos.py

Synthetic fixtures only; must stay valid on Python 3.9.
"""

from __future__ import annotations

import importlib.util
import pathlib
import re
import types

_PATH = pathlib.Path(__file__).resolve().parent / "collect-macos.py"
_spec = importlib.util.spec_from_file_location("collect_macos", _PATH)
mac = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mac)


def test_read_only_by_construction():
    assert mac.CAPABILITIES == {
        "reboot": False,
        "shutdown": False,
        "system_update": False,
        "runtime_update": False,
    }
    src = _PATH.read_text(encoding="utf-8")
    for word in ("/api/actions", "claim", "execute_action", "sudo", "Popen"):
        assert word not in src, word
    rest = re.sub(r"[\"'](reboot|shutdown)[\"']", "", src)
    assert "reboot" not in rest, "reboot"
    assert "shutdown" not in rest, "shutdown"


FIXTURE_VM_STAT = """\
Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               1000.
Pages active:                             5000.
Pages inactive:                           2000.
Pages speculative:                         100.
Pages throttled:                             0.
Pages wired down:                         3000.
"Translation faults":                    99999.
"""


def test_mem_available_sums_free_speculative_inactive():
    assert mac.mem_available_bytes(FIXTURE_VM_STAT) == 50790400


def test_mem_available_degrades_to_fallback_or_zero():
    headerless = "".join(FIXTURE_VM_STAT.splitlines(keepends=True)[1:])
    assert mac.mem_available_bytes(headerless, page_size_fallback=4096) == 12697600
    assert mac.mem_available_bytes(headerless) == 0
    assert mac.mem_available_bytes("") == 0
    assert mac.mem_available_bytes("garbage\nPages free: lots.\n") == 0
    assert mac.mem_available_bytes(FIXTURE_VM_STAT, page_size_fallback=4096) == 50790400


FIXTURE_MOUNT = """\
/dev/disk3s1s1 on / (apfs, sealed, local, read-only, journaled)
devfs on /dev (devfs, local, nobrowse)
/dev/disk3s6 on /System/Volumes/VM (apfs, local, noexec, journaled, noatime, nobrowse)
/dev/disk3s2 on /System/Volumes/Preboot (apfs, local, journaled, nobrowse)
/dev/disk3s4 on /System/Volumes/Update (apfs, local, journaled, nobrowse)
/dev/disk1s2 on /System/Volumes/xarts (apfs, local, noexec, journaled, noatime, nobrowse)
/dev/disk1s1 on /System/Volumes/iSCPreboot (apfs, local, journaled, nobrowse)
/dev/disk1s3 on /System/Volumes/Hardware (apfs, local, journaled, nobrowse)
/dev/disk3s5 on /System/Volumes/Data (apfs, local, journaled, nobrowse, protect)
map auto_home on /System/Volumes/Data/home (autofs, automounted, nobrowse)
/dev/disk4s1 on /Volumes/Backup (apfs, local, journaled)
"""


def test_parse_mount_keeps_only_dev_entries():
    assert mac.parse_mount(FIXTURE_MOUNT) == [
        ("/dev/disk3s1s1", "/", "apfs"),
        ("/dev/disk3s6", "/System/Volumes/VM", "apfs"),
        ("/dev/disk3s2", "/System/Volumes/Preboot", "apfs"),
        ("/dev/disk3s4", "/System/Volumes/Update", "apfs"),
        ("/dev/disk1s2", "/System/Volumes/xarts", "apfs"),
        ("/dev/disk1s1", "/System/Volumes/iSCPreboot", "apfs"),
        ("/dev/disk1s3", "/System/Volumes/Hardware", "apfs"),
        ("/dev/disk3s5", "/System/Volumes/Data", "apfs"),
        ("/dev/disk4s1", "/Volumes/Backup", "apfs"),
    ]


def test_pools_merge_apfs_volumes_into_one_pool_per_container():
    MOUNTS = [
        ("/dev/disk3s1s1", "/", "apfs"),
        ("/dev/disk3s6", "/System/Volumes/VM", "apfs"),
        ("/dev/disk3s5", "/System/Volumes/Data", "apfs"),
        ("/dev/disk1s2", "/System/Volumes/xarts", "apfs"),
        ("/dev/disk4s1", "/Volumes/Backup", "apfs"),
    ]
    CONTAINER = types.SimpleNamespace(f_frsize=4096, f_blocks=100_000_000, f_bavail=25_000_000, f_bfree=1)
    STATVFS = {
        "/": CONTAINER,
        "/System/Volumes/VM": CONTAINER,
        "/System/Volumes/Data": CONTAINER,
        "/System/Volumes/xarts": types.SimpleNamespace(f_frsize=4096, f_blocks=128_000, f_bavail=100_000, f_bfree=1),
        "/Volumes/Backup": types.SimpleNamespace(f_frsize=4096, f_blocks=50_000_000, f_bavail=40_000_000, f_bfree=1),
    }
    assert mac.pools_from_mounts(MOUNTS, statvfs=lambda path: STATVFS[path]) == [
        {"name": "/", "fstype": "apfs", "total_bytes": 409_600_000_000, "used_bytes": 307_200_000_000,
         "free_bytes": 102_400_000_000, "used_pct": 75, "size": "409.6 GB", "used": "307.2 GB", "free": "102.4 GB"},
        {"name": "/Volumes/Backup", "fstype": "apfs", "total_bytes": 204_800_000_000, "used_bytes": 40_960_000_000,
         "free_bytes": 163_840_000_000, "used_pct": 20, "size": "204.8 GB", "used": "41.0 GB", "free": "163.8 GB"},
    ]


def test_pools_drop_system_only_containers():
    MOUNTS = [
        ("/dev/disk3s1s1", "/", "apfs"),
        ("/dev/disk2s1", "/System/Volumes/Update/SFR/mnt1", "apfs"),
        ("/dev/disk5s1", "/Volumes/External", "apfs"),
    ]
    BIG = types.SimpleNamespace(f_frsize=4096, f_blocks=10_000_000, f_bavail=5_000_000, f_bfree=1)
    names = [pool["name"] for pool in mac.pools_from_mounts(MOUNTS, statvfs=lambda path: BIG)]
    assert names == ["/", "/Volumes/External"], names


FIXTURE_NETSTAT = """\
Name       Mtu   Network       Address            Ipkts Ierrs     Ibytes    Opkts Oerrs     Obytes  Coll
lo0        16384 <Link#1>                        100000     0   50000000   100000     0   50000000     0
lo0        16384 127           127.0.0.1         100000     -   50000000   100000     -   50000000     -
en0        1500  <Link#6>      02:00:00:00:00:01 2000000     0 1234567890  1500000     0  987654321     0
en0        1500  192.0.2       192.0.2.10        2000000     - 1234567890  1500000     - 987654321     -
utun4      1380  <Link#21>                          3000     0     400000     2000     0     300000     0
utun3      1380  <Link#20>                             0     0          0        0     0          0     0
awdl0      1500  <Link#12>     02:00:00:00:00:02      500     0      60000      400     0      50000     0
bridge0    1500  <Link#14>     02:00:00:00:00:03        0     0          0        0     0          0     0
"""


def test_netstat_uses_right_anchored_columns_and_drops_noise():
    assert [(i["name"], i["rx_bytes"], i["tx_bytes"]) for i in mac.parse_netstat_ib(FIXTURE_NETSTAT)] == [
        ("en0", 1234567890, 987654321),
        ("utun4", 400000, 300000),
    ]


def test_disk_from_info_physical_disk():
    info = {
        "VirtualOrPhysical": "Physical",
        "DeviceNode": "/dev/disk0",
        "MediaName": "APPLE SSD TEST0512 Media",
        "TotalSize": 500277792768,
        "SMARTStatus": "Verified",
    }
    assert mac.disk_from_info(info) == {
        "device": "/dev/disk0",
        "model": "APPLE SSD TEST0512",
        "size": "500.3 GB",
        "size_bytes": 500277792768,
        "used_pct": None,
        "temp": None,
        "health": "healthy",
    }


def test_disk_from_info_rejects_virtual_and_maps_smart():
    assert mac.disk_from_info({"VirtualOrPhysical": "Virtual", "DeviceNode": "/dev/disk3", "TotalSize": 1}) is None
    assert mac.disk_from_info({}) is None
    unknown_whole = {
        "VirtualOrPhysical": "Unknown",
        "WholeDisk": True,
        "DeviceNode": "/dev/disk0",
        "MediaName": "APPLE SSD AP0512Z",
        "TotalSize": 1000000000,
    }
    assert mac.disk_from_info(unknown_whole)["model"] == "APPLE SSD AP0512Z"
    unknown_container = {
        "VirtualOrPhysical": "Unknown",
        "WholeDisk": True,
        "APFSPhysicalStores": [{}],
        "DeviceNode": "/dev/disk3",
        "TotalSize": 1,
    }
    assert mac.disk_from_info(unknown_container) is None
    unknown_partition = {"VirtualOrPhysical": "Unknown", "WholeDisk": False, "DeviceNode": "/dev/disk0s1", "TotalSize": 1}
    assert mac.disk_from_info(unknown_partition) is None
    base = {"VirtualOrPhysical": "Physical", "DeviceNode": "/dev/disk4", "MediaName": "USB TEST Media", "TotalSize": 1000000000}
    assert mac.disk_from_info({**base, "SMARTStatus": "Not Supported"})["health"] is None
    assert mac.disk_from_info(base)["health"] is None
    assert mac.disk_from_info({**base, "SMARTStatus": "Failing"})["health"] == "Failing"


FIXTURE_LAUNCHCTL = (
    "PID\tStatus\tLabel\n"
    "123\t0\tcom.example.running\n"
    "-\t78\tcom.example.crashed\n"
    "-\t0\tcom.example.idle\n"
)


def test_launchctl_list_parses_pid_and_status():
    assert mac.parse_launchctl_list(FIXTURE_LAUNCHCTL) == {
        "com.example.running": ("123", "0"),
        "com.example.crashed": ("-", "78"),
        "com.example.idle": ("-", "0"),
    }


FIXTURE_IFCONFIG = """\
lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\toptions=1203<RXCSUM,TXCSUM,TXSTATUS,SW_TIMESTAMP>
\tinet 127.0.0.1 netmask 0xff000000
\tinet6 ::1 prefixlen 128
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tether 02:00:00:00:00:01
\tinet6 fe80::1%en0 prefixlen 64 secured scopeid 0xc
\tinet 192.0.2.10 netmask 0xffffff00 broadcast 192.0.2.255
utun4: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1280
\tinet 100.64.0.7 --> 100.64.0.7 netmask 0xffffffff
"""


def test_ifconfig_ips_skip_loopback_and_cap_at_six():
    assert mac.parse_ifconfig_ips(FIXTURE_IFCONFIG) == ["192.0.2.10", "100.64.0.7"]
    many = "".join(f"\tinet 192.0.2.{i} netmask 0xffffff00\n" for i in range(1, 9))
    assert mac.parse_ifconfig_ips(many) == [
        "192.0.2.1",
        "192.0.2.2",
        "192.0.2.3",
        "192.0.2.4",
        "192.0.2.5",
        "192.0.2.6",
    ]


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    assert len(tests) >= 10, f"expected >= 10 tests, found {len(tests)}"
    for name, fn in tests:
        fn()
        print(f"PASS {name}")
    print("all checks passed")
