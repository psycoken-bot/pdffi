"""Tests for the LRU page cache."""
from __future__ import annotations

from PySide6.QtGui import QImage

from src.viewer.page_cache import PageCache


def _make_image(w: int = 100, h: int = 100) -> QImage:
    return QImage(w, h, QImage.Format.Format_RGBA8888)


def test_put_and_get():
    cache = PageCache(max_size=5)
    img = _make_image()
    cache.put(0, 1.0, img)
    assert cache.get(0, 1.0) is not None
    assert cache.size == 1


def test_get_miss():
    cache = PageCache(max_size=5)
    assert cache.get(99, 1.0) is None


def test_eviction():
    cache = PageCache(max_size=3)
    for i in range(5):
        cache.put(i, 1.0, _make_image())
    assert cache.size == 3
    # Pages 0 and 1 should have been evicted
    assert cache.get(0, 1.0) is None
    assert cache.get(1, 1.0) is None
    assert cache.get(2, 1.0) is not None


def test_invalidate_page():
    cache = PageCache(max_size=10)
    cache.put(5, 1.0, _make_image())
    cache.put(5, 2.0, _make_image())
    cache.put(6, 1.0, _make_image())
    assert cache.size == 3
    cache.invalidate_page(5)
    assert cache.size == 1
    assert cache.get(5, 1.0) is None
    assert cache.get(6, 1.0) is not None


def test_clear():
    cache = PageCache(max_size=10)
    for i in range(5):
        cache.put(i, 1.0, _make_image())
    cache.clear()
    assert cache.size == 0


def test_scale_differentiation():
    cache = PageCache(max_size=10)
    img1 = _make_image(100, 100)
    img2 = _make_image(200, 200)
    cache.put(0, 1.0, img1)
    cache.put(0, 2.0, img2)
    assert cache.size == 2
    assert cache.get(0, 1.0).width() == 100
    assert cache.get(0, 2.0).width() == 200
