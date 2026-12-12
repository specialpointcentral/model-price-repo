import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import sync_prices  # noqa: E402


MANAGED_LUNA = {
    "input_cost_per_token": 1e-6,
    "output_cost_per_token": 6e-6,
    "long_context_input_token_threshold": 272000,
    "long_context_input_cost_multiplier": 2.0,
    "long_context_output_cost_multiplier": 1.5,
}


class PriceOverridesTest(unittest.TestCase):
    def write_json(self, root: Path, name: str, value) -> Path:
        path = root / name
        path.write_text(json.dumps(value) + "\n", encoding="utf-8")
        return path

    def test_load_price_overrides_rejects_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                sync_prices.load_price_overrides(str(Path(tmp) / "missing.json"))

    def test_load_price_overrides_rejects_malformed_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "malformed.json"
            path.write_text("{not-json", encoding="utf-8")
            with self.assertRaises(json.JSONDecodeError):
                sync_prices.load_price_overrides(str(path))

    def test_load_price_overrides_rejects_invalid_structures(self):
        invalid_values = [
            [],
            {"": MANAGED_LUNA},
            {"gpt-5.6-luna": "not-an-object"},
            {"gpt-5.6-luna": {"mode": "chat"}},
            {"gpt-5.6-luna": {"input_cost_per_token": True}},
            {"gpt-5.6-luna": {"input_cost_per_token": -1}},
            {"gpt-5.6-luna": {"input_cost_per_token": float("inf")}},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for index, value in enumerate(invalid_values):
                with self.subTest(value=value):
                    path = self.write_json(root, f"invalid-{index}.json", value)
                    with self.assertRaises(ValueError):
                        sync_prices.load_price_overrides(str(path))

    def test_apply_price_overrides_replaces_entry_without_mutating_input(self):
        original = {
            "gpt-5.6-luna": {
                "input_cost_per_token": 2e-7,
                "input_cost_per_token_above_272k_tokens": 4e-7,
            },
            "gpt-5.6-sol": {"input_cost_per_token": 5e-6},
        }
        result = sync_prices.apply_price_overrides(
            original, {"gpt-5.6-luna": MANAGED_LUNA}
        )

        self.assertEqual(MANAGED_LUNA, result["gpt-5.6-luna"])
        self.assertNotIn(
            "input_cost_per_token_above_272k_tokens",
            result["gpt-5.6-luna"],
        )
        self.assertEqual(
            {"input_cost_per_token": 5e-6}, result["gpt-5.6-sol"]
        )
        self.assertEqual(2e-7, original["gpt-5.6-luna"]["input_cost_per_token"])

    def test_main_applies_managed_entry_before_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = {
                "upstream_url": "https://example.invalid/prices.json",
                "output_file": "catalog.json",
                "hash_file": "catalog.sha256",
                "sync_mode": "full",
                "update_existing": True,
                "prefix_filters": ["gpt-"],
                "aliases": {
                    "codex-auto-review": {
                        "source": "gpt-5.6-luna",
                        "description": "managed Luna alias",
                    }
                },
            }
            config_path = self.write_json(root, "config.json", config)
            self.write_json(
                root, "price_overrides.json", {"gpt-5.6-luna": MANAGED_LUNA}
            )
            upstream = {
                "gpt-5.6-luna": {
                    "input_cost_per_token": 2e-7,
                    "output_cost_per_token": 1.2e-6,
                    "input_cost_per_token_above_272k_tokens": 4e-7,
                }
            }

            argv = [
                "sync_prices.py",
                "--config",
                config_path.name,
                "--repo-root",
                str(root),
            ]
            with mock.patch.object(sync_prices, "fetch_upstream", return_value=upstream):
                with mock.patch.object(sys, "argv", argv):
                    with contextlib.redirect_stdout(io.StringIO()):
                        sync_prices.main()

            catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
            self.assertEqual(MANAGED_LUNA, catalog["gpt-5.6-luna"])
            self.assertEqual(MANAGED_LUNA, catalog["codex-auto-review"])

    def test_astra_long_context_prices_match_standard_prices(self):
        overrides = sync_prices.load_price_overrides(
            str(ROOT / "price_overrides.json")
        )
        astra = overrides["gpt-6-astra"]
        long_context_prices = {
            field: price
            for field, price in astra.items()
            if "_above_272k_tokens" in field
        }
        self.assertEqual(16, len(long_context_prices))
        for field, price in long_context_prices.items():
            standard_field = field.replace("_above_272k_tokens", "")
            with self.subTest(field=field):
                self.assertIn(standard_field, astra)
                self.assertEqual(astra[standard_field], price)

    def test_ultrafast_prices_are_eight_times_standard_prices(self):
        overrides = sync_prices.load_price_overrides(
            str(ROOT / "price_overrides.json")
        )
        for model in ("gpt-6-astra", "gpt-6.1-sol", "gpt-6.2-sol", "gpt-6.2-astra"):
            self.assertIn(model, overrides)
            prices = overrides[model]
            for field in (
                "input_cost_per_token",
                "output_cost_per_token",
                "cache_creation_input_token_cost",
                "cache_read_input_token_cost",
            ):
                for suffix in ("", "_above_272k_tokens"):
                    with self.subTest(model=model, field=field, suffix=suffix):
                        self.assertAlmostEqual(
                            prices[field + suffix] * 8,
                            prices[field + suffix + "_ultrafast"],
                            delta=1e-18,
                        )

    def test_repository_artifacts_match_managed_price_cards(self):
        overrides = sync_prices.load_price_overrides(
            str(ROOT / "price_overrides.json")
        )
        catalog_bytes = (ROOT / "model_prices_and_context_window.json").read_bytes()
        catalog = json.loads(catalog_bytes)
        stored_hash = (
            ROOT / "model_prices_and_context_window.sha256"
        ).read_text(encoding="utf-8").strip()
        config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))

        # Literal expectations independently derived from the approved credit card.
        # Order: input, output, cache write surcharge, cached input (USD/token).
        expected = {
            "gpt-5.6-luna": (1e-6, 6e-6, 1.25e-6, 1e-7),
            "gpt-5.6-terra": (2.5e-6, 1.5e-5, 3.125e-6, 2.5e-7),
            "gpt-6-sol": (2.5e-6, 1.5e-5, 0, 2.5e-7),
            "gpt-6.1-sol": (2.5e-6, 1.5e-5, 3.125e-6, 1.25e-7),
            "gpt-6.1-terra": (1.25e-6, 7.5e-6, 1.5625e-6, 6.25e-8),
            "gpt-6-luna": (1.25e-7, 7.5e-7, 0, 1.25e-8),
            "gpt-6-astra": (1.25e-5, 7.5e-5, 0, 1.25e-6),
            "gpt-6.2-sol": (2.5e-6, 1.5e-5, 3.125e-6, 1.25e-7),
            "gpt-6.2-astra": (1e-5, 6e-5, 1.25e-5, 5e-7),
            "gpt-6.3-astra": (1e-5, 6e-5, 1.25e-5, 5e-7),
        }
        fields = (
            "input_cost_per_token",
            "output_cost_per_token",
            "cache_creation_input_token_cost",
            "cache_read_input_token_cost",
        )
        self.assertEqual(set(expected), set(overrides))
        self.assertTrue(set(overrides).isdisjoint(config.get("custom_models", {})))
        for model, base_prices in expected.items():
            self.assertEqual(overrides[model], catalog[model])
            for field, value in zip(fields, base_prices):
                with self.subTest(model=model, field=field):
                    self.assertEqual(value, catalog[model][field])
                    fast_multiplier = 2.5 if model.startswith("gpt-6") else 2
                    self.assertAlmostEqual(
                        value * fast_multiplier,
                        catalog[model][field + "_priority"],
                        delta=1e-18,
                    )
                    for suffix in ("_flex", "_batches"):
                        if field + suffix in catalog[model]:
                            self.assertAlmostEqual(
                                value * 0.5,
                                catalog[model][field + suffix],
                                delta=1e-18,
                            )

        for model in (
            "gpt-6-luna", "gpt-6-sol", "gpt-6.1-sol", "gpt-6.1-terra",
            "gpt-6-astra", "gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.3-astra",
        ):
            for field in fields:
                base = catalog[model][field]
                long_multiplier = (
                    1 if model == "gpt-6-astra"
                    else 1.5 if field == "output_cost_per_token" else 2
                )
                for suffix, speed_multiplier in (("", 1), ("_priority", 2.5)):
                    with self.subTest(model=model, field=field, suffix=suffix):
                        self.assertAlmostEqual(
                            base * long_multiplier * speed_multiplier,
                            catalog[model][field + "_above_272k_tokens" + suffix],
                            delta=1e-18,
                        )
                for suffix in ("_flex", "_batches"):
                    long_field = field + "_above_272k_tokens" + suffix
                    if long_field in catalog[model]:
                        self.assertAlmostEqual(
                            base * long_multiplier * 0.5,
                            catalog[model][long_field],
                            delta=1e-18,
                        )

        for model in ("gpt-5.6-luna", "gpt-5.6-terra"):
            self.assertEqual(272000, catalog[model]["long_context_input_token_threshold"])
            self.assertEqual(2.0, catalog[model]["long_context_input_cost_multiplier"])
            self.assertEqual(1.5, catalog[model]["long_context_output_cost_multiplier"])
            self.assertFalse(any("_above_" in key for key in catalog[model]))

        self.assertEqual(overrides["gpt-5.6-luna"], catalog["codex-auto-review"])
        # Upstream's gpt-astra-latest alias points at GPT-6.3 Astra.
        self.assertEqual(overrides["gpt-6.3-astra"], catalog["gpt-astra-latest"])
        self.assertEqual(hashlib.sha256(catalog_bytes).hexdigest(), stored_hash)

    def test_gpt62_gpt63_credit_prices_survive_repeated_upstream_sync(self):
        # USD per million tokens, independently calculated from the supplied
        # credit card and the $5 / $0.50 / $30 GPT-5.6 Sol baseline.
        # Each tuple is input / cached input / output.
        expected = {
            "gpt-6.2-sol": {
                "": (2.5, 0.125, 15),
                "_priority": (6.25, 0.3125, 37.5),
                "_ultrafast": (20, 1, 120),
                "_batches": (1.25, 0.0625, 7.5),
                "_above_272k_tokens": (5, 0.25, 22.5),
                "_above_272k_tokens_priority": (12.5, 0.625, 56.25),
                "_above_272k_tokens_ultrafast": (40, 2, 180),
                "_above_272k_tokens_batches": (2.5, 0.125, 11.25),
            },
            "gpt-6.2-astra": {
                "": (10, 0.5, 60),
                "_priority": (25, 1.25, 150),
                "_ultrafast": (80, 4, 480),
                "_batches": (5, 0.25, 30),
                "_above_272k_tokens": (20, 1, 90),
                "_above_272k_tokens_priority": (50, 2.5, 225),
                "_above_272k_tokens_ultrafast": (160, 8, 720),
                "_above_272k_tokens_batches": (10, 0.5, 45),
            },
            # GPT-6.3 Astra: same 200 / 10 / 1,000 credit card as GPT-6.2
            # Astra, and no Ultrafast tier.
            "gpt-6.3-astra": {
                "": (10, 0.5, 60),
                "_priority": (25, 1.25, 150),
                "_batches": (5, 0.25, 30),
                "_above_272k_tokens": (20, 1, 90),
                "_above_272k_tokens_priority": (50, 2.5, 225),
                "_above_272k_tokens_batches": (10, 0.5, 45),
            },
        }
        # GPT-6.2/6.3 cache writes follow input pricing: 1.25x upstream Standard,
        # then Fast 2.5x / Ultrafast 8x, long context 2x and retention 2x.
        # These are Sol's literal USD/1M rates; Astra's are exactly 4x.
        cache_writes = {
            "": 3.125,
            "_batches": 1.5625,
            "_priority": 7.8125,
            "_ultrafast": 25,
            "_above_272k_tokens": 6.25,
            "_above_272k_tokens_batches": 3.125,
            "_above_272k_tokens_priority": 15.625,
            "_above_272k_tokens_ultrafast": 50,
            "_above_12hr": 6.25,
            "_above_12hr_batches": 3.125,
            "_above_12hr_priority": 15.625,
            "_above_12hr_ultrafast": 50,
            "_above_12hr_above_272k_tokens": 12.5,
            "_above_12hr_above_272k_tokens_batches": 6.25,
            "_above_12hr_above_272k_tokens_priority": 31.25,
            "_above_12hr_above_272k_tokens_ultrafast": 100,
        }
        overrides = sync_prices.load_price_overrides(str(ROOT / "price_overrides.json"))
        for model in expected:
            self.assertIn(model, overrides.keys())
        # Poison upstream prices and add an unseen tier: complete managed
        # replacement must prevent either from leaking into the final cards.
        upstream = {model: copy.deepcopy(overrides[model]) for model in expected}
        for card in upstream.values():
            for field in card:
                if "cost" in field and "token" in field:
                    card[field] = 0.001
            card["input_cost_per_token_future"] = 0.001
        config = {
            "upstream_url": "https://example.invalid/prices.json",
            "output_file": "catalog.json",
            "hash_file": "catalog.sha256",
            "sync_mode": "additive",
            "update_existing": False,
            "prefix_filters": ["gpt-"],
        }
        fields = ("input_cost_per_token", "cache_read_input_token_cost", "output_cost_per_token")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_path = self.write_json(root, "config.json", config)
            self.write_json(root, "price_overrides.json", overrides)
            argv = ["sync_prices.py", "--config", config_path.name, "--repo-root", str(root)]
            first_catalog = None
            for run in range(2):
                output = io.StringIO()
                with mock.patch.object(sync_prices, "fetch_upstream", return_value=upstream):
                    with mock.patch.object(sys, "argv", argv):
                        with contextlib.redirect_stdout(output):
                            sync_prices.main()
                catalog_bytes = (root / "catalog.json").read_bytes()
                catalog = json.loads(catalog_bytes)
                for model, tiers in expected.items():
                    self.assertEqual(overrides[model], catalog[model])
                    self.assertNotIn("input_cost_per_token_future", catalog[model])
                    has_ultrafast = model != "gpt-6.3-astra"
                    if not has_ultrafast:
                        self.assertFalse([key for key in catalog[model] if "ultrafast" in key])
                    cache_factor = 1 if model == "gpt-6.2-sol" else 4
                    self.assertEqual(
                        {
                            "cache_creation_input_token_cost" + suffix: value * cache_factor / 1e6
                            for suffix, value in cache_writes.items()
                            if has_ultrafast or "ultrafast" not in suffix
                        },
                        {
                            key: value for key, value in catalog[model].items()
                            if key.startswith("cache_creation_input_token_cost")
                        },
                    )
                    for suffix, values in tiers.items():
                        for field, value in zip(fields, values):
                            with self.subTest(run=run, model=model, field=field, suffix=suffix):
                                self.assertAlmostEqual(
                                    value / 1e6, catalog[model][field + suffix], delta=1e-18,
                                )
                if run == 0:
                    first_catalog = catalog_bytes
                    self.assertIn("CHANGED=true", output.getvalue())
                else:
                    self.assertEqual(first_catalog, catalog_bytes)
                    self.assertIn("CHANGED=false", output.getvalue())

    def test_gpt61_cache_write_prices_cover_all_supported_tiers(self):
        catalog = json.loads((ROOT / "model_prices_and_context_window.json").read_text())
        # USD per million tokens, in Sol / Terra order. Terra has no Ultrafast.
        expected = {
            "": (3.125, 1.5625),
            "_batches": (1.5625, 0.78125),
            "_flex": (1.5625, 0.78125),
            "_priority": (7.8125, 3.90625),
            "_ultrafast": (25, None),
            "_above_272k_tokens": (6.25, 3.125),
            "_above_272k_tokens_batches": (3.125, 1.5625),
            "_above_272k_tokens_flex": (3.125, 1.5625),
            "_above_272k_tokens_priority": (15.625, 7.8125),
            "_above_272k_tokens_ultrafast": (50, None),
            "_above_12hr": (6.25, 3.125),
            "_above_12hr_batches": (3.125, 1.5625),
            "_above_12hr_flex": (3.125, 1.5625),
            "_above_12hr_priority": (15.625, 7.8125),
            "_above_12hr_ultrafast": (50, None),
            "_above_12hr_above_272k_tokens": (12.5, 6.25),
            "_above_12hr_above_272k_tokens_batches": (6.25, 3.125),
            "_above_12hr_above_272k_tokens_flex": (6.25, 3.125),
            "_above_12hr_above_272k_tokens_priority": (31.25, 15.625),
            "_above_12hr_above_272k_tokens_ultrafast": (100, None),
        }
        prefix = "cache_creation_input_token_cost"
        for index, model in enumerate(("gpt-6.1-sol", "gpt-6.1-terra")):
            with self.subTest(model=model):
                self.assertEqual(
                    {
                        prefix + suffix: prices[index] / 1e6
                        for suffix, prices in expected.items() if prices[index] is not None
                    },
                    {key: value for key, value in catalog[model].items() if key.startswith(prefix)},
                )


if __name__ == "__main__":
    unittest.main()
