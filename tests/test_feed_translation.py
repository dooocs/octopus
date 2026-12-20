from datetime import datetime, timedelta, timezone
import os
import unittest
from unittest.mock import MagicMock, patch

import httpx

from processing.feed_translation import needs_translation, translate_text
from processing.fitness_translation import translate_recent_fitness


class LanguageRoutingTest(unittest.TestCase):
    def test_clear_scripts_names_and_nonverbal_posts_need_no_remote_decision(self):
        cases = [
            ("再び事件です㊙️", [], True), ("마라톤 대회에 다녀왔어요", [], True),
            ("Ready for race day!", ["zh"], True), ("東京出張", ["ja"], True),
            ("今天发布 GPT-6 新模型，欢迎试用", [], False), ("大家早上好！", ["zh-Hant"], False),
            ("🔥 24 @runner https://example.com/run #HYROX", [], False),
            ("https://example.com，今日は走った！", [], True),
        ]
        with patch("processing.feed_translation.httpx.post", side_effect=AssertionError("unexpected Jev call")):
            for text, langs, expected in cases:
                with self.subTest(text=text):
                    self.assertEqual(needs_translation(text, langs), expected)

    def test_jev_decides_ambiguous_kanji_and_mixed_sentences(self):
        with patch.dict(os.environ, {"TYPESAFE_API_KEY": "fixture"}), patch("processing.feed_translation.httpx.post") as post:
            post.return_value.json.return_value = {"answers": {"translate": {"type": "noul", "noul": 0.96}}}
            self.assertTrue(needs_translation("東京出張"))
            request = post.call_args
            self.assertEqual(request.args[0], "https://api.typesafe.ai/v1/systemone")
            self.assertEqual(request.kwargs["json"]["state"], "東京出張")
            self.assertEqual(request.kwargs["json"]["questions"]["translate"]["type"], "noul")
            post.return_value.json.return_value["answers"]["translate"]["noul"] = 0.04
            self.assertFalse(needs_translation("東京出張"))
            post.return_value.json.return_value["answers"]["translate"]["noul"] = 0.99
            self.assertTrue(needs_translation("今天终于完成了我的第一场比赛。I feel great!"))

    def test_local_fallback_never_uses_a_generative_model_for_language(self):
        with patch.dict(os.environ, {"TYPESAFE_API_KEY": ""}):
            self.assertTrue(needs_translation("東京出張", channel_language="ja"))
            self.assertFalse(needs_translation("今天和朋友们完成了训练", channel_language="ja"))
            self.assertTrue(needs_translation("跑完了！Feeling better after my morning run."))
        with patch.dict(os.environ, {"TYPESAFE_API_KEY": "fixture"}), patch("processing.feed_translation.httpx.post") as post:
            for bad in (0.5, "0.95", 2, None):
                post.return_value.json.return_value = {"answers": {"translate": {"noul": bad}}}
                self.assertTrue(needs_translation("東京出張", channel_language="ja"))
            post.side_effect = httpx.ConnectTimeout("fixture")
            self.assertFalse(needs_translation("中文打卡"))

    def test_translation_retains_the_actual_source_as_input(self):
        chat = MagicMock()
        chat.complete.return_value = "“又出状况了㊙️”"
        self.assertEqual(translate_text(chat, "再び事件です㊙️"), "又出状况了㊙️")
        self.assertEqual(chat.complete.call_args.args[1], "再び事件です㊙️")
        chat.complete.return_value = "“”"
        with self.assertRaisesRegex(ValueError, "empty"):
            translate_text(chat, "再び事件です")
        for original in ("Race day!", "再び事件です", "무슨 일이야"):
            chat.complete.return_value = original
            with self.assertRaises(ValueError):
                translate_text(chat, original)
        chat.complete.return_value = "OpenAI"
        self.assertEqual(translate_text(chat, "OpenAI"), "")


NOW = datetime(2026, 12, 11, 5, tzinfo=timezone.utc)


def stored(author, caption, *, version=2, zh="", pointer=False, hours=2, suffix="123"):
    return {
        "id": f"fitness:{author}" if pointer else f"fitness-post:{author}:{suffix}", "author": "fitness-" + author,
        "url": f"https://ameblo.jp/{author}/entry-{suffix}.html", "content_hash": suffix + caption,
        "text_original": caption, "text_zh": zh, "prompt_version": version,
        "published_at": (NOW - timedelta(hours=hours)).isoformat(), "media": [{"body_format": "author_title"}],
    }


