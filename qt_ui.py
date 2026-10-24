from __future__ import annotations

import json
import webbrowser
from datetime import datetime, timedelta
from typing import Callable

from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTabWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from analytics import summarize_heroes, summarize_mmr_periods, summarize_winrate
from config import AppConfig
from hero_assets import AvatarImageCache, HeroCatalog, HeroImageCache
from models import MatchRecord, PlayerPublicData
from opendota_service import OpenDotaService
from player_reader import MatchPlayer, PlayerSnapshot, TEAM_DIRE, TEAM_RADIANT
from steam_accounts import SteamAccount
from storage import MMRChange, Storage


COLORS = {
    "bg": "#0d0b12",
    "sidebar": "#121019",
    "card": "#191620",
    "card_alt": "#201b29",
    "popup": "#18141f",
    "text": "#f4f0f8",
    "text_secondary": "#aaa2b8",
    "text_selected": "#ffffff",
    "text_hover": "#ffffff",
    "text_disabled": "#6f687a",
    "purple": "#8b5cf6",
    "purple2": "#b197fc",
    "selection": "#6842bd",
    "hover": "#2b2339",
    "focus": "#a980ff",
    "green": "#31d17c",
    "red": "#ff5f6d",
    "border": "#2d2738",
}
# Backward-compatible semantic alias used by existing labels and charts.
COLORS["muted"] = COLORS["text_secondary"]


APP_STYLE = f"""
* {{ font-family: "Segoe UI"; color: {COLORS['text']}; }}
*:disabled {{ color: {COLORS['text_disabled']}; }}
QMainWindow, QWidget#root, QDialog, QMessageBox {{ background: {COLORS['bg']}; }}
QFrame#sidebar {{ background: {COLORS['sidebar']}; border-right: 1px solid {COLORS['border']}; }}
QFrame[card="true"] {{ background: {COLORS['card']}; border: 1px solid {COLORS['border']}; border-radius: 16px; }}
QFrame[match="win"] {{ background: #12251c; border: 1px solid #245c3c; border-radius: 14px; }}
QFrame[match="loss"] {{ background: #28171d; border: 1px solid #64303b; border-radius: 14px; }}
QFrame[match="unknown"] {{ background: {COLORS['card']}; border: 1px solid {COLORS['border']}; border-radius: 14px; }}
QFrame[highlight="true"] {{ border: 2px solid {COLORS['focus']}; background: #2b2040; }}
QFrame[playerCard="true"] {{ background: {COLORS['card']}; border: 1px solid {COLORS['border']}; border-radius: 12px; }}
QFrame[miniHero="true"] {{ background: {COLORS['card_alt']}; border: 1px solid {COLORS['border']}; border-radius: 9px; }}
QLabel#radiantBadge {{ color: {COLORS['green']}; font-weight: 700; }}
QLabel#direBadge {{ color: {COLORS['red']}; font-weight: 700; }}
QLabel#selfBadge {{ color: {COLORS['purple2']}; font-weight: 800; }}
QPushButton {{ background: {COLORS['card_alt']}; border: 1px solid {COLORS['border']}; border-radius: 10px; padding: 9px 14px; font-weight: 600; }}
QPushButton:hover {{ background: {COLORS['hover']}; color: {COLORS['text_hover']}; border-color: {COLORS['purple']}; }}
QPushButton:pressed {{ background: #372b4d; }}
QPushButton:focus {{ border-color: {COLORS['focus']}; }}
QPushButton:disabled {{ background: #15121a; color: {COLORS['text_disabled']}; border-color: #25202d; }}
QPushButton#primary {{ background: {COLORS['purple']}; border: none; }}
QPushButton#primary:hover {{ background: #9c72f7; }}
QPushButton#primary:disabled {{ background: #403451; color: {COLORS['text_disabled']}; }}
QPushButton[nav="true"] {{ background: transparent; border: none; color: {COLORS['muted']}; text-align: left; padding: 12px 16px; }}
QPushButton[nav="true"]:hover {{ background: #1d1826; color: white; }}
QPushButton[nav="true"]:checked {{ background: #2a203a; color: {COLORS['purple2']}; border-left: 3px solid {COLORS['purple']}; }}
QLabel#title {{ font-size: 26px; font-weight: 700; }}
QLabel#sectionTitle {{ font-size: 18px; font-weight: 700; }}
QLabel#statValue {{ font-size: 27px; font-weight: 700; }}
QLabel#muted {{ color: {COLORS['muted']}; }}
QLineEdit, QSpinBox, QComboBox {{ background: #131018; color: {COLORS['text']}; border: 1px solid {COLORS['border']}; border-radius: 9px; padding: 8px; min-height: 20px; selection-background-color: {COLORS['selection']}; selection-color: {COLORS['text_selected']}; }}
QLineEdit:hover, QSpinBox:hover, QComboBox:hover {{ border-color: #59466f; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border: 1px solid {COLORS['focus']}; }}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{ background: #111015; color: {COLORS['text_disabled']}; border-color: #24202b; }}
QComboBox::drop-down {{ border: none; width: 28px; }}
QComboBox QAbstractItemView {{ background: {COLORS['popup']}; color: {COLORS['text']}; border: 1px solid {COLORS['border']}; border-radius: 8px; outline: 0; padding: 5px; selection-background-color: {COLORS['selection']}; selection-color: {COLORS['text_selected']}; }}
QComboBox QAbstractItemView::item {{ color: {COLORS['text']}; background: transparent; min-height: 30px; padding: 4px 10px; border-radius: 5px; }}
QComboBox QAbstractItemView::item:hover {{ background: {COLORS['hover']}; color: {COLORS['text_hover']}; }}
QComboBox QAbstractItemView::item:selected {{ background: {COLORS['selection']}; color: {COLORS['text_selected']}; }}
QComboBox QAbstractItemView::item:disabled {{ color: {COLORS['text_disabled']}; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: {COLORS['bg']}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #3b3348; border-radius: 5px; min-height: 32px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 9px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #3b3348; border-radius: 4px; min-width: 32px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QListWidget {{ background: transparent; color: {COLORS['text']}; border: none; outline: none; }}
QListWidget::item {{ background: transparent; color: {COLORS['text']}; border: none; border-radius: 6px; }}
QListWidget::item:hover {{ background: {COLORS['hover']}; color: {COLORS['text_hover']}; }}
QListWidget::item:selected {{ background: {COLORS['selection']}; color: {COLORS['text_selected']}; }}
QListWidget::item:disabled {{ color: {COLORS['text_disabled']}; }}
QMenu {{ background: {COLORS['popup']}; color: {COLORS['text']}; border: 1px solid {COLORS['border']}; padding: 6px; }}
QMenu::item {{ background: transparent; color: {COLORS['text']}; border-radius: 6px; padding: 7px 26px 7px 12px; margin: 1px 0; }}
QMenu::item:selected {{ background: {COLORS['selection']}; color: {COLORS['text_selected']}; }}
QMenu::item:disabled {{ background: transparent; color: {COLORS['text_disabled']}; }}
QMenu::separator {{ background: {COLORS['border']}; height: 1px; margin: 5px 8px; }}
QToolTip {{ background: #241f2c; color: {COLORS['text']}; border: 1px solid {COLORS['border']}; padding: 5px; }}
QTabWidget::pane {{ background: {COLORS['card']}; border: 1px solid {COLORS['border']}; border-radius: 10px; }}
QTabBar::tab {{ background: {COLORS['card_alt']}; color: {COLORS['muted']}; border: 1px solid {COLORS['border']}; padding: 8px 14px; }}
QTabBar::tab:selected {{ background: {COLORS['selection']}; color: {COLORS['text_selected']}; }}
QProgressBar {{ background: #100e14; border: 1px solid {COLORS['border']}; border-radius: 6px; min-height: 12px; }}
QProgressBar::chunk {{ background: {COLORS['purple']}; border-radius: 5px; }}
"""


