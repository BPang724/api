import json
import math
import unittest
from pathlib import Path

from services.config_hash import canonical_config_json, compute_config_hash


VECTORS = (
    Path(__file__).parent / "fixtures" / "config_hash_vectors.json"
)


class ConfigHashTests(unittest.TestCase):
    def test_shared_vectors(self) -> None:
        vectors = json.loads(VECTORS.read_text(encoding="utf-8"))
        for vector in vectors:
            with self.subTest(vector=vector["name"]):
                self.assertEqual(
                    canonical_config_json(vector["config"]),
                    vector["canonical"],
                )
                self.assertEqual(
                    compute_config_hash(vector["config"]),
                    vector["sha256"],
                )

    def test_rejects_non_finite_numbers_and_unsafe_integers(self) -> None:
        for value in (
            math.inf,
            -math.inf,
            math.nan,
            9_007_199_254_740_992,
            float(9_007_199_254_740_992),
        ):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    canonical_config_json(value)

    def test_rejects_non_ascii_object_keys(self) -> None:
        with self.assertRaises(ValueError):
            canonical_config_json({"投影片": 1})