class CaptionsTable:
    def __init__(self, *rows):
        self.rows = list(rows)
        self.updates = []

    def select(self, filters):
        assert filters["author"] == "like.fitness-*" and filters["order"] == "id.asc"
        start = datetime.fromisoformat(filters["published_at"].removeprefix("gt."))
        rows = sorted((r for r in self.rows if datetime.fromisoformat(r["published_at"]) > start), key=lambda r: r["id"])
        offset = int(filters["offset"])
        return rows[offset:offset + int(filters["limit"])]

    def update(self, filters, fields):
        assert set(fields) == {"text_zh", "prompt_version"}
        self.updates.append(filters)
        for r in self.rows:
            if (all(filters[k] == "eq." + r[k] for k in ("author", "url", "content_hash"))
                    and r["prompt_version"] < int(filters["prompt_version"][3:])):
                r.update(fields)


class FitnessPreparationTest(unittest.TestCase):
    def test_translates_both_aliases_once_and_retries_without_source_or_model_calls(self):
        caption = "再び事件です㊙️"
        delayed_ig = stored("ig", "Morning workout!", hours=72, suffix="ig1")
        delayed_ig["media"][0]["body_format"] = "author_original"
        table = CaptionsTable(stored("yuri", caption), stored("yuri", caption, pointer=True),
                              stored("cn", "今天和朋友们完成了训练"), delayed_ig,
                              stored("old", "Old diary", hours=30 * 24),
                              stored("future", "Future diary", hours=-1))
        with patch.dict(os.environ, {"TYPESAFE_API_KEY": ""}), patch("processing.fitness_translation.ChatClient.from_config") as get_chat:
            get_chat.return_value.complete.side_effect = ["晨间训练！", "又出状况了㊙️"]
            self.assertEqual(translate_recent_fitness(table, NOW), (3, set()))
            self.assertEqual([(r["prompt_version"], r["text_zh"]) for r in table.rows],
                             [(4, "又出状况了㊙️"), (4, "又出状况了㊙️"), (4, ""), (3, "晨间训练！"), (2, ""), (2, "")])
            self.assertEqual(table.rows[0]["text_original"], caption)
            self.assertEqual(get_chat.return_value.complete.call_count, 2)
            table.rows[1].update(prompt_version=2, text_zh="stale editorial")
            self.assertEqual(translate_recent_fitness(table, NOW), (1, set()))
            self.assertEqual(table.rows[1]["text_zh"], "又出状况了㊙️")
            self.assertEqual(translate_recent_fitness(table, NOW), (0, set()))
            get_chat.assert_called_once()

    def test_failed_translation_stays_pending_and_other_posts_can_be_shown(self):
        table = CaptionsTable(stored("jp", "走りました"), stored("kr", "오늘도 달렸다"))
        with patch("processing.fitness_translation.ChatClient.from_config") as get_chat:
            get_chat.return_value.complete.side_effect = [RuntimeError("temporary"), "今天也跑步了。", "我跑步了。"]
            self.assertEqual(translate_recent_fitness(table, NOW), (1, {"fitness-jp"}))
            self.assertEqual([r["prompt_version"] for r in table.rows], [2, 4])
            self.assertEqual(translate_recent_fitness(table, NOW), (1, set()))
            self.assertEqual([r["prompt_version"] for r in table.rows], [4, 4])

    def test_title_prompt_upgrade_reuses_language_decisions(self):
        caption = stored("athlete", "Race day!", version=3, zh="比赛日！")
        caption["media"][0]["body_format"] = "author_original"
        table = CaptionsTable(caption, stored("jp", "再び事件です", version=3, zh="又是事件"),
                              stored("jp", "再び事件です", pointer=True),
                              stored("cn", "比赛日", version=3))
        with patch("processing.fitness_translation.needs_translation", side_effect=AssertionError("cached decision")), \
             patch("processing.fitness_translation.ChatClient.from_config") as chat:
            chat.return_value.complete.return_value = "又出状况了"
            self.assertEqual(translate_recent_fitness(table, NOW), (2, set()))
            self.assertEqual([(r["prompt_version"], r["text_zh"]) for r in table.rows],
                             [(3, "比赛日！"), (4, "又出状况了"), (4, "又出状况了"), (4, "")])
            chat.return_value.complete.assert_called_once()
            self.assertIn("个人博客标题", chat.return_value.complete.call_args.args[0])