def app_icon(size: int = 128) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(COLORS["purple"]))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(QRectF(8, 8, size - 16, size - 16), 26, 26)
    painter.setPen(QPen(QColor("white"), max(5, size // 13), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(size * .31, size * .30, size * .69, size * .68)
    painter.drawLine(size * .66, size * .30, size * .42, size * .70)
    painter.end()
    return QIcon(pixmap)


def clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()


def fmt_delta(value: int) -> str:
    return f"{value:+d}"


class StatCard(QFrame):
    def __init__(self, title: str, value: str = "—", accent: str | None = None) -> None:
        super().__init__()
        self.setProperty("card", True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 15, 18, 15)
        label = QLabel(title)
        label.setObjectName("muted")
        label.setWordWrap(True)
        self.value = QLabel(value)
        self.value.setObjectName("statValue")
        self.value.setWordWrap(True)
        if accent:
            self.value.setStyleSheet(f"color: {accent};")
        layout.addWidget(label)
        layout.addWidget(self.value)


class WinrateBar(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.ratio = 0.0
        self.setMinimumHeight(18)

    def set_ratio(self, ratio: float) -> None:
        self.ratio = max(0.0, min(1.0, ratio))
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0, 2, self.width(), self.height() - 4)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLORS["red"]))
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        if self.ratio:
            painter.setBrush(QColor(COLORS["green"]))
            painter.drawRoundedRect(QRectF(rect.x(), rect.y(), rect.width() * self.ratio, rect.height()), rect.height() / 2, rect.height() / 2)


class MMRChart(QWidget):
    point_clicked = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.points: list[tuple[datetime, int, MMRChange | None]] = []
        self.match_by_change: dict[int, MatchRecord] = {}
        self.link_state_by_change: dict[int, tuple[str, int | None]] = {}
        self.tooltip_by_change: dict[int, str] = {}
        self._hit_points: list[tuple[QPointF, MMRChange]] = []
        self.setMouseTracking(True)
        self.setMinimumHeight(230)

    def set_changes(
        self,
        changes: list[MMRChange],
        current_mmr: int | None = None,
        *,
        match_by_change: dict[int, MatchRecord] | None = None,
        link_state_by_change: dict[int, tuple[str, int | None]] | None = None,
        tooltip_by_change: dict[int, str] | None = None,
    ) -> None:
        ordered = list(reversed(changes))
        self.points = []
        self.match_by_change = match_by_change or {}
        self.link_state_by_change = link_state_by_change or {}
        self.tooltip_by_change = tooltip_by_change or {}
        if ordered:
            first = ordered[0]
            self.points.append((datetime.fromisoformat(first.timestamp), first.old_mmr, None))
            self.points.extend(
                (datetime.fromisoformat(row.timestamp), row.new_mmr, row) for row in ordered
            )
        elif current_mmr is not None:
            self.points = [(datetime.now().astimezone(), current_mmr, None)]
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(48, 20, max(1, self.width() - 68), max(1, self.height() - 52))
        painter.setPen(QPen(QColor(COLORS["border"]), 1))
        for idx in range(5):
            y = area.top() + area.height() * idx / 4
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
        if not self.points:
            painter.setPen(QColor(COLORS["muted"]))
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, "История MMR появится после подтверждённых изменений")
            return
        values = [value for _, value, _ in self.points]
        low, high = min(values), max(values)
        padding = max(20, (high - low) // 6)
        low, high = low - padding, high + padding
        path = QPainterPath()
        fill = QPainterPath()
        points: list[QPointF] = []
        for idx, (_, value, _) in enumerate(self.points):
            x = area.left() + area.width() * (idx / max(1, len(self.points) - 1))
            y = area.bottom() - area.height() * ((value - low) / max(1, high - low))
            points.append(QPointF(x, y))
        path.moveTo(points[0])
        for point in points[1:]:
            path.lineTo(point)
        fill.moveTo(area.left(), area.bottom())
        fill.lineTo(points[0])
        for point in points[1:]:
            fill.lineTo(point)
        fill.lineTo(points[-1].x(), area.bottom())
        fill.closeSubpath()
        gradient = QLinearGradient(0, area.top(), 0, area.bottom())
        gradient.setColorAt(0, QColor(139, 92, 246, 95))
        gradient.setColorAt(1, QColor(139, 92, 246, 3))
        painter.fillPath(fill, gradient)
        painter.setPen(QPen(QColor(COLORS["purple2"]), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(path)
        self._hit_points = []
        for point, (_, _, change) in zip(points, self.points):
            if change is None:
                continue
            match = self.match_by_change.get(change.id or -1)
            color = (
                COLORS["green"] if match and match.won is True
                else COLORS["red"] if match and match.won is False
                else COLORS["purple2"]
            )
            painter.setPen(QPen(QColor(COLORS["bg"]), 2))
            painter.setBrush(QColor(color))
            painter.drawEllipse(point, 6, 6)
            self._hit_points.append((point, change))
        painter.setPen(QColor(COLORS["muted"]))
        painter.drawText(QRectF(0, area.top() - 8, 43, 20), Qt.AlignmentFlag.AlignRight, str(high))
        painter.drawText(QRectF(0, area.bottom() - 10, 43, 20), Qt.AlignmentFlag.AlignRight, str(low))

    def _change_at(self, position: QPointF) -> MMRChange | None:
        for point, change in self._hit_points:
            if (point.x() - position.x()) ** 2 + (point.y() - position.y()) ** 2 <= 100:
                return change
        return None

    def mouseMoveEvent(self, event) -> None:
        change = self._change_at(event.position())
        if change is None:
            QToolTip.hideText()
            return
        tooltip = self.tooltip_by_change.get(change.id or -1)
        if not tooltip:
            stamp = datetime.fromisoformat(change.timestamp).astimezone().strftime("%d.%m.%Y %H:%M")
            tooltip = f"{change.delta:+d} MMR · рейтинг {change.new_mmr}<br>{stamp}"
        QToolTip.showText(event.globalPosition().toPoint(), tooltip, self, self.rect())

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            change = self._change_at(event.position())
            if change is not None:
                self.point_clicked.emit(change)


class _WorkerSignals(QObject):
    result = Signal(object)
    error = Signal(str)


class _MatchDetailsWorker(QRunnable):
    def __init__(self, match_id: int) -> None:
        super().__init__()
        self.match_id = match_id
        self.signals = _WorkerSignals()

    @Slot()
    def run(self) -> None:
        try:
            self.signals.result.emit(OpenDotaService().match_details(self.match_id))
        except Exception as exc:
            self.signals.error.emit(str(exc))


class MatchDetailsDialog(QDialog):
    def __init__(
        self,
        match: MatchRecord,
        hero_name: str,
        catalog: HeroCatalog | None = None,
        images: HeroImageCache | None = None,
        load_remote_details: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Матч {match.match_id}")
        self.catalog = catalog
        self.images = images
        self.resize(980, 720)
        layout = QVBoxLayout(self)
        title = QLabel(f"{hero_name} · {'Победа' if match.won else 'Поражение' if match.won is False else 'Результат неизвестен'}")
        title.setObjectName("title")
        layout.addWidget(title)
        tabs = QTabWidget()
        overview = QWidget()
        overview_layout = QVBoxLayout(overview)
        form = QFormLayout()
        started = match.started_at.astimezone().strftime("%d.%m.%Y %H:%M")
        duration = f"{match.duration // 60}:{match.duration % 60:02d}"
        values = {
            "Match ID": str(match.match_id),
            "Дата": started,
            "Режим": "Рейтинговый" if match.is_ranked else "Обычный / другой",
            "K / D / A": f"{match.kills if match.kills is not None else '—'} / {match.deaths if match.deaths is not None else '—'} / {match.assists if match.assists is not None else '—'}",
            "KDA": f"{match.kda:.2f}" if match.kda is not None else "—",
            "GPM / XPM": f"{match.gpm or '—'} / {match.xpm or '—'}",
            "Длительность": duration,
        }
        for key, value in values.items():
            form.addRow(key, QLabel(value))
        overview_layout.addLayout(form)

        roster_title = QLabel("Составы команд")
        roster_title.setObjectName("sectionTitle")
        overview_layout.addWidget(roster_title)
        self.roster_status = QLabel(
            "Загрузка расширенной статистики OpenDota…"
            if load_remote_details else
            "Расширенная статистика не загружалась в режиме визуального теста"
        )
        self.roster_status.setObjectName("muted")
        self.roster_status.setWordWrap(True)
        overview_layout.addWidget(self.roster_status)
        teams = QHBoxLayout()
        self.radiant_roster = QVBoxLayout()
        self.dire_roster = QVBoxLayout()
        for name, color, team_layout in (
            ("Radiant", COLORS["green"], self.radiant_roster),
            ("Dire", COLORS["red"], self.dire_roster),
        ):
            team_card = QFrame()
            team_card.setProperty("card", True)
            team_box = QVBoxLayout(team_card)
            heading = QLabel(name)
            heading.setStyleSheet(f"font-size: 16px; font-weight: 800; color: {color};")
            team_box.addWidget(heading)
            team_box.addLayout(team_layout)
            teams.addWidget(team_card, 1)
        overview_layout.addLayout(teams)
        overview_layout.addStretch()
        tabs.addTab(overview, "Обзор")

        raw = QLabel(json.dumps(json.loads(match.raw_json), ensure_ascii=False, indent=2))
        raw.setObjectName("muted")
        raw.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        raw.setWordWrap(True)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(raw)
        tabs.addTab(scroll, "Диагностика JSON")
        layout.addWidget(tabs, 1)
        actions = QHBoxLayout()
        open_button = QPushButton("Открыть в OpenDota ↗")
        open_button.setObjectName("primary")
        open_button.clicked.connect(lambda: webbrowser.open(f"https://www.opendota.com/matches/{match.match_id}"))
        close_button = QPushButton("Закрыть")
        close_button.clicked.connect(self.accept)
        actions.addWidget(open_button)
        actions.addStretch()
        actions.addWidget(close_button)
        layout.addLayout(actions)
        if load_remote_details:
            self._details_worker = _MatchDetailsWorker(match.match_id)
            self._details_worker.signals.result.connect(self._set_match_details)
            self._details_worker.signals.error.connect(self._set_match_details_unavailable)
            QThreadPool.globalInstance().start(self._details_worker)

    @Slot(object)
    def _set_match_details(self, payload: dict) -> None:
        players = payload.get("players") if isinstance(payload, dict) else None
        if not isinstance(players, list) or not players:
            self._set_match_details_unavailable("")
            return
        clear_layout(self.radiant_roster)
        clear_layout(self.dire_roster)
        radiant_score = payload.get("radiant_score")
        dire_score = payload.get("dire_score")
        score = (
            f"Счёт {radiant_score}:{dire_score} · "
            if isinstance(radiant_score, int) and isinstance(dire_score, int) else ""
        )
        self.roster_status.setText(f"{score}получено игроков: {len(players)} · источник: OpenDota")
        for player in players:
            if not isinstance(player, dict):
                continue
            slot = player.get("player_slot")
            target = self.radiant_roster if isinstance(slot, int) and slot < 128 else self.dire_roster
            target.addWidget(self._player_detail_row(player))

    def _player_detail_row(self, player: dict) -> QWidget:
        row = QFrame()
        row.setProperty("miniHero", True)
        box = QHBoxLayout(row)
        box.setContentsMargins(7, 5, 7, 5)
        hero_id = player.get("hero_id") if isinstance(player.get("hero_id"), int) else 0
        portrait = QLabel()
        portrait.setFixedSize(58, 34)
        if hero_id and self.images is not None:
            portrait.setPixmap(
                self.images.pixmap(hero_id).scaled(
                    portrait.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        box.addWidget(portrait)
        name = player.get("personaname") if isinstance(player.get("personaname"), str) else ""
        hero = self.catalog.get(hero_id).localized_name if hero_id and self.catalog else f"Герой #{hero_id}" if hero_id else "Герой неизвестен"
        kills = player.get("kills") if isinstance(player.get("kills"), int) else "—"
        deaths = player.get("deaths") if isinstance(player.get("deaths"), int) else "—"
        assists = player.get("assists") if isinstance(player.get("assists"), int) else "—"
        gpm = player.get("gold_per_min") if isinstance(player.get("gold_per_min"), int) else "—"
        xpm = player.get("xp_per_min") if isinstance(player.get("xp_per_min"), int) else "—"
        net = player.get("net_worth") if isinstance(player.get("net_worth"), int) else "—"
        damage = player.get("hero_damage") if isinstance(player.get("hero_damage"), int) else "—"
        text = QLabel(f"<b>{name or 'Игрок'}</b> · {hero}<br>K/D/A {kills}/{deaths}/{assists} · GPM/XPM {gpm}/{xpm} · NW {net} · урон {damage}")
        text.setWordWrap(True)
        box.addWidget(text, 1)
        account_id = player.get("account_id")
        if isinstance(account_id, int) and account_id > 0:
            link = QPushButton("Dotabuff ↗")
            link.setStyleSheet("padding: 5px 7px; font-size: 10px;")
            link.clicked.connect(
                lambda _checked=False, value=account_id: webbrowser.open(
                    f"https://www.dotabuff.com/players/{value}"
                )
            )
            box.addWidget(link)
        return row

    @Slot(str)
    def _set_match_details_unavailable(self, _reason: str) -> None:
        self.roster_status.setText(
            "Расширенная статистика состава OpenDota недоступна; поля не подставляются"
        )


class MatchCard(QFrame):
    def __init__(self, match: MatchRecord, catalog: HeroCatalog, images: HeroImageCache,
                 mmr_delta: int | None = None, parent=None) -> None:
        super().__init__(parent)
        self.match = match
        self.hero_id = match.hero_id
        self.catalog = catalog
        self.images = images
        self.setProperty("match", "win" if match.won else "loss" if match.won is False else "unknown")
        self.setMinimumHeight(94)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 14, 10)
        self.portrait = QLabel()
        self.portrait.setFixedSize(118, 68)
        self.portrait.setScaledContents(False)
        self._update_image()
        images.image_ready.connect(self._image_ready)
        layout.addWidget(self.portrait)
        hero = catalog.get(match.hero_id)
        summary = QVBoxLayout()
        title = QLabel(hero.localized_name)
        title.setStyleSheet("font-size: 17px; font-weight: 700;")
        status = "ПОБЕДА" if match.won else "ПОРАЖЕНИЕ" if match.won is False else "НЕИЗВЕСТНО"
        color = COLORS["green"] if match.won else COLORS["red"] if match.won is False else COLORS["muted"]
        result = QLabel(status)
        result.setStyleSheet(f"color: {color}; font-weight: 800; font-size: 12px;")
        summary.addWidget(title)
        summary.addWidget(result)
        layout.addLayout(summary, 1)
        kda = "—" if match.kills is None else f"{match.kills} / {match.deaths} / {match.assists}"
        stats = QLabel(f"K/D/A  {kda}\nGPM  {match.gpm or '—'}    XPM  {match.xpm or '—'}")
        stats.setObjectName("muted")
        stats.setFixedWidth(165)
        layout.addWidget(stats)
        mode = "Рейтинг" if match.is_ranked else "Обычная"
        when = match.started_at.astimezone().strftime("%d %b · %H:%M")
        duration = f"{match.duration // 60}:{match.duration % 60:02d}"
        meta = QLabel(f"{mode} · {match.source}\n{duration} · {when}")
        meta.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        meta.setObjectName("muted")
        meta.setFixedWidth(125)
        layout.addWidget(meta)
        mmr = QLabel(f"{mmr_delta:+d} MMR" if mmr_delta is not None else "MMR неизвестен")
        mmr.setStyleSheet(
            f"font-weight: 800; color: {COLORS['green'] if (mmr_delta or 0) >= 0 else COLORS['red']};"
            if mmr_delta is not None else f"color: {COLORS['muted']};"
        )
        mmr.setFixedWidth(105)
        mmr.setWordWrap(True)
        mmr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(mmr)
        details = QPushButton("Подробнее")
        details.setFixedWidth(95)
        details.clicked.connect(self.show_details)
        layout.addWidget(details)

    def _update_image(self) -> None:
        pixmap = self.images.pixmap(self.hero_id)
        self.portrait.setPixmap(pixmap.scaled(self.portrait.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))

    def _image_ready(self, hero_id: int) -> None:
        if hero_id == self.hero_id:
            self._update_image()

    def show_details(self) -> None:
        MatchDetailsDialog(
            self.match,
            self.catalog.get(self.hero_id).localized_name,
            self.catalog,
            self.images,
            True,
            self,
        ).exec()


class DashboardPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("Главная")
        title.setObjectName("title")
        self.subtitle = QLabel("Локальные данные загружены")
        self.subtitle.setObjectName("muted")
        title_box.addWidget(title)
        title_box.addWidget(self.subtitle)
        header.addLayout(title_box)
        header.addStretch()
        self.refresh_button = QPushButton("Обновить данные")
        self.refresh_button.setObjectName("primary")
        header.addWidget(self.refresh_button)
        layout.addLayout(header)
        stats = QHBoxLayout()
        self.mmr = StatCard("Текущий MMR", "—", COLORS["purple2"])
        self.today = StatCard("Изменение сегодня", "0")
        self.winrate = StatCard("Винрейт", "—")
        self.streak = StatCard("Текущая серия", "—")
        self.latest = StatCard("Последнее изменение MMR", "Нет данных")
        for card in (self.mmr, self.today, self.latest, self.winrate, self.streak):
            stats.addWidget(card, 1)
        layout.addLayout(stats)
        chart_card = QFrame()
        chart_card.setProperty("card", True)
        chart_layout = QVBoxLayout(chart_card)
        chart_title = QLabel("Динамика рейтинга")
        chart_title.setObjectName("sectionTitle")
        self.chart = MMRChart()
        chart_layout.addWidget(chart_title)
        chart_layout.addWidget(self.chart)
        layout.addWidget(chart_card, 1)
        win_card = QFrame()
        win_card.setProperty("card", True)
        win_layout = QVBoxLayout(win_card)
        self.win_label = QLabel("Последние матчи")
        self.win_label.setObjectName("sectionTitle")
        self.bar = WinrateBar()
        win_layout.addWidget(self.win_label)
        win_layout.addWidget(self.bar)
        layout.addWidget(win_card)


class MatchesPage(QWidget):
    filter_changed = Signal(bool)
    force_refresh_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        header = QHBoxLayout()
        title = QLabel("Матчи")
        title.setObjectName("title")
        header.addWidget(title)
        header.addStretch()
        self.all_button = QPushButton("Все матчи")
        self.ranked_button = QPushButton("Рейтинговые")
        for button in (self.all_button, self.ranked_button):
            button.setCheckable(True)
        self.all_button.setChecked(True)
        group = QButtonGroup(self)
        group.setExclusive(True)
        group.addButton(self.all_button)
        group.addButton(self.ranked_button)
        self.all_button.clicked.connect(lambda: self.filter_changed.emit(False))
        self.ranked_button.clicked.connect(lambda: self.filter_changed.emit(True))
        header.addWidget(self.all_button)
        header.addWidget(self.ranked_button)
        self.force_refresh = QPushButton("Запросить refresh OpenDota")
        self.force_refresh.setToolTip(
            "Ручной POST /players/{account_id}/refresh; ограничен по частоте"
        )
        self.force_refresh.clicked.connect(self.force_refresh_requested)
        header.addWidget(self.force_refresh)
        layout.addLayout(header)
        self.summary = QLabel("История ещё не загружена")
        self.summary.setObjectName("muted")
        layout.addWidget(self.summary)
        self.sync_status = QLabel("Источники матчей: ожидание первой проверки")
        self.sync_status.setObjectName("muted")
        self.sync_status.setWordWrap(True)
        layout.addWidget(self.sync_status)
        self.link_status = QLabel("Привязка MMR: нет ожидающих событий")
        self.link_status.setObjectName("muted")
        layout.addWidget(self.link_status)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content = QWidget()
        self.cards = QVBoxLayout(self.content)
        self.cards.setContentsMargins(0, 6, 6, 6)
        self.cards.setSpacing(10)
        self.cards.addStretch()
        self.scroll.setWidget(self.content)
        layout.addWidget(self.scroll, 1)


class HeroesPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        header = QHBoxLayout()
        title = QLabel("Герои")
        title.setObjectName("title")
        header.addWidget(title)
        header.addStretch()
        self.sort = QComboBox()
        self.sort.addItems(["По количеству игр", "По винрейту", "По заработанному MMR"])
        header.addWidget(self.sort)
        layout.addLayout(header)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.content = QWidget()
        self.grid = QGridLayout(self.content)
        self.grid.setSpacing(12)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self.content)
        layout.addWidget(self.scroll, 1)


class MatchPlayerCard(QFrame):
    def __init__(
        self,
        player: MatchPlayer,
        my_account_id: int | None,
        public: PlayerPublicData | None,
        catalog: HeroCatalog,
        images: HeroImageCache,
        avatars: AvatarImageCache,
    ) -> None:
        super().__init__()
        self.player = player
        self.public = public
        self.catalog = catalog
        self.images = images
        self.avatars = avatars
        self.setProperty("playerCard", True)
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(8)

        top = QHBoxLayout()
        self.avatar = QLabel()
        self.avatar.setFixedSize(58, 58)
        self._update_avatar()
        avatars.image_ready.connect(self._avatar_ready)
        top.addWidget(self.avatar)
        identity = QVBoxLayout()
        name = public.profile.personaname if public and public.profile.personaname else f"ID {player.account_id}"
        nickname = QLabel(name)
        nickname.setStyleSheet("font-size: 17px; font-weight: 800;")
        nickname.setWordWrap(True)
        nickname.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        identity.addWidget(nickname)
        badges = QHBoxLayout()
        team = QLabel("Radiant" if player.team == TEAM_RADIANT else "Dire")
        team.setObjectName("radiantBadge" if player.team == TEAM_RADIANT else "direBadge")
        team.setToolTip(
            f"Стабильная запись #{player.record_index + 1}; технический m_nPlayerSlot={player.player_slot}"
        )
        badges.addWidget(team)
        if player.account_id == my_account_id:
            myself = QLabel("Я")
            myself.setObjectName("selfBadge")
            badges.addWidget(myself)
        badges.addStretch()
        identity.addLayout(badges)
        rank_value = public.profile.rank_tier if public and public.profile.rank_tier is not None else player.rank_tier
        rank = QLabel(f"Rank tier: {rank_value}" if rank_value is not None else "Rank tier: недоступен")
        rank.setObjectName("muted")
        identity.addWidget(rank)
        top.addLayout(identity, 1)

        hero_box = QVBoxLayout()
        hero_title = QLabel("ТЕКУЩИЙ ГЕРОЙ")
        hero_title.setObjectName("muted")
        hero_title.setStyleSheet(f"color: {COLORS['muted']}; font-size: 10px; font-weight: 800;")
        hero_box.addWidget(hero_title)
        self.current_portrait = QLabel()
        self.current_portrait.setFixedSize(104, 58)
        self.current_portrait.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.current_label = QLabel()
        self.current_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.current_label.setStyleSheet("font-weight: 800;")
        self._update_current_hero()
        images.image_ready.connect(self._hero_ready)
        hero_box.addWidget(self.current_portrait)
        hero_box.addWidget(self.current_label)
        top.addLayout(hero_box)
        box.addLayout(top)

        account = QLabel(f"Dotabuff ID: {player.account_id}")
        account.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        account.setObjectName("muted")
        box.addWidget(account)

        popular_title = QLabel("Most Played Heroes · доступная история OpenDota")
        popular_title.setObjectName("muted")
        popular_title.setWordWrap(True)
        box.addWidget(popular_title)
        popular = QHBoxLayout()
        heroes = public.popular_heroes[:2] if public else ()
        if not heroes:
            no_data = QLabel("Нет данных")
            no_data.setObjectName("muted")
            popular.addWidget(no_data)
        for row in heroes:
            mini = QFrame()
            mini.setProperty("miniHero", True)
            mini_box = QHBoxLayout(mini)
            mini_box.setContentsMargins(6, 5, 7, 5)
            portrait = QLabel()
            portrait.setFixedSize(48, 28)
            portrait.setPixmap(
                images.pixmap(row.hero_id).scaled(
                    portrait.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            mini_box.addWidget(portrait)
            winrate = "—" if row.winrate is None else f"{row.winrate:.2f}%"
            detail = QLabel(
                f"{catalog.get(row.hero_id).localized_name}\n{row.games} игр · {winrate} WR"
            )
            detail.setStyleSheet("font-size: 11px; font-weight: 600;")
            mini_box.addWidget(detail, 1)
            popular.addWidget(mini, 1)
        box.addLayout(popular)

        actions = QHBoxLayout()
        copy = QPushButton("Копировать ID")
        copy.setStyleSheet("padding: 7px 8px; font-size: 11px;")
        copy.clicked.connect(
            lambda _checked=False, value=str(player.account_id): QApplication.clipboard().setText(value)
        )
        link = QPushButton("Открыть Dotabuff")
        link.setStyleSheet("padding: 7px 8px; font-size: 11px;")
        link.clicked.connect(
            lambda _checked=False, account_id=player.account_id: webbrowser.open(
                f"https://www.dotabuff.com/players/{account_id}"
            )
        )
        actions.addWidget(copy)
        actions.addWidget(link)
        box.addLayout(actions)

    def _update_avatar(self) -> None:
        url = self.public.profile.avatar_url if self.public else ""
        pixmap = self.avatars.pixmap(self.player.account_id, url)
        self.avatar.setPixmap(
            pixmap.scaled(self.avatar.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                          Qt.TransformationMode.SmoothTransformation)
        )

    def _avatar_ready(self, account_id: int) -> None:
        if account_id == self.player.account_id:
            self._update_avatar()

    def _update_current_hero(self) -> None:
        if self.player.hero_state == "confirmed" and self.player.hero_id:
            hero_id = self.player.hero_id
            self.current_label.setText(self.catalog.get(hero_id).localized_name)
            self.current_portrait.setPixmap(
                self.images.pixmap(hero_id).scaled(
                    self.current_portrait.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        else:
            state = self.player.hero_state
            labels = {
                "not_picked": "Герой не выбран",
                "hidden": "Пик скрыт",
                "unavailable": "Информация недоступна",
            }
            self.current_label.setText(labels.get(state, "Информация недоступна"))
            self.current_portrait.setPixmap(
                self.images.placeholder((104, 58)).scaled(self.current_portrait.size())
            )

    def _hero_ready(self, hero_id: int) -> None:
        if self.player.hero_id == hero_id:
            self._update_current_hero()


class PlayersPage(QWidget):
    def __init__(self, catalog: HeroCatalog, images: HeroImageCache, avatars: AvatarImageCache) -> None:
        super().__init__()
        self.catalog = catalog
        self.images = images
        self.avatars = avatars
        self.snapshot: PlayerSnapshot | None = None
        self.my_account_id: int | None = None
        self.public_data: dict[int, PlayerPublicData] = {}
        self.pick_source_status = (
            "Пики: client.dll → C_DOTA_PlayerResource → PlayerID_t → "
            "m_nSelectedHeroID; нулевые и скрытые пики не угадываются"
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 24)
        outer.setSpacing(10)
        title = QLabel("Игроки матча")
        title.setObjectName("title")
        outer.addWidget(title)
        self.status = QLabel("ID недоступен · ожидание данных из Dota 2")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)
        self.pick_status = QLabel(self.pick_source_status)
        self.pick_status.setObjectName("muted")
        self.pick_status.setWordWrap(True)
        outer.addWidget(self.pick_status)

        columns = QHBoxLayout()
        columns.setSpacing(14)
        self.radiant_cards = self._team_column(columns, "Radiant", COLORS["green"])
        self.dire_cards = self._team_column(columns, "Dire", COLORS["red"])
        outer.addLayout(columns, 1)
        self._show_empty(self.radiant_cards)
        self._show_empty(self.dire_cards)

    @staticmethod
    def _team_column(parent: QHBoxLayout, title: str, color: str) -> QVBoxLayout:
        frame = QFrame()
        frame.setProperty("card", True)
        frame_box = QVBoxLayout(frame)
        frame_box.setContentsMargins(12, 12, 12, 12)
        heading = QLabel(title)
        heading.setStyleSheet(f"font-size: 18px; font-weight: 800; color: {color};")
        frame_box.addWidget(heading)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        cards = QVBoxLayout(content)
        cards.setContentsMargins(0, 4, 0, 0)
        cards.setSpacing(10)
        cards.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(content)
        frame_box.addWidget(scroll, 1)
        parent.addWidget(frame, 1)
        return cards

    @staticmethod
    def _show_empty(layout: QVBoxLayout) -> None:
        empty = QLabel("ID недоступен")
        empty.setObjectName("muted")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(empty)

    def set_unavailable(self, reason: str) -> None:
        self.snapshot = None
        self.status.setText(f"ID недоступен · {reason}")
        for layout in (self.radiant_cards, self.dire_cards):
            clear_layout(layout)
            self._show_empty(layout)

    def set_snapshot(self, snapshot: PlayerSnapshot, my_account_id: int | None) -> None:
        self.snapshot = snapshot
        self.my_account_id = my_account_id
        self._render()

    def set_public_data(self, data: dict[int, PlayerPublicData]) -> None:
        self.public_data.update(data)
        self._render()

    def _render(self) -> None:
        if self.snapshot is None:
            return
        snapshot = self.snapshot
        for layout in (self.radiant_cards, self.dire_cards):
            clear_layout(layout)
        if not snapshot.players:
            self.status.setText(
                "ID недоступен · матч не найден / игрок не в матче · "
                f"исходных записей: {snapshot.raw_count} · capacity: {snapshot.capacity}"
            )
            self._show_empty(self.radiant_cards)
            self._show_empty(self.dire_cards)
            return
        details = [
            f"исходных записей: {snapshot.raw_count}",
            f"валидных ID: {len(snapshot.players)}",
            f"Radiant: {len(snapshot.radiant)}/5",
            f"Dire: {len(snapshot.dire)}/5",
            f"отброшено: {snapshot.discarded_count}",
        ]
        if snapshot.duplicate_count:
            details.append(f"дубликатов: {snapshot.duplicate_count}")
        if snapshot.read_error_count:
            details.append(f"ошибок чтения: {snapshot.read_error_count}")
        confirmed_heroes = sum(player.hero_state == "confirmed" for player in snapshot.players)
        details.append(f"подтверждённых героев: {confirmed_heroes}")
        if snapshot.hero_read_error_count:
            details.append(f"ошибок чтения героев: {snapshot.hero_read_error_count}")
        self.status.setText(" · ".join(details))
        for player in snapshot.radiant:
            self.radiant_cards.addWidget(self._card(player))
        for player in snapshot.dire:
            self.dire_cards.addWidget(self._card(player))
        if not snapshot.radiant:
            self._show_empty(self.radiant_cards)
        if not snapshot.dire:
            self._show_empty(self.dire_cards)

    def _card(self, player: MatchPlayer) -> MatchPlayerCard:
        return MatchPlayerCard(
            player,
            self.my_account_id,
            self.public_data.get(player.account_id),
            self.catalog,
            self.images,
            self.avatars,
        )


class AnalyticsPage(QWidget):
    period_changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        header = QHBoxLayout()
        title = QLabel("MMR и аналитика")
        title.setObjectName("title")
        header.addWidget(title)
        header.addStretch()
        periods = QButtonGroup(self)
        periods.setExclusive(True)
        for label, key in (("День", "day"), ("Неделя", "week"), ("Месяц", "month"), ("Всё время", "all")):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setChecked(key == "all")
            button.clicked.connect(lambda _checked=False, value=key: self.period_changed.emit(value))
            periods.addButton(button)
            header.addWidget(button)
        layout.addLayout(header)
        grid = QGridLayout()
        names = [
            ("today", "Сегодня"), ("yesterday", "Вчера"),
            ("week", "Последние 7 дней"), ("calendar_week", "Текущая неделя"),
            ("month", "Последние 30 дней"), ("calendar_month", "Текущий месяц"),
            ("all", "Всё время"), ("range", "Максимум / минимум"),
        ]
        self.cards: dict[str, StatCard] = {}
        for idx, (key, label) in enumerate(names):
            card = StatCard(label, "—")
            self.cards[key] = card
            grid.addWidget(card, idx // 4, idx % 4)
        layout.addLayout(grid)
        chart_card = QFrame()
        chart_card.setProperty("card", True)
        box = QVBoxLayout(chart_card)
        self.chart_title = QLabel("Вся подтверждённая история")
        self.chart_title.setObjectName("sectionTitle")
        self.chart = MMRChart()
        box.addWidget(self.chart_title)
        box.addWidget(self.chart)
        layout.addWidget(chart_card, 1)
        self.session = QLabel("Изменений: 0")
        self.session.setObjectName("muted")
        layout.addWidget(self.session)
        self.coverage = QLabel("")
        self.coverage.setStyleSheet(f"color: {COLORS['red']}; font-weight: 700;")
        layout.addWidget(self.coverage)


class SettingsPage(QWidget):
    save_requested = Signal(object)

    def __init__(self, config: AppConfig, accounts: list[SteamAccount]) -> None:
        super().__init__()
        self.config = config
        self.accounts = accounts
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 24)
        title = QLabel("Настройки")
        title.setObjectName("title")
        outer.addWidget(title)
        card = QFrame()
        card.setProperty("card", True)
        form = QFormLayout(card)
        form.setContentsMargins(22, 20, 22, 20)
        form.setSpacing(14)
        self.account = QComboBox()
        for item in accounts:
            self.account.addItem(f"{item.display_name} · {item.account_id}", item.account_id)
        self.account.addItem("Указать Account ID вручную", None)
        index = self.account.findData(config.account_id)
        self.account.setCurrentIndex(max(0, index))
        self.manual = QLineEdit(str(config.account_id or ""))
        self.manual.setPlaceholderText("Например, 123456789")
        self.sync_interval = QSpinBox()
        self.sync_interval.setRange(1, 1440)
        self.sync_interval.setValue(config.match_sync_interval_minutes)
        self.poll_interval = QSpinBox()
        self.poll_interval.setRange(1, 300)
        self.poll_interval.setValue(round(config.poll_interval_seconds))
        self.notifications = QCheckBox("Показывать уведомления о матчах и MMR")
        self.notifications.setChecked(config.notifications_enabled)
        self.startup = QCheckBox("Запускать вместе с Windows")
        self.startup.setChecked(config.launch_with_windows)
        self.minimize = QCheckBox("Сворачивать в системный трей")
        self.minimize.setChecked(config.minimize_to_tray)
        form.addRow("Steam-аккаунт", self.account)
        form.addRow("Ручной Account ID", self.manual)
        form.addRow("Синхронизация матчей, мин", self.sync_interval)
        form.addRow("Опрос MMR, сек", self.poll_interval)
        form.addRow("", self.notifications)
        form.addRow("", self.startup)
        form.addRow("", self.minimize)
        self.diag = QLabel("Источники матчей: ожидание синхронизации\nMMR-reader: инициализация")
        self.diag.setObjectName("muted")
        self.diag.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form.addRow("Диагностика", self.diag)
        outer.addWidget(card)
        actions = QHBoxLayout()
        actions.addStretch()
        save = QPushButton("Сохранить настройки")
        save.setObjectName("primary")
        save.clicked.connect(self._save)
        actions.addWidget(save)
        outer.addLayout(actions)
        outer.addStretch()

    def _save(self) -> None:
        account_id = self.account.currentData()
        if account_id is None:
            try:
                account_id = int(self.manual.text().strip())
            except ValueError:
                QMessageBox.warning(self, "Account ID", "Введите числовой Account ID.")
                return
        account = next((row for row in self.accounts if row.account_id == account_id), None)
        from dataclasses import replace
        try:
            updated = replace(
                self.config,
                account_id=account_id,
                steam_id64=account.steam_id64 if account else None,
                account_name=account.display_name if account else "",
                match_sync_interval_minutes=self.sync_interval.value(),
                poll_interval_seconds=float(self.poll_interval.value()),
                notifications_enabled=self.notifications.isChecked(),
                launch_with_windows=self.startup.isChecked(),
                minimize_to_tray=self.minimize.isChecked(),
            )
            updated.validate()
        except ValueError as exc:
            QMessageBox.warning(self, "Настройки", str(exc))
            return
        self.save_requested.emit(updated)


class MainWindow(QMainWindow):
    refresh_requested = Signal()
    force_refresh_requested = Signal()
    config_saved = Signal(object)
    exit_requested = Signal()

    def __init__(
        self,
        storage: Storage,
        config: AppConfig,
        accounts: list[SteamAccount],
        catalog: HeroCatalog,
        images: HeroImageCache,
        avatars: AvatarImageCache,
    ) -> None:
        super().__init__()
        self.storage = storage
        self.config = config
        self.catalog = catalog
        self.images = images
        self.avatars = avatars
        self.ranked_only = False
        self.analytics_period = "all"
        self.setWindowTitle("DotaMMRTracker 2.1")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(1050, 700)
        self.resize(1260, 820)
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(205)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(14, 22, 14, 18)
        brand = QLabel("◈  DOTA MMR")
        brand.setStyleSheet(f"font-size: 18px; font-weight: 800; color: {COLORS['purple2']}; padding: 0 8px 20px;")
        side.addWidget(brand)
        self.stack = QStackedWidget()
        self.dashboard = DashboardPage()
        self.matches = MatchesPage()
        self.players = PlayersPage(catalog, images, avatars)
        self.heroes = HeroesPage()
        self.analytics = AnalyticsPage()
        self.settings = SettingsPage(config, accounts)
        pages = [
            ("⌂  Главная", self.dashboard),
            ("▤  Матчи", self.matches),
            ("◉  Игроки матча", self.players),
            ("♜  Герои", self.heroes),
            ("⌁  MMR и аналитика", self.analytics),
            ("⚙  Настройки", self.settings),
        ]
        group = QButtonGroup(self)
        group.setExclusive(True)
        for idx, (name, page) in enumerate(pages):
            button = QPushButton(name)
            button.setProperty("nav", True)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, target=idx: self.stack.setCurrentIndex(target))
            group.addButton(button)
            side.addWidget(button)
            self.stack.addWidget(page)
            if idx == 0:
                button.setChecked(True)
        side.addStretch()
        version = QLabel("2.1 · OpenDota + локальный кеш")
        version.setObjectName("muted")
        version.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(version)
        layout.addWidget(sidebar)
        layout.addWidget(self.stack, 1)
        self.dashboard.refresh_button.clicked.connect(self.refresh_requested)
        self.matches.filter_changed.connect(self._filter_changed)
        self.matches.force_refresh_requested.connect(self.force_refresh_requested)
        self.heroes.sort.currentIndexChanged.connect(lambda _index: self.refresh())
        self.analytics.period_changed.connect(self._analytics_period_changed)
        self.dashboard.chart.point_clicked.connect(self._chart_point_clicked)
        self.analytics.chart.point_clicked.connect(self._chart_point_clicked)
        self.settings.save_requested.connect(self.config_saved)
        self.refresh()

    def _filter_changed(self, ranked: bool) -> None:
        self.ranked_only = ranked
        self.refresh()

    def _analytics_period_changed(self, period: str) -> None:
        self.analytics_period = period
        self.refresh()

    def closeEvent(self, event) -> None:
        if self.config.minimize_to_tray:
            event.ignore()
            self.hide()
        else:
            event.accept()
            self.exit_requested.emit()

    def refresh(self, current_mmr: int | None = None, session_change: int = 0) -> None:
        account_id = self.config.account_id
        if account_id is None:
            self.dashboard.subtitle.setText("Выберите Steam-аккаунт в настройках")
            return
        matches = self.storage.list_matches(account_id, 20, self.ranked_only)
        all_matches = self.storage.list_matches(account_id, 20, False)
        changes = self.storage.list_changes(20, account_id)
        if current_mmr is None:
            current_mmr = self.storage.get_last_mmr(account_id)
        mmr = summarize_mmr_periods(changes, current_mmr)
        links = self.storage.change_match_links(account_id)
        match_by_change: dict[int, MatchRecord] = {}
        tooltips: dict[int, str] = {}
        for change in changes:
            if change.id is None:
                continue
            status, match_id = links.get(change.id, ("pending", None))
            match = self.storage.get_match(account_id, match_id) if match_id is not None else None
            if match is not None:
                match_by_change[change.id] = match
                hero = self.catalog.get(match.hero_id).localized_name
                result = "Победа" if match.won is True else "Поражение" if match.won is False else "Результат неизвестен"
                image_path = self.images.path_for(match.hero_id)
                image = f'<img src="{image_path.as_uri()}" width="72" height="42"><br>' if image_path.is_file() else ""
                tooltips[change.id] = (
                    f"{image}<b>{hero}</b> · {result}<br>"
                    f"{change.delta:+d} MMR · рейтинг {change.new_mmr}<br>"
                    f"{match.started_at.astimezone().strftime('%d.%m.%Y %H:%M')} · Match ID {match.match_id}"
                )
            elif status == "unavailable":
                tooltips[change.id] = (
                    f"{change.delta:+d} MMR · рейтинг {change.new_mmr}<br>"
                    "Данные этого матча больше не хранятся локально"
                )
        winrate = summarize_winrate(matches)
        self.dashboard.mmr.value.setText(str(current_mmr) if current_mmr is not None else "—")
        self.dashboard.today.value.setText(fmt_delta(mmr.today))
        self.dashboard.today.value.setStyleSheet(f"color: {COLORS['green'] if mmr.today >= 0 else COLORS['red']};")
        latest = changes[0] if changes else None
        if latest:
            self.dashboard.latest.value.setText(
                f"{fmt_delta(latest.delta)} MMR\n"
                f"{datetime.fromisoformat(latest.timestamp).astimezone().strftime('%H:%M')}"
            )
            latest_color = COLORS["green"] if latest.delta > 0 else COLORS["red"] if latest.delta < 0 else COLORS["muted"]
            self.dashboard.latest.value.setStyleSheet(f"color: {latest_color};")
        else:
            self.dashboard.latest.value.setText("Нет данных")
            self.dashboard.latest.value.setStyleSheet(f"color: {COLORS['muted']};")
        self.dashboard.winrate.value.setText(f"{winrate.winrate:.1f}%" if winrate.winrate is not None else "—")
        streak = (f"{winrate.streak} побед" if winrate.streak > 0 else
                  f"{abs(winrate.streak)} поражений" if winrate.streak < 0 else "—")
        self.dashboard.streak.value.setText(streak)
        self.dashboard.win_label.setText(f"{winrate.wins} побед · {winrate.losses} поражений · {winrate.played} матчей")
        self.dashboard.bar.set_ratio(winrate.wins / winrate.played if winrate.played else 0)
        self.dashboard.chart.set_changes(
            changes,
            current_mmr,
            match_by_change=match_by_change,
            link_state_by_change=links,
            tooltip_by_change=tooltips,
        )
        self._refresh_matches(matches)
        self._refresh_heroes(all_matches)
        pending, ambiguous = self.storage.mmr_link_summary(account_id)
        if ambiguous:
            self.matches.link_status.setText(
                f"Привязка MMR: {ambiguous} неоднозначно, {pending} ожидает OpenDota"
            )
        elif pending:
            self.matches.link_status.setText(f"Привязка MMR: ожидается для {pending} события")
        else:
            self.matches.link_status.setText("Привязка MMR: все доступные события обработаны")
        mapping = {
            "today": mmr.today, "yesterday": mmr.yesterday, "week": mmr.last_7_days,
            "calendar_week": mmr.calendar_week, "month": mmr.last_30_days,
            "calendar_month": mmr.calendar_month, "all": mmr.all_time,
        }
        for key, value in mapping.items():
            self.analytics.cards[key].value.setText(fmt_delta(value))
            self.analytics.cards[key].value.setStyleSheet(f"color: {COLORS['green'] if value >= 0 else COLORS['red']};")
        self.analytics.cards["range"].value.setText(f"{mmr.maximum or '—'} / {mmr.minimum or '—'}")
        chart_changes = changes
        title = "Вся подтверждённая история"
        if self.analytics_period != "all":
            days = {"day": 1, "week": 7, "month": 30}[self.analytics_period]
            cutoff = datetime.now().astimezone() - timedelta(days=days)
            chart_changes = [
                row for row in changes
                if datetime.fromisoformat(row.timestamp).astimezone() >= cutoff
            ]
            title = {"day": "Последние 24 часа", "week": "Последние 7 дней", "month": "Последние 30 дней"}[self.analytics_period]
        self.analytics.chart_title.setText(title)
        selected_ids = {row.id for row in chart_changes if row.id is not None}
        self.analytics.chart.set_changes(
            chart_changes,
            current_mmr,
            match_by_change={key: value for key, value in match_by_change.items() if key in selected_ids},
            link_state_by_change={key: value for key, value in links.items() if key in selected_ids},
            tooltip_by_change={key: value for key, value in tooltips.items() if key in selected_ids},
        )
        coverage_start = None
        if self.analytics_period != "all":
            coverage_start = datetime.now().astimezone() - timedelta(
                days={"day": 1, "week": 7, "month": 30}[self.analytics_period]
            )
        complete = self.storage.mmr_history_is_complete_since(account_id, coverage_start)
        self.analytics.coverage.setText("" if complete else "Данные за период неполные")
        self.analytics.session.setText(f"Подтверждённых изменений: {mmr.changes} · За текущую сессию: {fmt_delta(session_change)}")

    def _refresh_matches(self, matches: list[MatchRecord]) -> None:
        clear_layout(self.matches.cards)
        self._match_cards: dict[int, MatchCard] = {}
        summary = summarize_winrate(matches)
        self.matches.summary.setText(
            f"Показано {len(matches)} · {summary.wins} побед · {summary.losses} поражений · "
            + (f"винрейт {summary.winrate:.1f}%" if summary.winrate is not None else "винрейт недоступен")
        )
        if not matches:
            empty = QLabel("Нет доступных матчей. Проверьте Account ID и приватность профиля.")
            empty.setObjectName("muted")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.matches.cards.addWidget(empty)
        for row in matches:
            linked = self.storage.linked_mmr_for_match(row.account_id, row.match_id)
            card = MatchCard(
                    row,
                    self.catalog,
                    self.images,
                    linked.delta if linked else None,
                )
            self._match_cards[row.match_id] = card
            self.matches.cards.addWidget(card)
        self.matches.cards.addStretch()

    @Slot(object)
    def _chart_point_clicked(self, change: MMRChange) -> None:
        if change.id is None:
            return
        status, match_id = self.storage.change_match_links(
            self.config.account_id or 0
        ).get(change.id, ("pending", None))
        if match_id is None:
            self.stack.setCurrentWidget(self.analytics)
            if status == "unavailable":
                QMessageBox.information(
                    self,
                    "Матч не хранится",
                    "Данные этого матча больше не хранятся локально. Историческая догрузка отключена.",
                )
            return
        match = self.storage.get_match(self.config.account_id or 0, match_id)
        if match is None:
            self.stack.setCurrentWidget(self.analytics)
            QMessageBox.information(
                self,
                "Матч не хранится",
                "Данные этого матча больше не хранятся локально. Историческая догрузка отключена.",
            )
            return
        self.stack.setCurrentWidget(self.matches)
        self._refresh_matches(self.storage.list_matches(match.account_id, 20, self.ranked_only))
        card = self._match_cards.get(match_id)
        if card is not None:
            card.setProperty("highlight", True)
            card.style().unpolish(card)
            card.style().polish(card)
            self.matches.scroll.ensureWidgetVisible(card, 0, 24)
            QTimer.singleShot(1800, lambda target=card: self._clear_match_highlight(target))

    @staticmethod
    def _clear_match_highlight(card: MatchCard) -> None:
        if card.parent() is None:
            return
        card.setProperty("highlight", False)
        card.style().unpolish(card)
        card.style().polish(card)

    def _refresh_heroes(self, matches: list[MatchRecord]) -> None:
        clear_layout(self.heroes.grid)
        summaries = summarize_heroes(matches)
        sort_index = self.heroes.sort.currentIndex()
        if sort_index == 1:
            summaries.sort(key=lambda item: (item.winrate or -1, item.matches), reverse=True)
        elif sort_index == 2:
            summaries.sort(key=lambda item: item.confirmed_mmr or 0, reverse=True)
        for idx, row in enumerate(summaries):
            card = QFrame()
            card.setProperty("card", True)
            box = QVBoxLayout(card)
            image = QLabel()
            image.setFixedHeight(92)
            image.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pixmap = self.images.pixmap(row.hero_id)
            image.setPixmap(pixmap.scaled(180, 92, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))
            title = QLabel(self.catalog.get(row.hero_id).localized_name)
            title.setStyleSheet("font-size: 16px; font-weight: 700;")
            details = QLabel(
                f"{row.matches} матчей · {row.wins}W / {row.losses}L\n"
                f"Винрейт {row.winrate if row.winrate is not None else '—'}% · KDA {row.average_kda or '—'}\n"
                f"GPM {row.average_gpm or '—'} · XPM {row.average_xpm or '—'}\n"
                "Связанный MMR: —"
            )
            details.setObjectName("muted")
            box.addWidget(image)
            box.addWidget(title)
            box.addWidget(details)
            self.heroes.grid.addWidget(card, idx // 3, idx % 3)

    def set_sync_status(self, text: str, last_sync: str | None = None) -> None:
        rendered = text + (f" · {last_sync}" if last_sync else "")
        self.dashboard.subtitle.setText(rendered)
        self.matches.sync_status.setText(rendered)
        self.settings.diag.setText(f"Источники матчей: {text}\nMMR-reader: {self.settings.diag.text().splitlines()[-1].removeprefix('MMR-reader: ')}")

    def set_tracker_status(self, text: str) -> None:
        first = self.settings.diag.text().splitlines()[0]
        self.settings.diag.setText(f"{first}\nMMR-reader: {text}")

    def set_player_snapshot(self, snapshot: PlayerSnapshot) -> None:
        self.players.set_snapshot(snapshot, self.config.account_id)

    def set_player_public_data(self, data: dict[int, PlayerPublicData]) -> None:
        self.players.set_public_data(data)

    def set_players_unavailable(self, message: str) -> None:
        self.players.set_unavailable(message)

    def apply_config(self, config: AppConfig) -> None:
        self.config = config
        self.settings.config = config
        if self.players.snapshot is not None:
            self.players.set_snapshot(self.players.snapshot, config.account_id)
        self.refresh()
