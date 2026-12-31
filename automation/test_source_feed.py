import hashlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import source_feed


class SourceFeedTests(unittest.TestCase):
    def test_humoruniv_loading_control_is_not_collected(self):
        data = io.BytesIO()
        Image.new("RGB", (800, 600), "red").save(data, format="PNG")
        download = Mock(return_value=data.getvalue())
        raw = ('<h2><a>Story</a></h2><div id="wrap_copy"><p>Original story text is here.</p>'
               '<img src="https://down.humoruniv.com/story.png">'
               '<img src="https://m.humoruniv.com/images/loading_bar2.gif"></div>').encode()
        item = source_feed.article(
            raw, "https://m.humoruniv.com/board/read.html?table=pds&number=1430195", download)
        self.assertEqual(len(item["images"]), 1)
        self.assertNotIn("loading_bar", item["body"])
        download.assert_called_once()


    def test_excluded_artwork_is_removed_and_only_artwork_post_is_skipped(self):
        content, artwork = io.BytesIO(), io.BytesIO()
        Image.new("RGB", (800, 600), "red").save(content, format="PNG")
        Image.new("RGB", (800, 600), "blue").save(artwork, format="PNG")
        source = "https://m.humoruniv.com/board/read.html?table=pds&number=1430195"
        def download(url, **kwargs):
            return artwork.getvalue() if url.endswith("art.png") else content.getvalue()
        raw = ('<h2><a>Story</a></h2><div id="wrap_copy"><p>Original story.</p>'
               '<img src="https://down.humoruniv.com/story.png">'
               '<img src="https://down.humoruniv.com/art.png"></div>').encode()
        with patch.object(source_feed, "is_excluded_artwork",
                          side_effect=lambda data: data == artwork.getvalue()):
            item = source_feed.article(raw, source, download)
            self.assertEqual(len(item["images"]), 1)
            self.assertEqual(item["body"].count("<img"), 1)
            self.assertNotIn("art.png", item["body"])
            only_art = ('<h2><a>Story</a></h2><div id="wrap_copy">'
                        '<img src="https://down.humoruniv.com/art.png"></div>').encode()
            self.assertIsNone(source_feed.article(only_art, source, download))


    def test_first_self_introduction_image_is_removed(self):
        data = io.BytesIO()
        Image.new("RGB", (800, 600), "red").save(data, format="PNG")
        source = "https://m.humoruniv.com/board/read.html?table=pds&number=1430195"
        raw = ('<h2><a>Story</a></h2><div id="wrap_copy">'
               '<img alt="자기소개 사진" src="https://down.humoruniv.com/intro.png">'
               '<img src="https://down.humoruniv.com/story.png"></div>').encode()
        item = source_feed.article(raw, source, Mock(return_value=data.getvalue()))
        self.assertEqual(len(item["images"]), 1)
        self.assertEqual(item["body"].count("<img"), 1)
        self.assertNotIn("자기소개", item["body"])


    def test_unreadable_images_and_sparrow_text_are_skipped(self):
        tiny, tall, normal = io.BytesIO(), io.BytesIO(), io.BytesIO()
        Image.new("RGB", (20, 20), "red").save(tiny, format="PNG")
        Image.new("RGB", (153, 1600), "white").save(tall, format="PNG")
        Image.new("RGB", (800, 600), "green").save(normal, format="PNG")
        source = "https://m.humoruniv.com/board/read.html?table=pds&number=1430196"
        raw = '<h2><a>Story</a></h2><div id="wrap_copy"><img src="https://down.humoruniv.com/a.png"></div>'.encode()
        self.assertIsNone(source_feed.article(raw, source, Mock(return_value=tiny.getvalue())))
        self.assertIsNone(source_feed.article(raw, source, Mock(return_value=tall.getvalue())))
        sparrow = '<h2><a>참새 이야기</a></h2><div id="wrap_copy"><img src="https://down.humoruniv.com/a.png"></div>'.encode()
        self.assertIsNone(source_feed.article(sparrow, source, Mock(return_value=normal.getvalue())))


    def test_collect_falls_back_to_next_listing_page(self):
        img = io.BytesIO()
        Image.new("RGB", (800, 600), "red").save(img, format="PNG")
        image_bytes = img.getvalue()
        listing_html = (
            '<table><tr><td><a href="/dogdrip/736974010?sort_index=popular&page=2">인기글</a></td></tr></table>'
        )
        article_html = (
            '<div class="article-head"><h4>둘째 페이지 유머 글</h4></div>'
            '<div class="rhymix_content"><p>재미있는 본문입니다.</p>'
            '<img src="https://www.dogdrip.net/files/attach/images/1/second.png"></div>'
        )

        class FakeReader:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def html(self, url):
                if url == source_feed.LISTS[0]:
                    raise source_feed.ActionRequired("first page timed out")
                if url == source_feed.LISTS[1]:
                    return listing_html, url
                return article_html, url

            def image(self, url, referer=None):
                return image_bytes

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(source_feed, "SourceReader", return_value=FakeReader()):
            result = source_feed.collect(media_dir=directory)
        self.assertTrue(result["media_cached"])
        self.assertEqual([row["source_id"] for row in result["posts"]], ["dd:736974010"])


    def test_recent_feed_images_are_cached_when_listing_fails(self):
        data = io.BytesIO()
        Image.new("RGB", (800, 600), "red").save(data, format="PNG")
        image = data.getvalue()
        digest = hashlib.sha256(image).hexdigest()
        post = {
            "source_id": "hu:1430195",
            "source_url": "https://m.humoruniv.com/board/read.html?table=pds&number=1430195",
            "title": "원본 글",
            "body": f'<img src="asset:{digest}">',
            "images": [{"digest": digest, "source_url": "https://down.humoruniv.com/story.png",
                        "mime": "image/png"}],
        }

        class Reader:
            def image(self, url, referer=None):
                return image

        with tempfile.TemporaryDirectory() as directory:
            old = os.getcwd()
            try:
                os.chdir(directory)
                Path("feed.json").write_text(json.dumps({
                    "generated_at": datetime.now(timezone.utc).isoformat(), "posts": [post],
                }), encoding="utf-8")
                result = source_feed.cached_previous_feed(Reader(), Path(directory) / "media")
                self.assertTrue(result["media_cached"])
                self.assertEqual(result["posts"], [post])
                self.assertEqual((Path(directory) / "media" / digest).read_bytes(), image)
            finally:
                os.chdir(old)

    def test_stale_late_promoted_post_and_controversial_topics_are_skipped(self):
        normal = io.BytesIO()
        Image.new("RGB", (800, 600), "green").save(normal, format="PNG")
        source = "https://m.humoruniv.com/board/read.html?table=pds&number=1436362"
        # Old article written a month ago, promoted to pds today: earliest header timestamp must reject it.
        now_kst = datetime.now(source_feed.KST)
        old_stamp = (now_kst - source_feed.timedelta(days=27)).strftime("%Y-%m-%d %H:%M:%S")
        today_stamp = now_kst.strftime("%Y-%m-%d %H:%M:%S")
        stale_html = (
            f'<div class="info"><span>작성 {old_stamp}</span><span>웃자 {today_stamp}</span></div>'
            '<h2><a>재미있는 일상 사진</a></h2>'
            '<div id="wrap_copy"><p>오늘 산책 사진</p><img src="https://down.humoruniv.com/a.png"></div>'
        ).encode()
        self.assertIsNone(source_feed.article(stale_html, source, Mock(return_value=normal.getvalue())))

        fresh_stamp = (now_kst - source_feed.timedelta(hours=5)).strftime("%Y-%m-%d %H:%M:%S")
        fresh_html = (
            f'<div class="info"><span>작성 {fresh_stamp}</span></div>'
            '<h2><a>재미있는 일상 사진</a></h2>'
            '<div id="wrap_copy"><p>오늘 산책 사진</p><img src="https://down.humoruniv.com/a.png"></div>'
        ).encode()
        fresh_item = source_feed.article(fresh_html, source, Mock(return_value=normal.getvalue()))
        self.assertIsNotNone(fresh_item)
        self.assertIn("published_at", fresh_item)

        bj_html = (
            f'<div class="info"><span>작성 {fresh_stamp}</span></div>'
            '<h2><a>부천bj들 리트냥이 추격전 시작 ㄷㄷ</a></h2>'
            '<div id="wrap_copy"><p>렉카들 움직임</p><img src="https://down.humoruniv.com/a.png"></div>'
        ).encode()
        self.assertIsNone(source_feed.article(bj_html, source, Mock(return_value=normal.getvalue())))

        # Normal English word containing 'bj' like 'object' must not be blocked.
        ok_en_html = (
            f'<div class="info"><span>작성 {fresh_stamp}</span></div>'
            '<h2><a>Object 신기한 착시 사진</a></h2>'
            '<div id="wrap_copy"><p>재밌네요</p><img src="https://down.humoruniv.com/a.png"></div>'
        ).encode()
        self.assertIsNotNone(source_feed.article(ok_en_html, source, Mock(return_value=normal.getvalue())))

    def test_short_video_clip_post_is_collected(self):
        fake_mp4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
        raw = (
            '<div class="article-head"><h4>싱글벙글 강아지 슬라이딩 짧은 영상 ㅡ</h4></div>'
            '<div class="rhymix_content"><p>귀엽네요</p>'
            '<video autoplay loop muted playsinline><source src="https://www.dogdrip.net/files/clip.mp4" type="video/mp4"></video></div>'
        ).encode()
        item = source_feed.article(raw, "https://www.dogdrip.net/dogdrip/739999002", Mock(return_value=fake_mp4))
        self.assertIsNotNone(item)
        self.assertEqual(item["title"], "강아지 슬라이딩 짧은 영상")
        self.assertEqual(len(item["images"]), 1)
        self.assertEqual(item["images"][0]["mime"], "video/mp4")

        for bad_title in (
            "올해 마흔 된 사람 개추 ㅋㅋㅋㅋ",
            "싱글벙글 싸우다 하는 ㅅㅅ vs 화해 후 ㅅㅅ",
            "동네 1개 뿐인 소아과 민원으로 폐원 시킨 맘충 ㅡ",
            "무안공항 참사 중간보고서 읽은 생각",
            "군대에서 사고난 메붕이...",
        ):
            bad_raw = (
                f'<div class="article-head"><h4>{bad_title}</h4></div>'
                '<div class="rhymix_content"><p>일반 본문 텍스트가 충분히 길게 들어갑니다만 제목 필터에서 걸러져야 합니다.</p></div>'
            ).encode()
            self.assertIsNone(source_feed.article(bad_raw, "https://www.dogdrip.net/dogdrip/739999003", Mock(return_value=fake_mp4)))

if __name__ == "__main__":
    unittest.main()
