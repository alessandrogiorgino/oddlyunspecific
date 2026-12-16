import re

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Post, validate_slug_not_reserved
from .rendering import render_markdown

# An href or src that actually points at a data: URL — as opposed to the
# characters "data:" sitting inertly in escaped text.
DATA_URL_ATTRIBUTE = re.compile(r"""(?:href|src)\s*=\s*["']?\s*data:""", re.IGNORECASE)


class RenderingTests(TestCase):
    def test_script_tags_are_stripped(self):
        html = render_markdown("hello <script>alert(1)</script> world")
        self.assertNotIn("<script", html)
        self.assertNotIn("alert(1)", html)

    def test_event_handlers_are_stripped(self):
        html = render_markdown('<img src="x.png" onerror="alert(1)">')
        self.assertNotIn("onerror", html)

    def test_javascript_urls_are_stripped(self):
        html = render_markdown("[click](javascript:alert(1))")
        self.assertNotIn("javascript:", html)

    def test_data_urls_are_stripped(self):
        # Two routes to the same attack: markdown's own link syntax, and raw
        # HTML pasted into a post.
        for source in (
            "[x](data:text/html;base64,PHNjcmlwdD4xPC9zY3JpcHQ+)",
            '<a href="data:text/html,<script>1</script>">x</a>',
            '<img src="data:text/html,<script>1</script>">',
        ):
            with self.subTest(source=source):
                html = render_markdown(source)
                # The assertion is about live markup rather than the substring.
                # In the raw-HTML case the `smarty` extension curls the quotes,
                # which breaks the tag badly enough that markdown escapes the
                # whole thing into inert text — so "data:" can legitimately
                # survive as characters on the page while no URL exists at all.
                self.assertIsNone(DATA_URL_ATTRIBUTE.search(html), html)
                self.assertNotIn("<script", html)

    def test_style_tags_are_stripped(self):
        html = render_markdown("<style>body{display:none}</style>text")
        self.assertNotIn("<style", html)

    def test_external_links_get_rel(self):
        html = render_markdown("[x](https://example.com)")
        self.assertIn('rel="noopener noreferrer"', html)

    def test_code_is_highlighted_server_side(self):
        html = render_markdown("```python\nx = 1\n```")
        self.assertIn("codehilite", html)

    def test_markdown_state_does_not_leak_between_calls(self):
        first = render_markdown("text[^1]\n\n[^1]: note")
        second = render_markdown("plain text")
        self.assertIn("footnote", first)
        self.assertNotIn("footnote", second)

    def test_list_straight_under_text_is_a_list(self):
        html = render_markdown("Set /230:\n- one\n- two")
        self.assertIn("<p>Set /230:</p>", html)
        self.assertIn("<li>one</li>", html)

    def test_text_straight_after_list_is_not_in_the_last_item(self):
        html = render_markdown("- one\nNext set:\n- two")
        self.assertIn("<li>one</li>", html)
        self.assertIn("<p>Next set:</p>", html)

    def test_year_at_line_start_is_not_a_list(self):
        html = render_markdown("Born in\n2001. was a year")
        self.assertNotIn("<li>", html)

    def test_fenced_code_is_left_alone(self):
        html = render_markdown("```\ntext\n- not a list\n```")
        self.assertNotIn("<li>", html)

    def test_checklists_become_task_items(self):
        html = render_markdown("- [ ] 7\n- [x] 8")
        self.assertIn('<li class="task">7</li>', html)
        self.assertIn('<li class="task task--done">8</li>', html)
        self.assertNotIn("[ ]", html)

    def test_notes_mode_keeps_single_newlines(self):
        self.assertIn("<br>", render_markdown("a\nb", notes=True))
        self.assertNotIn("<br>", render_markdown("a\nb"))


class SlugTests(TestCase):
    def test_reserved_slug_rejected(self):
        with self.assertRaises(ValidationError):
            validate_slug_not_reserved("write")

    def test_auto_slug_avoids_reserved_words(self):
        user = get_user_model().objects.create_user("a", password="x" * 20)
        post = Post.objects.create(title="private", body="x", author=user)
        self.assertNotEqual(post.slug, "private")


class VisibilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("author", password="x" * 20)
        cls.published = Post.objects.create(
            title="Out in the open",
            body="visible body",
            status=Post.Status.PUBLISHED,
            author=cls.user,
        )
        cls.draft = Post.objects.create(
            title="Still cooking", body="secret draft", author=cls.user
        )
        cls.future = Post.objects.create(
            title="Later",
            body="not yet",
            status=Post.Status.PUBLISHED,
            published_at=timezone.now() + timezone.timedelta(days=3),
            author=cls.user,
        )

    def test_index_shows_only_published(self):
        response = self.client.get(reverse("blog:post_list"))
        self.assertContains(response, "Out in the open")
        self.assertNotContains(response, "Still cooking")
        self.assertNotContains(response, "Later")

    def test_index_shows_an_excerpt(self):
        response = self.client.get(reverse("blog:post_list"))
        self.assertContains(response, "visible body")
        # The excerpt is plain text, never the raw markdown or the stored HTML.
        self.assertNotContains(response, "<p>visible body</p>")

    def test_long_bodies_are_truncated_on_the_index(self):
        Post.objects.create(
            title="Long one",
            body="word " * 300,
            status=Post.Status.PUBLISHED,
            author=self.user,
        )
        html = self.client.get(reverse("blog:post_list")).content.decode()
        excerpts = [
            chunk.split("</p>")[0] for chunk in html.split('class="excerpt">')[1:]
        ]
        long_excerpt = next(e for e in excerpts if e.startswith("word"))
        self.assertLessEqual(len(long_excerpt), 181)
        self.assertTrue(long_excerpt.endswith("…"))

    def test_hand_written_summary_wins(self):
        Post.objects.create(
            title="With a summary",
            body="the body text",
            summary="a deliberate one-liner",
            status=Post.Status.PUBLISHED,
            author=self.user,
        )
        response = self.client.get(reverse("blog:post_list"))
        self.assertContains(response, "a deliberate one-liner")

    def test_draft_url_is_404_for_the_public(self):
        response = self.client.get(self.draft.get_absolute_url())
        self.assertEqual(response.status_code, 404)

    def test_future_post_is_404_until_its_date(self):
        response = self.client.get(self.future.get_absolute_url())
        self.assertEqual(response.status_code, 404)

    def test_feed_excludes_drafts(self):
        response = self.client.get(reverse("blog:feed"))
        self.assertNotContains(response, "Still cooking")

    @override_settings(SITE_URL="https://example.org")
    def test_feed_items_carry_absolute_urls(self):
        post = Post.objects.create(
            title="With a picture",
            body="![x](/media/img/ab/cd.png) [elsewhere](https://other.example/) [up](#top)",
            status=Post.Status.PUBLISHED,
            author=self.user,
        )
        body = self.client.get(reverse("blog:feed")).content.decode()
        self.assertIn('src="https://example.org/media/img/ab/cd.png"', body)
        self.assertIn('href="https://other.example/"', body)
        self.assertIn(f'href="https://example.org/{post.slug}/#top"', body)
        self.assertNotIn('src="/media/', body)

    def test_sitemap_excludes_drafts(self):
        response = self.client.get("/sitemap.xml")
        self.assertNotContains(response, self.draft.slug)


class TemplateCommentTests(TestCase):
    """
    Django's {# #} comment is single-line only. Spanning one over two lines
    renders it into the page as ordinary text, which is how a note about
    post.summary once ended up displayed above the archive.
    """

    def assert_no_leaked_comment(self, response):
        html = response.content.decode()
        for marker in ("{#", "#}", "{% comment", "endcomment"):
            self.assertNotIn(marker, html)

    def test_index_renders_no_comment(self):
        self.assert_no_leaked_comment(self.client.get(reverse("blog:post_list")))

    def test_post_page_renders_no_comment(self):
        user = get_user_model().objects.create_user("a", password="x" * 20)
        post = Post.objects.create(
            title="T", body="b", status=Post.Status.PUBLISHED, author=user
        )
        self.assert_no_leaked_comment(self.client.get(post.get_absolute_url()))

    def test_login_page_renders_no_comment(self):
        self.assert_no_leaked_comment(self.client.get(reverse("writer:login")))


class HeaderTests(TestCase):
    def test_public_pages_forbid_all_script(self):
        response = self.client.get(reverse("blog:post_list"))
        csp = response["Content-Security-Policy"]
        self.assertIn("default-src 'none'", csp)
        self.assertNotIn("script-src", csp)

    def test_permissions_policy_is_present(self):
        response = self.client.get(reverse("blog:post_list"))
        self.assertIn("geolocation=()", response["Permissions-Policy"])

    def test_robots_does_not_advertise_the_admin_path(self):
        response = self.client.get("/robots.txt")
        body = response.content.decode()
        self.assertIn("Disallow: /private/", body)
        self.assertNotIn("console-", body)


class FooterTests(TestCase):
    def test_visitor_gets_a_login_link_and_nothing_private(self):
        body = self.client.get(reverse("blog:post_list")).content.decode()
        self.assertIn(f'href="{reverse("writer:login")}"', body)
        self.assertNotIn(f'href="{reverse("writer:console")}"', body)
        self.assertNotIn(f'href="{reverse("writer:console")}?new"', body)
        self.assertNotIn(f'href="{reverse("journal:entry_list")}"', body)

    def test_staff_gets_private_and_write_instead(self):
        user = get_user_model().objects.create_user("a", password="x" * 20, is_staff=True)
        self.client.force_login(user)
        body = self.client.get(reverse("blog:post_list")).content.decode()
        self.assertNotIn(f'href="{reverse("writer:login")}"', body)
        self.assertIn(f'href="{reverse("journal:entry_list")}"', body)
        self.assertIn(f'href="{reverse("writer:console")}?new"', body)
        self.assertNotIn(f'href="{reverse("writer:console")}"', body)
