"""Keeping finished pages so most visits don't rebuild them.

The stock pages and lists are the same for every visitor and only change when the data
jobs run, so a page is built once and kept (compressed) for up to an hour. The jobs
empty the cache when they finish (clear_pages), so new grades show right away.
The live price on a stock page is fetched separately (/api/quote) and is never cached.
Ads are added by Google in the visitor's browser, so they aren't affected either.
"""

import gzip
import hashlib
import logging
from functools import wraps

from django.core.cache import cache
from django.http import HttpResponse
from django.utils.cache import patch_vary_headers

log = logging.getLogger(__name__)

PAGE_SECONDS = 3600


def _key(request):
    query = "&".join(sorted(f"{k}={v}" for k, values in request.GET.lists() for v in values))
    digest = hashlib.sha1(f"{request.path}?{query}".encode()).hexdigest()
    return f"page:{digest}"


def cached_page(view):
    """Serve a view's page from the cache when there is a fresh copy."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.method != "GET":
            return view(request, *args, **kwargs)
        key = _key(request)
        try:
            saved = cache.get(key)
        except Exception as error:  # a broken cache file shouldn't break the page
            log.warning("Page cache read failed: %s", error)
            saved = None
        if saved:
            content_type, body = saved
            return _response(request, content_type, body)
        response = view(request, *args, **kwargs)
        if response.status_code == 200 and not response.streaming and not response.has_header("Content-Encoding"):
            body = gzip.compress(response.content, compresslevel=6)
            try:
                cache.set(key, (response["Content-Type"], body), PAGE_SECONDS)
            except Exception as error:  # e.g. the disk is full: just don't cache
                log.warning("Page cache write failed: %s", error)
        return response

    return wrapper


def _response(request, content_type, body):
    if "gzip" in request.headers.get("Accept-Encoding", ""):
        response = HttpResponse(body, content_type=content_type)
        response["Content-Encoding"] = "gzip"
    else:
        response = HttpResponse(gzip.decompress(body), content_type=content_type)
    patch_vary_headers(response, ("Accept-Encoding",))
    return response


def clear_pages():
    """Forget every kept page (the data jobs call this after they change data)."""
    try:
        cache.clear()
    except Exception as error:
        log.warning("Could not clear the page cache: %s", error)
