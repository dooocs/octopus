import unittest
from unittest.mock import patch

from crawler.core.contracts import RawItem
from crawler.sources.article_context import collect_article_context


class ArticleContextTest(unittest.TestCase):
    def test_collected_body_and_archived_images_survive_without_search_key(self):
        item = RawItem(
            title="Title",
            original_url="https://example.org/story",
            source_name="RSS",
            source_type="NEWS",
            item_type="article",
            body_text="summary",
            extra={"media_urls": ["https://example.org/movie.mp4"]},
        )
        with (
            patch.dict("os.environ", {"TAVILY_API_KEY": ""}),
            patch(
                "crawler.sources.article_context.fetch_jina_text",
                return_value="Story ![chart](https://example.org/chart.png)",
            ),
            patch(
                "crawler.sources.article_context.upload_image_to_oss",
                return_value="https://cdn.example/chart.png",
            ) as image,
        ):
            collect_article_context(
                item, "2026-12-05", {"full_text": True, "archive_images": True, "web_search": True}
            )
        image.assert_called_once_with("https://example.org/chart.png", "20261205")
        self.assertIn("Story", item.context_content["original_content"])
        self.assertEqual(item.body_text, "summary")
        self.assertEqual(
            item.extra["media_urls"], ["https://example.org/movie.mp4", "https://cdn.example/chart.png"]
        )

    def test_body_and_readme_images_are_reused(self):
        item = RawItem(
            title="Repo",
            original_url="https://github.com/example/repo",
            source_name="GitHub",
            source_type="REPO",
            item_type="repo",
            body_text="![logo](https://example.org/logo.png) ![pic](https://example.org/pic.png)",
            context_content={"readme": "already collected"},
            extra={"readme_images": ["https://cdn.example/pic.png"]},
        )
        with (
            patch("crawler.sources.article_context.fetch_jina_text") as fetch,
            patch("crawler.sources.article_context.upload_image_to_oss") as upload,
        ):
            collect_article_context(item, "2026-12-05", {"full_text": True, "archive_images": True})
        fetch.assert_not_called()
        upload.assert_not_called()
