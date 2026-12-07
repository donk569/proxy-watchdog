import runpy
import threading
import unittest
from pathlib import Path


watchdog = runpy.run_path(str(Path(__file__).resolve().parents[1] / "proxy-watchdog.py"))


class MockClash:
    def __init__(self, delays, retests=None):
        self.group = {"name": "选择组", "now": next(iter(delays)), "all": list(delays)}
        self.delays = delays
        self.retests = retests or {}
        self.initial_batches = []
        self.switches = []

    def test_nodes(self, names, stop, *, current=None):
        if current is not None:
            self.initial_batches.append(set(names) - {current})
            return {name: self.delays[name] for name in names}
        return {name: self.retests.get(name, self.delays[name]) for name in names}

    def get_group(self, name):
        return self.group

    def switch_proxy(self, name, target):
        self.group["now"] = target
        self.switches.append(target)
        return True


class NullLogger:
    def log(self, message):
        pass


class SwitchPolicyTests(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        self.scans = {}

    def check(self, api, history=None, dry_run=False):
        proxies = {name: {"history": [{"delay": delay}]} for name, delay in (history or {}).items()}
        watchdog["check_group"](
            api, api.group, proxies, set(), self.stop, NullLogger(), lambda *_: None,
            dry_run, self.scans,
        )

    def test_switches_below_120_and_ignores_region(self):
        api = MockClash({"日本 A": 90, "新加坡 A": 78, "日本 B": 81, "香港 A": 78})
        self.check(api)
        self.assertEqual(api.switches, ["新加坡 A"])
        self.check(api)
        self.assertEqual(api.switches, ["新加坡 A"])

    def test_switches_to_fastest_even_when_all_are_above_120(self):
        api = MockClash({"当前": 260, "节点 A": 244, "节点 B": 251})
        self.check(api)
        self.assertEqual(api.switches, ["节点 A"])

    def test_confirmation_rejects_a_spike_or_timeout(self):
        api = MockClash(
            {"当前": 100, "抖动": 72, "失败": 74, "稳定": 85},
            {"抖动": 101, "失败": None, "稳定": 88},
        )
        self.check(api)
        self.assertEqual(api.switches, ["稳定"])

    def test_replaces_timeout_only_when_a_candidate_is_confirmed(self):
        api = MockClash({"当前": None, "候选": None})
        self.check(api)
        self.assertEqual(api.switches, [])
        api.delays["候选"] = 345
        self.check(api, dry_run=True)
        self.assertEqual(api.switches, [])
        self.check(api)
        self.assertEqual(api.switches, ["候选"])

    def test_rolls_through_the_entire_group_after_switching(self):
        delays = {"当前": 110, "历史最佳": 90, **{f"节点 {i:02}": 110 for i in range(60)}}
        delays["节点 59"] = 67
        api = MockClash(delays)
        history = {"历史最佳": 71}
        for _ in range(32):
            self.check(api, history)
            if api.group["now"] == "节点 59":
                break
        self.assertEqual(api.switches, ["历史最佳", "节点 59"])
        self.assertTrue(all(len(batch) <= 3 for batch in api.initial_batches))
        self.assertTrue(set(delays) - {"当前"} <= set.union(*api.initial_batches))

    def test_current_and_candidate_probes_share_the_concurrency_budget(self):
        barrier = threading.Barrier(3, timeout=3)
        started = set()
        lock = threading.Lock()

        class ConcurrentClash(watchdog["ClashAPI"]):
            def test_delay(self, name):
                with lock:
                    first = name not in started
                    started.add(name)
                if first and name in ("当前", "候选 A", "候选 B"):
                    barrier.wait()
                return 95

        api = ConcurrentClash("http://127.0.0.1", "")
        self.addCleanup(api.session.close)
        observed = api.test_nodes(["当前", "候选 A", "候选 B", "候选 C"], self.stop, current="当前")
        self.assertEqual(list(observed.values()), [95] * 4)


if __name__ == "__main__":
    unittest.main()
