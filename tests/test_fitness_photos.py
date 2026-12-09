import unittest
from datetime import datetime
from unittest.mock import patch

from crawler.sources.fitness_photos import CREATORS, SHANGHAI, collect_creator, published, suitable
from scripts.collect_fitness import configuration, newest, photo_bytes, projection, seed_rows


class FitnessPhotosTest(unittest.TestCase):
    def test_approved_photos_have_distinct_originals_and_immutable_media(self):
        day = "2026-12-09"
        rows = seed_rows(configuration(day), day)
        self.assertEqual(len({row["url"] for row in rows}), 9)
        for row in rows:
            path, post = projection(row, *photo_bytes(row))
            self.assertEqual(path.split("/")[-1], CREATORS[row["author_id"]]["image"])
            self.assertEqual(post["updated_at"], row["source_published_date"])
            self.assertEqual(post["media"][0]["published"], CREATORS[row["author_id"]]["published"])
            self.assertTrue(post["media"][0]["alt"])

    def test_pinned_old_posts_and_future_dates_are_skipped(self):
        person = CREATORS["chen-nuanyang"]
        entries = [("old", "2025-12-01", "去健身房"), ("new", "2026-12-09 14:00", "去健身房"),
                   ("future", "2027-12-01", "去健身房"), ("ad", "2026-12-09 12:00", "下单健身器材")]
        photo = {**person, "published": "2026-12-09T14:00+08:00", "photo_url": "https://t.sinaimg.cn/photo.jpg"}
        with patch("crawler.sources.fitness_photos.listing", return_value=entries), patch(
                "crawler.sources.fitness_photos.source_photo", return_value=photo) as fetch:
            found = collect_creator(person, published("2026-12-08"), datetime(2026, 12, 9, 20, tzinfo=SHANGHAI))
        self.assertEqual(len(found), 1)
        fetch.assert_called_once_with(person, "new")
        self.assertFalse(suitable("gym tutorial"))
        self.assertFalse(suitable("跟练动作分解"))
        self.assertTrue(suitable("Sunday tennis with friends"))
        rows = [{"author_id": "t", "source_published_date": stamp} for stamp in ("2026-12-09", "2026-11-01")]
        self.assertEqual(newest(rows)["t"], rows[0])

    def test_honor_long_retry_after_without_reading_a_second_time(self):
        import requests
        from unittest.mock import MagicMock
        from crawler.sources.fitness_photos import page, retry_delay
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = 429
        response.headers = {"Retry-After": "300"}
        response.raise_for_status.side_effect = requests.HTTPError(response=response)
        with patch("crawler.sources.fitness_photos.requests.get", return_value=response) as get:
            with self.assertRaises(requests.HTTPError):
                page("https://www.instagram.com/chloe_t/")
        self.assertEqual(get.call_count, 1)
        self.assertEqual(retry_delay("5"), 5)
