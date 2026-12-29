import unittest

from backtest_donchian_10d import normalize_timestamp


class NormalizeTimestampTests(unittest.TestCase):
    # Same instant represented in seconds, milliseconds, microseconds,
    # nanoseconds and picoseconds.
    EXPECTED_MS = 1_798_389_900_000

    def test_seconds(self):
        self.assertEqual(normalize_timestamp(1_798_389_900), self.EXPECTED_MS)

    def test_milliseconds(self):
        self.assertEqual(normalize_timestamp(self.EXPECTED_MS), self.EXPECTED_MS)

    def test_microseconds(self):
        self.assertEqual(normalize_timestamp(1_798_389_900_000_000), self.EXPECTED_MS)

    def test_nanoseconds(self):
        self.assertEqual(normalize_timestamp(1_798_389_900_000_000_000), self.EXPECTED_MS)

    def test_picoseconds(self):
        self.assertEqual(normalize_timestamp(1_798_389_900_000_000_000_000), self.EXPECTED_MS)

    def test_rejects_zero_and_unrecognized_values(self):
        for value in (0, -1, 123456789012):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    normalize_timestamp(value)


if __name__ == "__main__":
    unittest.main()
