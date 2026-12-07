import unittest
from unittest.mock import MagicMock, patch

from crawler.core.contracts import ChannelSpec
from crawler.core.validation import validate_input
from crawler.sources.product_hunt import _retry_post
from crawler.sources.spec_helpers import default_input, input_schema
from infra.gateways.http_transport import RetryableHttpError
from infra.gateways.oss import upload_image_to_oss


class OctopusAuditFixTests(unittest.TestCase):
    def test_validate_input_rejects_enrich_when_supported_enrichers_empty(self):
        spec = ChannelSpec(
            scraper="test_no_enrich",
            label="Test",
            group="Test",
            default_source_type="web",
            default_item_type="article",
            input_schema_version=1,
            input_schema=input_schema(),
            default_input=default_input(),
            supported_enrichers=(),
        )
        with self.assertRaises(ValueError):
            validate_input(spec, default_input(enrich=[{"name": "unknown_step", "when": "always"}]))

    def test_product_hunt_retry_post_retries_retryable_http_error(self):
        ok_resp = MagicMock(status_code=200)
        with patch("crawler.sources.product_hunt.http_post", side_effect=[RetryableHttpError("429"), ok_resp]) as mock_post, \
             patch("crawler.sources.product_hunt.time.sleep"):
            resp = _retry_post("https://api.producthunt.com/v2/api/graphql", {}, {}, max_retries=3)
        self.assertIs(resp, ok_resp)
        self.assertEqual(mock_post.call_count, 2)

    def test_upload_image_to_oss_rejects_non_image_content_type(self):
        bucket = MagicMock()
        resp = MagicMock()
        resp.status_code = 200
        resp.headers = {"Content-Type": "text/html; charset=utf-8"}
        with patch("infra.gateways.oss._get_bucket", return_value=bucket), \
             patch("infra.gateways.oss.http_get", return_value=resp):
            result = upload_image_to_oss("https://example.com/fake.png", date_str="20261207")
        self.assertIsNone(result)
        bucket.put_object.assert_not_called()
        resp.close.assert_called_once()

    def test_http_transport_reuses_thread_local_session(self):
        from infra.gateways import http_transport

        s1 = http_transport._get_shared_session()
        s2 = http_transport._get_shared_session()
        self.assertIs(s1, s2)

    def test_supabase_client_passes_retries_on_rest_and_rpc_calls(self):
        from infra.supabase import OCTOPUS_SUPABASE_URL, SupabaseRestClient

        client = SupabaseRestClient(OCTOPUS_SUPABASE_URL, "service-role-fixture")
        ok_resp = MagicMock()
        ok_resp.json.return_value = []
        with patch("infra.supabase.http_get", return_value=ok_resp) as mock_get, \
             patch("infra.supabase.http_post", return_value=ok_resp) as mock_post:
            client.fetch_enabled_config_rows()
            client.rpc("octp_read_observations", {"p_limit": 10})
        self.assertGreaterEqual(mock_get.call_args.kwargs.get("retries", 0), 3)
        self.assertGreaterEqual(mock_post.call_args.kwargs.get("retries", 0), 3)

    def test_raw_items_dao_batches_large_record_collection(self):
        from datetime import date
        from infra.dao.models import RawItemRecord
        from infra.dao.raw_items import RawItemsDao

        client = MagicMock()
        client.rpc.side_effect = lambda _name, params: len(params["p_rows"])
        dao = RawItemsDao(client)
        records = [
            RawItemRecord.from_mapping({
                "id": f"id-{i}",
                "url": f"https://example.com/{i}",
                "source_type": "web",
                "sub_source_type": "hackernews",
                "item_type": "article",
                "snapshot_date": date(2026, 12, 7),
                "title": f"Item {i}",
                "created_date": "2026-12-07T00:00:00+00:00",
                "updated_date": "2026-12-07T00:00:00+00:00",
            })
            for i in range(250)
        ]
        written = dao.record_collection(records)
        self.assertEqual(written, 250)
        self.assertEqual(client.rpc.call_count, 3)
        chunk_sizes = [len(call.args[1]["p_rows"]) for call in client.rpc.call_args_list]
        self.assertEqual(chunk_sizes, [100, 100, 50])


if __name__ == "__main__":
    unittest.main()
