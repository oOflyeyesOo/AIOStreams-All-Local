import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("benchmark_zilean", Path(__file__).with_name("benchmark_zilean.py"))
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)


class FixtureTests(unittest.TestCase):
    def columns(self):
        return [[n, "text", "text", "NO", ""] for n in ("InfoHash", "ImdbId", "RawTitle")]

    def test_bounded_synthetic_fixture(self):
        sql = benchmark.seed_sql(self.columns(), 10)
        self.assertIn("generate_series(1,10)", sql)
        self.assertIn("tt9999999", sql)

    def test_unknown_required_type_fails_closed(self):
        with self.assertRaises(ValueError):
            benchmark.seed_sql(self.columns() + [["Unknown", "uuid", "uuid", "NO", ""]])

    def test_size_and_schema_guard(self):
        for size in (0, 10001):
            with self.assertRaises(ValueError):
                benchmark.seed_sql(self.columns(), size)
        with self.assertRaises(ValueError):
            benchmark.seed_sql([])


if __name__ == "__main__":
    unittest.main()
