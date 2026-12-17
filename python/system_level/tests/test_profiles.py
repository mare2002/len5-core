"""Pure planning tests. No benchmark, trace generation or simulator execution."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
from unittest.mock import patch
from itertools import product
from pathlib import Path
import unittest

import yaml

from system_level.__main__ import main
from system_level.analysis import plan
from system_level.config import configure, load_config, variant_config
from system_level.profiles import resolve, display

CONFIG = Path(__file__).parents[1] / "config"


def layouts():
    return yaml.safe_load((CONFIG / "exit-layouts.yaml").read_text())


def effective(c):
    for name in c["architectures"]["enabled"]:
        f = variant_config(c, name, validate=False)["frontend"]
        f.pop("variants")
        yield f


class Profiles(unittest.TestCase):
    def test_frontend_counts_and_order(self):
        path = CONFIG / "profile-mixed.yaml"
        for modes, n in [(["ideal"], 1), (["branch_prediction"], 3), (["ideal", "branch_prediction"], 4)]:
            c = load_config(path, frontends=modes)
            self.assertEqual(len(plan({"work": (c, {})}, [0, 1])[2]), n*2)
            if n == 3:
                self.assertEqual([f["predictor"] for f in effective(c)], ["tage_len5", "gshare_len5", "tage_len5"])
        raw = layouts()
        raw["frontends"] = ["ideal"]
        raw["branch_prediction"] = {"sweep": {"nonsense": []}}
        self.assertEqual(next(effective(configure(raw)))["predictor"], "ideal")

    def test_profiles_and_dedup(self):
        raw = layouts()
        bp = raw["branch_prediction"]
        bp["defaults"]["l0"] = dict(entries=8, ways=8, pc_mode="fetch_start")
        bp["defaults"]["ras"] = dict(depth=4)
        bp["profiles"] = [dict(name="foo", l0=dict(storage="per_slot"), l1=dict(storage="single_exit")),
                          dict(name="off", enabled=False)]
        info = {}
        c = resolve(raw, info=info)
        self.assertEqual((len(info["skipped"]), info["skipped"][0][1], info["profiles"]), (1, "foo", 4))
        self.assertTrue(c["architectures"]["enabled"][0].startswith("basic_block_ooo_commit@bp.foo."))
        bp["profiles"][0]["ras"] = dict(depth=8)
        runs = list(effective(configure(raw)))
        self.assertEqual([f["ras"]["depth"] for f in runs], [8, 4, 4, 4, 4])
        self.assertTrue(all(f["l0_btb"]["ways"] == 8 and f["l0_pc_mode"] == "fetch_start" for f in runs))
        self.assertEqual([f["l1_btb"]["layout"] for f in runs[1:]], ["single", "per_slot"]*2)
        bp.pop("sweep")
        bp["profiles"].append(deepcopy(bp["profiles"][0]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            configure(raw)
        bp["profiles"] = bp["profiles"][1:2]
        with self.assertRaisesRegex(ValueError, "enabled"):
            configure(raw)

    def test_sweep_equals_manual(self):
        raw = layouts()
        four = list(effective(configure(raw)))
        self.assertEqual(len(four), 4)
        raw["frontends"].append("ideal")
        self.assertEqual(len(list(effective(configure(raw)))), 5)
        raw["frontends"].pop()
        bp = raw["branch_prediction"]
        axes = bp.pop("sweep")
        bp["profiles"] = [dict(name=f"manual{i}", l0=dict(storage=a), l1=dict(storage=b))
                          for i, (a, b) in enumerate(product(*axes.values()))]
        self.assertEqual(four, list(effective(configure(raw))))
        del bp["profiles"]
        axes.update({"predictor.ways": [1, 2, 4], "predictor.policy": ["longest", "tier", "confidence"]})
        bp["sweep"] = axes
        cfg = configure(raw)
        self.assertEqual(len(set(cfg["architectures"]["enabled"])), 36)
        for f, (_, _, ways, policy) in zip(effective(cfg), product(*axes.values()), strict=True):
            self.assertEqual([b["entries"] for b in f["tage"]["tables"]], bp["defaults"]["sets"])
            self.assertEqual((f["tage"]["exit_tage_ways"], f["tage"]["exit_tage_policy"]), (ways, policy))

    def test_retarget_cli_and_keys(self):
        path = CONFIG / "exit-retarget.yaml"
        cfg = load_config(path)
        self.assertEqual(len(plan({"dry": (cfg, {})}, [42])[2]), 3)
        self.assertEqual([f["tage"]["exit_tage_retarget_policy"] for f in effective(cfg)],
                         ["conservative", "balanced", "aggressive"])
        with self.assertRaisesRegex(ValueError, "overlaps"):
            load_config(path, exit_options={"retarget_policy": "balanced"})
        raw = layouts()
        bp = raw["branch_prediction"]
        bp["defaults"].pop("sets")
        bp["sweep"] = {"sets": [[64]*6, [128]*6], "predictor.pc_mode": ["bundle", "fetch_start"]}
        cfg = configure(raw)
        self.assertEqual(len(set(cfg["architectures"]["enabled"])), 4)
        self.assertEqual(len({display(a.split("@")[1]) for a in cfg["architectures"]["enabled"]}), 4)

    def test_cli_dry_plan_and_limits(self):
        args = ["system_level", "--dry-run", "--config", str(CONFIG / "profile-mixed.yaml"),
                "--frontends", "ideal", "branch_prediction", "--exit-tage-ways", "4",
                "--exit-tage-policy", "tier", "--exit-tage-retarget-policy", "aggressive",
                "--seeds", "42", "43", "--backends", "normal_ooo", "basic_block_ooo_commit"]
        stream = StringIO()
        with patch("system_level.__main__.experiments", side_effect=AssertionError), redirect_stdout(stream):
            with patch("sys.argv", args):
                main()
            self.assertIn("Jobs 16", stream.getvalue())
            self.assertIn('"exit_tage_ways": 4', stream.getvalue())
            self.assertIn("exit.aggressive", stream.getvalue())
            with patch("sys.argv", args+["--max-runs", "15"]), redirect_stderr(StringIO()):
                with self.assertRaises(SystemExit):
                    main()

    def test_invalid(self):
        for axis in ({"l1.ways": []}, {"predictor.bad": [2]}, {"sets": [128, 64]}, {"predictor.ways": [3]},
                     {"predictor.retarget_policy": ["maybe"]}, {"l0": [{}], "l0.storage": ["per_slot"]},
                     {"l0.layout": ["single"], "l0.storage": ["single_exit"]}):
            raw = layouts()
            raw["branch_prediction"]["sweep"] = axis
            with self.subTest(axis=axis), self.assertRaisesRegex(ValueError, "sweep"):
                configure(raw)
        for pred in (dict(type="gshare", ways=2), dict(type="unknown"), dict(type="tage_exit", policy="bad")):
            with self.assertRaisesRegex(ValueError, "profile broken"):
                configure(dict(branch_prediction=dict(profiles=[dict(name="broken", predictor=pred)])))

    def test_old_configs_and_profiles_agree(self):
        for kind, old in [("tage_exit_legacy", "fe_tage_exit"), ("tage_single_table", "fe_tage_single_table"),
                          ("tage_two_record", "fe_tage_two_record"), ("tage_len5", "fe_tage_g1"),
                          ("gshare_len5", "fe_per_slot"), ("l0_l1", "fe_l0_l1"), ("tage", "tage"),
                          ("gshare", "gshare"), ("fe_tage_g4", "fe_tage_g4"),
                          ("legacy_tage_len5", "tage_len5"), ("legacy_gshare_len5", "gshare_len5")]:
            with self.subTest(kind=kind):
                orig = configure(dict(architectures=dict(enabled=["normal_ooo@" + old]), frontend=dict(fetch_width=8)))
                profile = dict(name="control", predictor=dict(type=kind))
                cfg = configure(dict(architectures=dict(enabled=["normal_ooo"]), frontend=dict(fetch_width=8),
                                     branch_prediction=dict(profiles=[profile])))
                self.assertEqual(list(effective(orig)), list(effective(cfg)))
