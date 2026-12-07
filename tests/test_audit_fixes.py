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


if __name__ == "__main__":
    unittest.main()
