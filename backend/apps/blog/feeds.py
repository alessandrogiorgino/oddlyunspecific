import re
from urllib.parse import urljoin

from django.conf import settings
from django.contrib.syndication.views import Feed
from django.urls import reverse

from .models import Post

# Every URL the sanitiser lets through: href on <a>, src on <img>. nh3
# re-serialises attributes with double quotes, so this one shape is all there is.
URL_ATTRIBUTE = re.compile(r'(\s(?:href|src)=")([^"]*)(")')


def absolutize(html, base):
    """
    Resolve every relative URL in `html` against `base`, as a browser would on
    the post's own page.

    On the site, `/media/img/…` and `#fn1` resolve against the page. Inside a
    feed there is no page: RSS 2.0 has no base URL, and readers that do not
    guess one show a broken image. Absolute URLs (and mailto:) pass through
    urljoin unchanged.
    """
    return URL_ATTRIBUTE.sub(
        lambda m: m.group(1) + urljoin(base, m.group(2)) + m.group(3), html
    )


class PostFeed(Feed):
    """
    RSS over published posts only.

    It reads Post.published like every other public surface, so the journal can
    never appear here — different table, different app.
    """

    title = settings.SITE_NAME
    description = settings.SITE_TAGLINE or settings.SITE_NAME
    link = "/"

    def items(self):
        return Post.published.all()[:30]

    def item_title(self, item):
        return item.title

    def item_description(self, item):
        # Already sanitised at save time; only the URLs change here. The base is
        # SITE_URL rather than the request: this one Feed instance serves every
        # request, so it has nowhere thread-safe to keep one.
        return absolutize(item.body_html, settings.SITE_URL + self.item_link(item))

    def item_link(self, item):
        return reverse("blog:post_detail", args=[item.slug])

    def item_pubdate(self, item):
        return item.published_at

    def item_updateddate(self, item):
        return item.updated_at
