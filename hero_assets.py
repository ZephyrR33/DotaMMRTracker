from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from models import HeroInfo


class HeroCatalog:
    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.cache_dir / "heroes.json"
        self.heroes: dict[int, HeroInfo] = {}
        self.load()

    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.heroes = {
                int(key): HeroInfo(**value) for key, value in raw.items() if isinstance(value, dict)
            }
        except (OSError, ValueError, TypeError):
            self.heroes = {}

    def update(self, heroes: dict[int, HeroInfo]) -> None:
        if not heroes:
            return
        self.heroes = dict(heroes)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(
                {str(key): {"hero_id": item.hero_id, "name": item.name,
                            "localized_name": item.localized_name, "image_path": item.image_path}
                 for key, item in heroes.items()},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        temporary.replace(self.path)

    def get(self, hero_id: int) -> HeroInfo:
        return self.heroes.get(hero_id, HeroInfo(hero_id, f"hero_{hero_id}", f"Герой #{hero_id}", ""))


class HeroImageCache(QObject):
    image_ready = Signal(int)

    def __init__(self, cache_dir: Path, catalog: HeroCatalog, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.cache_dir = cache_dir / "hero_images"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.catalog = catalog
        self.manager = QNetworkAccessManager(self)
        self._pixmaps: dict[int, QPixmap] = {}
        self._pending: set[int] = set()

    @staticmethod
    def placeholder(size: tuple[int, int] = (112, 64)) -> QPixmap:
        image = QImage(size[0], size[1], QImage.Format.Format_ARGB32)
        image.fill(QColor("#272333"))
        painter = QPainter(image)
        painter.setPen(QColor("#817b92"))
        font = painter.font()
        font.setPixelSize(max(16, size[1] // 3))
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(image.rect(), 0x84, "?")
        painter.end()
        return QPixmap.fromImage(image)

    def path_for(self, hero_id: int) -> Path:
        return self.cache_dir / f"{hero_id}.png"

    def pixmap(self, hero_id: int) -> QPixmap:
        cached = self._pixmaps.get(hero_id)
        if cached is not None:
            return cached
        path = self.path_for(hero_id)
        if path.is_file():
            pixmap = QPixmap(str(path))
            if not pixmap.isNull():
                self._pixmaps[hero_id] = pixmap
                return pixmap
        self._download(hero_id)
        return self.placeholder()

    def _download(self, hero_id: int) -> None:
        if hero_id in self._pending:
            return
        url = self.catalog.get(hero_id).image_url
        if not url:
            return
        self._pending.add(hero_id)
        request = QNetworkRequest(QUrl(url))
        request.setRawHeader(b"User-Agent", b"DotaMMRTracker/2.1")
        reply = self.manager.get(request)
        reply.finished.connect(lambda rid=hero_id, item=reply: self._finished(rid, item))

    def _finished(self, hero_id: int, reply: QNetworkReply) -> None:
        self._pending.discard(hero_id)
        try:
            data = bytes(reply.readAll())
            pixmap = QPixmap()
            if reply.error() == QNetworkReply.NetworkError.NoError and pixmap.loadFromData(data):
                self.path_for(hero_id).write_bytes(data)
                self._pixmaps[hero_id] = pixmap
                self.image_ready.emit(hero_id)
        finally:
            reply.deleteLater()


class AvatarImageCache(QObject):
    image_ready = Signal(int)

    def __init__(self, cache_dir: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.cache_dir = cache_dir / "avatars"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.manager = QNetworkAccessManager(self)
        self._pixmaps: dict[int, QPixmap] = {}
        self._pending: set[int] = set()

    def path_for(self, account_id: int) -> Path:
        return self.cache_dir / f"{account_id}.png"

    def pixmap(self, account_id: int, url: str) -> QPixmap:
        cached = self._pixmaps.get(account_id)
        if cached is not None:
            return cached
        path = self.path_for(account_id)
        if path.is_file():
            pixmap = QPixmap(str(path))
            if not pixmap.isNull():
                self._pixmaps[account_id] = pixmap
                return pixmap
        if url and account_id not in self._pending:
            self._pending.add(account_id)
            request = QNetworkRequest(QUrl(url))
            request.setRawHeader(b"User-Agent", b"DotaMMRTracker/2.1")
            reply = self.manager.get(request)
            reply.finished.connect(
                lambda aid=account_id, item=reply: self._finished(aid, item)
            )
        return HeroImageCache.placeholder((72, 72))

    def _finished(self, account_id: int, reply: QNetworkReply) -> None:
        self._pending.discard(account_id)
        try:
            data = bytes(reply.readAll())
            pixmap = QPixmap()
            if reply.error() == QNetworkReply.NetworkError.NoError and pixmap.loadFromData(data):
                self.path_for(account_id).write_bytes(data)
                self._pixmaps[account_id] = pixmap
                self.image_ready.emit(account_id)
        finally:
            reply.deleteLater()
