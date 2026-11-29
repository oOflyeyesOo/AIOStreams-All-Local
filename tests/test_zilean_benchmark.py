import importlib.util
from pathlib import Path
import unittest
import yaml
from benchmark_zilean_ingestion import fixture_items, fixture_title

spec = importlib.util.spec_from_file_location("benchmark_zilean", Path(__file__).with_name("benchmark_zilean.py"))
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)


class FixtureTests(unittest.TestCase):
    def test_cpu_matrix_fixture_exercises_both_batch_sizes(self):
        items = fixture_items(100, 10000)
        self.assertEqual(len({item['hash'] for item in items}), 10000)
        self.assertEqual(len(items) // 5000, 2)
        self.assertEqual(len(items) // 1000, 10)
        self.assertEqual([i['name'] for i in items[:1000]], [i['name'] for i in items[5000:6000]])
        for rows in (999, 10001):
            with self.assertRaises(ValueError):
                fixture_items(100, rows)

    def test_disk_playback_fixture_is_isolated_and_database_is_not_tmpfs(self):
        config = yaml.safe_load((Path(__file__).resolve().parents[1] / 'compose.zilean-playback-bench.yml').read_text())
        database = config['services']['database']
        self.assertNotIn('tmpfs', database)
        self.assertIn('disk-postgres:/var/lib/postgresql/data', database['volumes'])
        self.assertTrue(config['networks']['default']['internal'])
        for service in config['services'].values():
            self.assertFalse(service.get('ports'))
            self.assertFalse(service.get('privileged'))
            for mount in service.get('volumes', []):
                self.assertNotIn('docker.sock', mount)
        self.assertTrue(all(not options.get('external') for options in config['volumes'].values()))

    def test_diverse_ingestion_fixture_is_repeatable_and_balanced(self):
        items = fixture_items(100)
        self.assertEqual(items, fixture_items(100))
        self.assertEqual(len({item['hash'] for item in items}), 1000)
        names = [item['name'] for item in items]
        self.assertEqual(len(set(names)), 100)
        self.assertTrue(all(names.count(name) == 10 for name in set(names)))
        self.assertEqual(names[:500], names[500:])
        self.assertTrue(fixture_title(1).replace(' ', '').isalpha())
        for number in (0, 101):
            with self.assertRaises(ValueError):
                fixture_items(number)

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
