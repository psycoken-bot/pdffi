from __future__ import annotations

from collections import OrderedDict

from PySide6.QtGui import QImage


class PageCache:
    """LRU cache for rendered page images, keyed by (page_index, scale)."""

    def __init__(self, max_size: int = 20) -> None:
        self._max_size = max_size
        self._cache: OrderedDict[tuple[int, float], QImage] = OrderedDict()

    def get(self, page_index: int, scale: float) -> QImage | None:
        key = (page_index, round(scale, 4))
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        return None

    def put(self, page_index: int, scale: float, image: QImage) -> None:
        key = (page_index, round(scale, 4))
        if key in self._cache:
            self._cache.move_to_end(key)
            self._cache[key] = image
        else:
            self._cache[key] = image
            while len(self._cache) > self._max_size:
                self._cache.popitem(last=False)

    def invalidate_page(self, page_index: int) -> None:
        keys_to_remove = [k for k in self._cache if k[0] == page_index]
        for k in keys_to_remove:
            del self._cache[k]

    def clear(self) -> None:
        self._cache.clear()

    @property
    def size(self) -> int:
        return len(self._cache)
