"""Lap times of the five driver levels, from downloaded race results, and the driver's own beside them.

The 60 Hz reader runs in this process and loses ticks if another thread keeps
the interpreter for more than 50 ms. Two things here would: reading a long lap
chart, so a process of its own does that, and filling a table with thousands
of cells, so the list only works out the visible ones.
"""
import math
import sys
from datetime import date
from itertools import groupby
from pathlib import Path
from statistics import median

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPointF, QProcess, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFrame, QHBoxLayout, QHeaderView,
                               QLineEdit, QScrollArea, QSizePolicy, QSplitter, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem, QTabBar, QTableView, QTableWidgetItem, QToolTip, QVBoxLayout, QWidget)

import stufenzeiten as sz
from gui.garage_tab import button, clock, label, table
from gui.style import HOVER, dec, font, icon, picture, text
from gui.track_outline import TrackOutline
from telemetry import own_times
from telemetry.names import short
from telemetry.theme import FIELD, INK, LEVELS as RAMP, LINE, MUTED, ON_YOU, PANEL, YOU, mix

NAMES = [name for name, _, _ in sz.STUFEN]
RANGES = [f"{low}–{high - 1}" if low and high < 10**6 else f"ab {low}" if low else f"unter {high}"
          for _, low, high in sz.STUFEN]
SHORT = [name.replace("Fortgeschritten", "Fortgeschr.") for name in NAMES]
METHOD = ("Typisch ist der Median der Fahrer einer Stufe, eingeteilt nach dem iRating vor dem Rennen. Renn-Pace ist der "
          "Median der sauberen Runden, ohne Startrunde, Vorfälle und Boxenstopps. Top 5 sind die ersten fünf im Ziel, "
          "eingeteilt nach dem iRating-Schnitt des Splits. Nur trockene Rennen, Zeiten über 107 % der schnellsten zählen "
          f"nicht. * unter {sz.MIN_ZEITEN} Fahrer, unsicher.\n"
          "Deine Zeiten kommen aus deinen iRacing-Aufzeichnungen und sind genauso gerechnet: je Quali und je Rennen eine "
          "Zeit, im Schnitt heißt der Median davon. Runden mit Vorfall zählen nicht.\n"
          f"Im Verlauf steht ein Punkt je Fahrtag mit mindestens {own_times.MIN_LAPS} trockenen Runden, bei einer Quali "
          "genügt eine. An Tagen ohne Quali oder Rennen zählt das Training. Auf heißer Strecke sind alle langsamer.")
SESSIONS = dict(quali=("Quali", "Qualis"), beste=("Rennen", "Rennen"), pace=("Rennen", "Rennen"))
WHERE = dict(race="Rennen", quali="Quali", other="Training")
OWN = 2  # the column with the driver's own time
MIN_DAYS = 3  # so many days on track show a development
HEAT = 10     # °C more on the track make a lap about one percent slower


def count(n):
    return f"{n:,}".replace(",", ".")


def splits(n):
    return f"{count(n)} Split" + "s" * (n != 1)


def day(iso):
    year, month, date = iso.split("-")
    return f"{date}.{month}.{year[2:]}"


def season_name(season):
    return "alle Saisons" if season == sz.ALLE else season


def pick(level, kind, top5):
    """A level's time for the lists: its typical driver, or the top five of its splits."""
    v = level[kind]
    if top5:
        return dict(zeit=v["top5"], n=5 * level["splits"] if v["top5"] else 0, source=splits(level["splits"]))
    return dict(zeit=v["zeit"], n=v["n"], source=f"{count(v['n'])} Fahrer")


def shown(value):
    """A lap time, marked when too few drivers stand behind it."""
    return clock(value["zeit"]) + ("*" if 0 < value["n"] < sz.MIN_ZEITEN else "")


def reference(values):
    """The fastest level that has enough drivers."""
    return next((v for v in reversed(values) if v["n"] >= sz.MIN_ZEITEN), None)


def standing(time, values):
    """Where a time stands: the best level whose typical driver is no faster, the next one up and the gap to it."""
    sure = [(i, v["zeit"]) for i, v in enumerate(values) if v["n"] >= sz.MIN_ZEITEN]
    level = max((i for i, t in sure if t >= time), default=None)
    ahead = min((i for i, t in sure if t < time and (level is None or i > level)), default=None)
    return level, ahead, None if ahead is None else time - dict(sure)[ahead]


def verdict(time, values):
    level, ahead, gap = standing(time, values)
    if ahead is None:
        return "" if level is None else f"schneller als ein typischer {NAMES[level]}"
    to_go = f"{dec(gap, '.3f')} s bis {NAMES[ahead]}"
    return to_go if level is None else f"Niveau {NAMES[level]}\n{to_go}"


def put(view, rows, own_row=None, own_column=None):
    """Fill a small table and make it as high as its rows. The driver's own row or column stands out."""
    view.setRowCount(len(rows))
    for i, contents in enumerate(rows):
        for j, content in enumerate(contents):
            cell = QTableWidgetItem(content)
            cell.setTextAlignment(Qt.AlignCenter if j else Qt.AlignLeft | Qt.AlignVCenter)
            cell.setFont(font(13, QFont.Medium) if j else font(13, QFont.DemiBold, "Segoe UI"))
            if content == "—" or content.endswith("*"):
                cell.setForeground(QColor(MUTED))
            elif own_row == i or own_column == j:
                cell.setForeground(QColor(YOU))
            view.setItem(i, j, cell)
    fit(view)


def fit(view):
    """As high as its rows, plus the scroll bar it needs in a narrow window."""
    bar = view.horizontalScrollBar()
    view.setFixedHeight(view.horizontalHeader().sizeHint().height() + view.rowHeight(0) * view.rowCount() + 14
                        + (bar.sizeHint().height() if bar.maximum() else 0))


class Overview(QAbstractTableModel):
    """One row per combination: dict(kombi, season, values, races, cars, own, level)."""
    resorted = Signal()
    HEAD = ["Klasse", "Strecke", "Du", *(f"{a}\n{b}" for a, b in zip(SHORT, RANGES)), "Rennen"]
    FIRST = OWN + 1  # the column of the first level

    def __init__(self):
        super().__init__()
        self.rows, self.column, self.falling = [], 0, False

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEAD)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return "  " * (section < OWN) + self.HEAD[section]
        if orientation == Qt.Horizontal and role == Qt.TextAlignmentRole and section < OWN:
            return Qt.AlignLeft | Qt.AlignVCenter

    def data(self, index, role=Qt.DisplayRole):
        row, column = self.rows[index.row()], index.column()
        (group, *place), races = row["kombi"], column == len(self.HEAD) - 1
        if column < 2:
            if role == Qt.UserRole:  # two lines, see TwoLines
                return [short(place[0]), place[1]] if column else [group, season_name(row["season"])]
            if role == Qt.ToolTipRole:
                return " · ".join(filter(None, place)) if column else ", ".join(row["cars"])
        elif role == Qt.TextAlignmentRole:
            return Qt.AlignCenter
        elif role == Qt.FontRole:
            return font(14, QFont.DemiBold if column == OWN else QFont.Medium)
        elif column == OWN:
            own = row["own"]
            if role == Qt.DisplayRole:
                return clock(own["zeit"]) if own else "—"
            if role == Qt.ForegroundRole:
                return QColor(YOU if own and own["here"] else MUTED)
            if role == Qt.ToolTipRole and own:
                return own["source"]
        elif role == Qt.DisplayRole:
            return count(row["races"]) if races else shown(row["values"][column - self.FIRST])
        elif role == Qt.ToolTipRole and not races:
            return row["values"][column - self.FIRST]["source"]
        elif role == Qt.ForegroundRole and not races and row["values"][column - self.FIRST]["n"] < sz.MIN_ZEITEN:
            return QColor(MUTED)

    def sort(self, column, order=Qt.AscendingOrder):
        self.column, self.falling = column, order == Qt.DescendingOrder
        self.show_rows(self.rows)
        self.resorted.emit()

    def key(self, row):
        group, track, variant = (part.casefold() for part in (row["kombi"][0], short(row["kombi"][1]), row["kombi"][2]))
        if self.column < 2:
            return (track, variant, group) if self.column else (group, track, variant)
        if self.column == OWN:
            return row["own"] and row["own"]["zeit"]
        return row["races"] if self.column == len(self.HEAD) - 1 else row["values"][self.column - self.FIRST]["zeit"]

    def show_rows(self, rows):
        self.beginResetModel()
        known = [row for row in rows if self.key(row) is not None]
        self.rows = sorted(known, key=self.key, reverse=self.falling) + [row for row in rows if self.key(row) is None]
        self.endResetModel()

    def find(self, kombi):
        return next((i for i, row in enumerate(self.rows) if row["kombi"] == kombi), None)


class Header(QHeaderView):
    """The sort arrow stands above the words, beside them is no room."""
    def paintSection(self, p, rect, section):
        p.save()
        super().paintSection(p, rect, section)
        p.restore()
        if section == self.sortIndicatorSection():
            x, y = rect.left() + 26 if section < OWN else rect.center().x() + .5, rect.top() + 5
            tip, base = (y, y + 4) if self.sortIndicatorOrder() == Qt.AscendingOrder else (y + 4, y)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(INK))
            p.drawPolygon([QPointF(x - 4, base), QPointF(x + 4, base), QPointF(x, tip)])


class TwoLines(QStyledItemDelegate):
    def paint(self, p, option, index):
        cell = QStyleOptionViewItem(option)
        self.initStyleOption(cell, index)
        cell.widget.style().drawControl(QStyle.CE_ItemViewItem, cell, p, cell.widget)
        p.save()
        box = option.rect.adjusted(10, 4, -4, -4)
        first, second = index.data(Qt.UserRole)
        for line, color, weight, size, align in ((first, INK, QFont.DemiBold, 13, Qt.AlignTop),
                                                 (second, MUTED, QFont.Normal, 12, Qt.AlignBottom)):
            p.setFont(font(size, weight, "Segoe UI"))
            p.setPen(QColor(color))
            p.drawText(box, align | Qt.AlignLeft, p.fontMetrics().elidedText(line, Qt.ElideRight, box.width()))
        p.restore()


class Time(QStyledItemDelegate):
    """A time of the overview. The level the driver has reached stands on orange ground."""
    def paint(self, p, option, index):
        row = index.model().rows[index.row()]
        cell = QStyleOptionViewItem(option)
        self.initStyleOption(cell, index)
        cell.text = ""
        cell.widget.style().drawControl(QStyle.CE_ItemViewItem, cell, p, cell.widget)
        p.save()
        if row["level"] is not None and index.column() == Overview.FIRST + row["level"]:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(mix(YOU, PANEL, .24)))
            p.drawRoundedRect(QRectF(option.rect).adjusted(3, 9, -3, -9), 7, 7)
        p.setFont(index.data(Qt.FontRole))
        p.setPen(index.data(Qt.ForegroundRole) or QColor(INK))
        p.drawText(option.rect, Qt.AlignCenter, index.data())
        p.restore()


class Table(QTableView):
    """Class and track share what the times leave, but never get less than most names need."""
    def resizeEvent(self, event):
        super().resizeEvent(event)
        room = self.viewport().width() - sum(self.columnWidth(i) for i in range(OWN, self.model().columnCount()))
        group = max(96, min(200, room * 2 // 5))
        self.setColumnWidth(0, group)
        self.setColumnWidth(1, max(120, room - group))


def brushes(p):
    """What the charts are painted with: a line of writing and a bar, y is the middle of both."""
    def write(x, y, width, line, size=12, color=MUTED, bold=False, align=Qt.AlignLeft, figures=False):
        p.setFont(font(size, QFont.DemiBold if bold else QFont.Normal, *([] if figures else ["Segoe UI"])))
        p.setPen(QColor(color))
        p.drawText(QRectF(x, y - 12, width, 24), align | Qt.AlignVCenter, line)

    def bar(x, y, width, height, color, radius=0):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(x, y - height / 2, width, height), radius, radius)
    return write, bar


class LevelChart(QFrame):
    """One row per level on a common time axis: how the drivers spread, the top five of a split, and the driver."""
    LEFT, RIGHT, TOP, ROW, AXIS, LEGEND = 136, 118, 38, 47, 26, 34

    def __init__(self):
        super().__init__(objectName="card")
        self.levels, self.kind, self.picked, self.own, self.hover = [], "beste", [], None, None
        self.setMouseTracking(True)
        self.setMinimumWidth(400)
        self.setFixedHeight(self.TOP + len(NAMES) * self.ROW + self.AXIS + self.LEGEND)

    def show_levels(self, levels, kind, picked, own=None):
        """picked: per level the time to write on the right. own: the driver's time, if there is one."""
        self.levels, self.kind, self.picked, self.own = levels, kind, picked, own
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        values = [level[self.kind] for level in self.levels]
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            write, bar = brushes(p)

            def median_mark(x, y):
                bar(x - 3.5, y, 7, 24, PANEL)
                bar(x - 1.5, y, 3, 24, INK)

            def top_mark(x, y):
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(PANEL))
                p.drawEllipse(QPointF(x, y), 7.5, 7.5)
                p.setPen(QPen(QColor(INK), 2))
                p.drawEllipse(QPointF(x, y), 4.5, 4.5)

            marks = [t for v in values if v["n"] for t in
                     ([v["p10"], v["p90"]] if v["n"] >= sz.MIN_ZEITEN else [v["zeit"]]) + [v["top5"] or v["zeit"]]]
            if not marks:
                write(0, self.height() / 2, self.width(), "Für diese Auswahl gibt es keine Zeiten.", 14, align=Qt.AlignHCenter)
                return
            if self.own:
                marks.append(self.own["zeit"])
            low, high = min(marks), max(marks)
            pad = max(.05, (high - low) * .04)
            low, high = low - pad, high + pad
            width = self.width() - self.LEFT - self.RIGHT
            at = lambda t: self.LEFT + (t - low) / (high - low) * width
            bottom = self.TOP + len(values) * self.ROW

            if self.hover is not None:
                bar(6, self.TOP + (self.hover + .5) * self.ROW, self.width() - 12, self.ROW - 4, HOVER, 8)
            step = next((s for s in (.1, .2, .5, 1, 2, 5, 10, 20, 30, 60) if (high - low) / s * 50 <= width), 120)
            for n in range(math.ceil(low / step), math.floor(high / step) + 1):
                x = round(at(n * step)) + .5
                p.setPen(QPen(QColor(LINE), 1))
                p.drawLine(QPointF(x, self.TOP + 2), QPointF(x, bottom + 4))
                write(x - 40, bottom + 16, 80, clock(n * step)[:-2 if step < 1 else -4], align=Qt.AlignHCenter)

            best = reference(self.picked)
            for i, (v, chosen) in enumerate(zip(values, self.picked)):
                y = self.TOP + (i + .5) * self.ROW
                write(16, y - 9, self.LEFT - 20, NAMES[i], 14, INK, True)
                write(16, y + 10, self.LEFT - 20, chosen["source"])
                if v["n"] >= sz.MIN_ZEITEN:
                    bar(at(v["p10"]), y, at(v["p90"]) - at(v["p10"]), 2, RAMP[i])
                    bar(at(v["p25"]), y, max(4, at(v["p75"]) - at(v["p25"])), 16, RAMP[i], 4)
                if v["n"]:
                    median_mark(at(v["zeit"]), y)
                if v["top5"]:
                    top_mark(at(v["top5"]), y)
                x, room = self.width() - self.RIGHT, self.RIGHT - 14
                sure = chosen["n"] >= sz.MIN_ZEITEN
                write(x, y - 9 if chosen["n"] else y, room, shown(chosen), 18, INK if sure else MUTED, True, Qt.AlignRight,
                      True)
                if best and chosen["n"] and chosen is not best:
                    write(x, y + 11, room, dec(chosen["zeit"] - best["zeit"], "+.3f").replace("-", "−") + " s",
                          align=Qt.AlignRight)

            if self.own:
                x, line = at(self.own["zeit"]), f"Du  {clock(self.own['zeit'])}"
                bar(x - 1, (self.TOP + bottom) / 2 + 2, 2, bottom - self.TOP + 4, YOU)
                p.setFont(font(14))
                width = p.fontMetrics().horizontalAdvance(line) + 20
                left = min(max(8, x - width / 2), self.width() - width - 8)
                bar(left, 21, width, 24, YOU, 12)
                write(left, 21, width, line, 14, ON_YOU, True, Qt.AlignHCenter, True)

            x, y = 16, self.height() - 19
            for draw, name in ((lambda: median_mark(x + 9, y), "typischer Fahrer"),
                               (lambda: bar(x, y, 18, 12, RAMP[2], 4), "mittlere Hälfte"),
                               (lambda: bar(x, y, 18, 2, RAMP[2]), "10 bis 90 %"),
                               (lambda: top_mark(x + 9, y), "Top 5 im Split")):
                draw()
                write(x + 25, y, 120, name)
                x += 25 + p.fontMetrics().horizontalAdvance(name) + 16

    def mouseMoveEvent(self, event):
        row = int((event.position().y() - self.TOP) // self.ROW)
        row = row if 0 <= row < len(self.levels) else None
        if row != self.hover:
            self.hover = row
            self.update()
        if row is None:
            QToolTip.hideText()
        else:
            QToolTip.showText(event.globalPosition().toPoint(), self.describe(row), self)

    def leaveEvent(self, event):
        self.hover = None
        self.update()

    def describe(self, row):
        level = self.levels[row]
        v, best = level[self.kind], reference([other[self.kind] for other in self.levels])
        lines = [f"{NAMES[row]}, iRating {RANGES[row]}" + (f" (in den Daten meist um {count(round(level['ir']))})" if level["ir"] else "")]
        if v["n"]:
            gap = f", {dec((v['zeit'] / best['zeit'] - 1) * 100, '+.1f')} %" if best and v is not best else ""
            lines.append(f"{clock(v['zeit'])} typisch, Median von {count(v['n'])} Fahrern{gap}")
        if v["n"] >= sz.MIN_ZEITEN:
            lines.append(f"{clock(v['p25'])} bis {clock(v['p75'])} fährt die mittlere Hälfte")
            lines.append(f"{clock(v['p10'])} bis {clock(v['p90'])} fahren 10 bis 90 %")
        if v["top5"]:
            lines.append(f"{clock(v['top5'])} fahren die Top 5, Median aus {splits(level['splits'])}")
        if self.own and v["n"]:
            gap = self.own["zeit"] - v["zeit"]
            lines.append(f"Du bist {dec(abs(gap), '.3f')} s {'langsamer' if gap > 0 else 'schneller'} als typisch")
        return "\n".join(lines)


def certain(values):
    """Number and time of the levels that have enough drivers."""
    return [(i, v["zeit"]) for i, v in enumerate(values) if v["n"] >= sz.MIN_ZEITEN]


def compared(days, kind, saisons):
    """The days with the levels of their season beside them. Where it has none, those of the nearest season stand in
    and foreign is set: they give an idea, but the weather was another."""
    usable = {s: d for s, d in saisons.items() if d["fahrer"] >= sz.MIN_FAHRER and s != sz.ALLE} or saisons
    result = []
    for day_ in days:
        driven, season = date.fromisoformat(day_["date"]), day_["season"]
        if season not in usable:
            season = min(usable, key=lambda s: abs(driven - date.fromisoformat(usable[s]["von"])))
        result.append(dict(day_, foreign=season != day_["season"], levels=[level[kind] for level in usable[season]["stufen"]]))
    return result


def in_words(days):
    """What changed from the first day to the last: the headline, and what one has to know about it."""
    first, last = days[0], days[-1]
    gain = round(first["zeit"] - last["zeit"], 1)
    hotter = last["warm"] - first["warm"] if None not in (first["warm"], last["warm"]) else 0
    headline = f"Seit dem {day(first['date'])} " + (
        f"{dec(abs(gain), '.1f')} s {'schneller' if gain > 0 else 'langsamer'}" if gain else "gleich schnell")
    levels = [("damals", first), ("zuletzt", last)]
    if gain < 0 and hotter >= HEAT:
        headline += ", aber auf heißerer Strecke"
        levels.pop()  # that time tells about the heat, not about the driver
    named = []
    for when, day_ in levels:
        if certain(day_["levels"]) and not day_["foreign"]:
            level = standing(day_["zeit"], day_["levels"])[0]
            named.append((when, NAMES[level] if level is not None else f"unter {NAMES[certain(day_['levels'])[0][0]]}"))
    more = []
    if len({name for _, name in named}) < len(named):
        more.append(f"Niveau damals und zuletzt {named[0][1]}")
    elif named:
        more.append("Niveau " + ", ".join(f"{when} {name}" for when, name in named))
    if abs(hotter) >= HEAT:
        more.append(f"Strecke damals {dec(first['warm'], '.0f')} °C, zuletzt {dec(last['warm'], '.0f')} °C")
    return headline, "   ·   ".join(more)


def apart(places, room):
    """Move places on a line apart until each has room, all of them as little as possible."""
    places = list(places)
    for _ in range(100):
        for i in range(len(places) - 1):
            lack = max(0, room - (places[i + 1] - places[i])) / 2
            places[i], places[i + 1] = places[i] - lack, places[i + 1] + lack
    return places


class DayChart(QWidget):
    """A point per day on track. Every season has a field of its own, behind it the typical times of its levels."""
    LEFT, RIGHT, TOP, PLOT, AXIS, LEGEND = 46, 104, 22, 146, 54, 24
    INSET, GAP, PAD = 13, 8, 24  # beside the days of a season, between two seasons, above and below the times
    MONTHS = "Jan Feb Mär Apr Mai Jun Jul Aug Sep Okt Nov Dez".split()
    WORDS = dict(quali=("Quali", "beste Runde der Quali", "beste Runde im Training"),
                 beste=("Rennen", "beste Runde im Rennen", "beste Runde im Training"),
                 pace=("Rennen", "Median der Rennrunden", "Median der Trainingsrunden"))

    def __init__(self):
        super().__init__()
        self.days, self.kind, self.hover = [], "beste", None
        self.setMouseTracking(True)
        self.setMinimumWidth(380)
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def heightForWidth(self, width):
        """A wide chart is higher too, or the way would look flat."""
        return self.TOP + max(self.PLOT, min(2 * self.PLOT, round(.22 * width))) + self.AXIS + self.LEGEND

    def sizeHint(self):
        return QSize(560, self.heightForWidth(560))

    def show_days(self, days, kind):
        """days: at least two, as compared() has them."""
        self.days, self.kind, self.hover = days, kind, None
        self.update()

    def fields(self):
        """Per season its name, its days, where they stand, and the left and right edge of its field."""
        # Before the first results and after the last ones the seasons have no name.
        seasons = [(name, list(days)) for name, days in groupby(self.days, key=lambda d: d["season"] or d["date"][:4])]
        room = self.width() - self.LEFT - self.RIGHT - self.GAP * (len(seasons) - 1)
        inset = min(self.INSET, .2 * room / max(1, len(seasons)))
        step, left, result = (room - 2 * inset * len(seasons)) / max(1, len(self.days)), self.LEFT, []
        for name, days in seasons:
            right = left + 2 * inset + step * len(days)
            result.append((name, days, [left + inset + step * (i + .5) for i in range(len(days))], left, right))
            left = right + self.GAP
        return result

    def paintEvent(self, event):
        fields = self.fields()
        if not fields:
            return
        points = [(d, x) for _, days, places, *_ in fields for d, x in zip(days, places)]
        times = [t for d in self.days for t in (d["zeit"], *(t for _, t in certain(d["levels"])))]
        low, high = min(times), max(times)
        bottom = self.height() - self.AXIS - self.LEGEND
        middle, scale = (self.TOP + bottom) / 2, (bottom - self.TOP - 2 * self.PAD) / max(.1, high - low)
        at = lambda t: self.TOP + self.PAD + (high - t) * scale
        quiet = [mix(color, FIELD, .7) for color in RAMP]
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            write, bar = brushes(p)

            def line(color, width, *places, style=Qt.SolidLine):
                p.setPen(QPen(QColor(color), width, style, Qt.FlatCap, Qt.RoundJoin))
                p.setBrush(Qt.NoBrush)
                p.drawPolyline([QPointF(*place) for place in places])

            def dot(x, y, training):
                bar(x - 7, y, 14, 14, FIELD, 7)
                p.setPen(QPen(QColor(YOU), 2))
                p.setBrush(QColor(FIELD if training else YOU))
                p.drawEllipse(QPointF(x, y), 4, 4)

            step = next((s for s in (.1, .2, .5, 1, 2, 5, 10, 20, 30, 60) if s * scale >= 30), 120)
            for n in range(math.ceil((low - 12 / scale) / step), math.floor((high + 12 / scale) / step) + 1):
                write(0, at(n * step), self.LEFT - 8, clock(n * step)[:-2 if step < 1 else -4], align=Qt.AlignRight)

            for name, days, places, left, right in fields:
                bar(left, middle, right - left, bottom - self.TOP, FIELD, 8)
                if self.hover is not None and points[self.hover][0] in days:
                    bar(points[self.hover][1] - 13, middle, 26, bottom - self.TOP, HOVER, 8)
                write(left + 2, self.TOP - 11, 60, name if right - left > 48 else name[-2:])
                for i, t in certain(days[0]["levels"]):
                    line(quiet[i], 1.5, (left, at(t)), (right, at(t)), style=Qt.DashLine if days[0]["foreign"] else Qt.SolidLine)
                line(mix(YOU, FIELD, .5), 2, *((x, at(d["zeit"])) for d, x in zip(days, places)))
            for d, x in points:
                dot(x, at(d["zeit"]), d["kind"] == "other")
            for (d, x), (beside, _) in (points[:2], points[:-3:-1]):  # the two the headline is about
                x, y = max(self.LEFT + 30, min(right - 30, x)), at(d["zeit"]) + (17 if beside["zeit"] > d["zeit"] else -17)
                bar(x - 30, y, 60, 15, FIELD, 4)
                write(x - 40, y, 80, clock(d["zeit"]), 13, INK, True, Qt.AlignHCenter, True)

            # The names stand beside the lines of the last season.
            names = sorted((at(t), i) for i, t in certain(self.days[-1]["levels"]))
            for (y, i), beside in zip(names, apart([y for y, _ in names], 15)):
                line(quiet[i], 1.5, (right, y), (right + 12, beside))
                write(right + 17, beside, self.RIGHT - 17, NAMES[i])

            coolest = min((d["warm"] for d in self.days if d["warm"] is not None), default=None)
            if coolest is not None:
                write(0, bottom + 42, self.LEFT, "Strecke")
            free = math.inf
            for d, x in reversed(points):  # the last day has its date in any case
                if x + 9 <= free:
                    free = x - 9
                    write(x - 12, bottom + 12, 24, str(int(d["date"][8:])), align=Qt.AlignHCenter)
                    if d["warm"] is not None:  # the hotter, the brighter
                        write(x - 14, bottom + 42, 28, dec(d["warm"], ".0f") + "°", align=Qt.AlignHCenter,
                              color=mix(INK, MUTED, min(1, (d["warm"] - coolest) / (2 * HEAT))))
            free = 0
            for _, days, places, *_ in fields:
                for _, month in groupby(zip(days, places), key=lambda place: place[0]["date"][:7]):
                    d, x = next(month)
                    if x - 11 >= free:
                        free = x + 11
                        write(x - 14, bottom + 26, 28, self.MONTHS[int(d["date"][5:7]) - 1], align=Qt.AlignHCenter)

            x, y = 0, self.height() - 11
            kinds = {d["kind"] for d in self.days}
            foreign = {d["foreign"] for d in self.days if certain(d["levels"])}
            for wanted, draw, name in (
                    (kinds - {"other"}, lambda: dot(x + 9, y, False), self.WORDS[self.kind][0]),
                    ("other" in kinds, lambda: dot(x + 9, y, True), "nur Training"),
                    (foreign, lambda: line(quiet[3], 1.5, (x, y), (x + 18, y)), "typischer Fahrer"),
                    (True in foreign, lambda: line(quiet[3], 1.5, (x, y), (x + 18, y), style=Qt.DashLine), "aus anderer Saison")):
                if wanted:
                    draw()
                    write(x + 25, y, 180, name)
                    x += 25 + p.fontMetrics().horizontalAdvance(name) + 16

    def mouseMoveEvent(self, event):
        x = event.position().x()
        places = [place for _, _, places, *_ in self.fields() for place in places]
        day_ = min(range(len(places)), key=lambda i: abs(places[i] - x), default=None)
        if not self.LEFT <= x <= self.width() - self.RIGHT:
            day_ = None
        if day_ != self.hover:
            self.hover = day_
            self.update()
        if day_ is None:
            QToolTip.hideText()
        else:
            QToolTip.showText(event.globalPosition().toPoint(), self.describe(day_), self)

    def leaveEvent(self, event):
        self.hover = None
        self.update()

    def describe(self, i):
        d, words = self.days[i], self.WORDS[self.kind]
        training = d["kind"] == "other"
        return "\n".join(filter(None, [
            f"{day(d['date'])}, {'Training' if training else words[0]}, {d['n']} Runde{'n' * (d['n'] != 1)}",
            f"{clock(d['zeit'])}  {words[1 + training]}", verdict(d["zeit"], d["levels"]),
            "Stufen aus einer anderen Saison" if d["foreign"] else "",
            "" if d["warm"] is None else f"Strecke {dec(d['warm'], '.0f')} °C"]))


class Development(QFrame):
    """How the driver's time on a combination went from day to day: in a sentence, and as a chart below."""
    def __init__(self):
        super().__init__(objectName="card")
        column = QVBoxLayout(self)
        column.setContentsMargins(18, 14, 18, 8)
        column.setSpacing(2)
        self.what, self.headline, self.more = text("", "kicker"), text("", "heading"), text("", "muted")
        self.chart = DayChart()
        for part in (self.what, self.headline, self.more):
            part.setWordWrap(True)
            column.addWidget(part)
        column.addSpacing(6)
        column.addWidget(self.chart)

    def show_days(self, days, kind, saisons):
        """days: as own_times.days() has them. Too few of them show nothing."""
        self.setVisible(len(days) >= MIN_DAYS)
        if len(days) >= MIN_DAYS:
            days = compared(days, kind, saisons)
            headline, more = in_words(days)
            self.what.setText(("Training" if {d["kind"] for d in days} == {"other"} else dict(sz.ARTEN)[kind]) + " je Fahrtag")
            self.headline.setText(headline)
            self.more.setText(more)
            self.more.setVisible(bool(more))
            self.chart.show_days(days, kind)


class OwnTimes(QFrame):
    """The driver's three times for one combination: the fastest lap, the usual qualifying and the usual race pace."""
    TITLES = ("Beste Runde", "Quali im Schnitt", "Renn-Pace im Schnitt")

    def __init__(self):
        super().__init__(objectName="card")
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        row = QHBoxLayout(self)
        row.setContentsMargins(18, 14, 18, 14)
        row.setSpacing(18)
        self.tiles = []
        for title in self.TITLES:
            box = QVBoxLayout()
            box.setSpacing(1)
            box.addWidget(text(title, "kicker"))
            tile = [text("—", "figure"), text("", "muted"), text("", "muted")]
            tile[0].setStyleSheet(f"font-size:27px; color:{YOU}")
            for part in tile:
                box.addWidget(part)
                part.setWordWrap(part is not tile[0])
            box.addStretch()
            row.addLayout(box, 1)
            self.tiles.append(tile)

    def show_times(self, record, quali, pace, levels):
        """record as own_times has it, quali and pace as SplitsTab.own_time() gives them, levels of the season shown."""
        year, month, day_ = record["date"].split("-")
        rows = [(clock(record["zeit"]), f"{WHERE[record['kind']]}, {day_}.{month}.{year[2:]}", "")]
        for kind, own in (("quali", quali), ("pace", pace)):
            rows.append((clock(own["zeit"]), own["source"], verdict(own["zeit"], [level[kind] for level in levels]))
                        if own else ("—", "noch keine gewertete Quali" if kind == "quali" else
                                     f"noch kein Rennen mit {own_times.MIN_LAPS} sauberen Runden", ""))
        for tile, lines in zip(self.tiles, rows):
            for part, line in zip(tile, lines):
                part.setText(line)


class SplitsTab(QWidget):
    def __init__(self, folder=sz.ORDNER):
        super().__init__()
        self.folder = Path(folder)
        self.data, self.order = {}, []
        self.garage, self.stale = None, False
        # Per combination: the driver's times {season: times}, their sessions, and the track's full name.
        self.mine, self.drives, self.shapes = {}, {}, {}
        self.current = self.season = None  # combination in the detail view, and its season if picked there
        self.process = self.seen = None
        self.loaded = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(14)

        head = QHBoxLayout()
        head.addWidget(text("Splitzeiten", "title"))
        self.status = label()
        self.status.setObjectName("muted")
        head.addSpacing(16)
        head.addWidget(self.status, 1)
        self.refresh = picture(button("Aktualisieren", self.start), "refresh")
        head.addWidget(self.refresh)
        layout.addLayout(head)

        filters = QHBoxLayout()
        self.kind = QTabBar()
        self.kind.setUsesScrollButtons(False)
        for key, title in sz.ARTEN:
            self.kind.setTabData(self.kind.addTab(title), key)
        self.kind.setTabToolTip(0, "Schnellste Runde in der Qualifikation")
        self.kind.setTabToolTip(1, "Schnellste Runde im Rennen")
        self.kind.setTabToolTip(2, "Median der sauberen Rennrunden")
        self.kind.setCurrentIndex(1)
        self.who = QComboBox()
        self.who.addItem("Typischer Fahrer", "zeit")
        self.who.addItem("Top 5 im Split", "top5")
        self.group = QComboBox()
        self.period = QComboBox()
        self.period.setToolTip("Bei Hitze ist dieselbe Strecke oft über eine Sekunde langsamer. Jede Saison zählt deshalb für sich.")
        self.query = QLineEdit()
        self.query.setPlaceholderText("Strecke oder Auto …")
        self.query.setClearButtonEnabled(True)
        self.query.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.driven = QCheckBox("Nur mit eigener Zeit")
        self.driven.setToolTip("Nur Strecken zeigen, auf denen du selbst schon eine gewertete Runde hast")
        for box in (self.who, self.group, self.period):
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(7)
        filters.setSpacing(10)
        filters.addWidget(self.kind)
        filters.addSpacing(8)
        for box, share in ((self.who, 8), (self.group, 10), (self.period, 12), (self.query, 10)):
            filters.addWidget(box, share)
        filters.addSpacing(6)
        filters.addWidget(self.driven)
        layout.addLayout(filters)

        split = QSplitter()
        split.setChildrenCollapsible(False)
        layout.addWidget(split, 1)
        left = QWidget()
        left.setMaximumWidth(1000)
        side = QVBoxLayout(left)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(8)
        self.overview = Overview()
        self.list = Table()
        self.list.setModel(self.overview)
        self.list.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setShowGrid(False)
        self.list.verticalHeader().hide()
        self.list.verticalHeader().setDefaultSectionSize(46)
        lines = TwoLines(self.list)
        header = Header(Qt.Horizontal, self.list)
        header.setSectionsClickable(True)
        self.list.setHorizontalHeader(header)
        header.setStyleSheet("QHeaderView::section {padding:7px 2px}")
        header.setMinimumSectionSize(50)
        header.setSectionResizeMode(QHeaderView.Fixed)
        for column in range(2):
            self.list.setItemDelegateForColumn(column, lines)
        time = Time(self.list)
        for column in range(OWN, len(Overview.HEAD)):
            self.list.setItemDelegateForColumn(column, time)
        for column, width in enumerate([70] + [68] * len(NAMES) + [52], OWN):
            self.list.setColumnWidth(column, width)
        header.setSortIndicator(0, Qt.AscendingOrder)
        self.list.setSortingEnabled(True)
        header.setSortIndicatorShown(False)
        side.addWidget(self.list)
        self.gaps = label()
        side.addWidget(self.gaps)
        self.found = label()
        self.found.setObjectName("muted")
        side.addWidget(self.found)
        split.addWidget(left)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setObjectName("detail")
        scroll.setStyleSheet("#detail, #detail > QWidget > QWidget {background:transparent}")
        right = QWidget()
        work = QVBoxLayout(right)
        work.setContentsMargins(0, 0, 8, 0)
        work.setSpacing(12)
        names = QVBoxLayout()
        names.setSpacing(2)
        self.title = label()
        self.title.setObjectName("heading")
        names.addWidget(self.title)
        self.about = label()
        self.about.setObjectName("muted")
        names.addWidget(self.about)
        top = QHBoxLayout()
        top.addLayout(names, 1)
        self.shape = TrackOutline(YOU, 2.5)
        self.shape.setFixedSize(84, 46)
        top.addWidget(self.shape)
        work.addLayout(top)
        self.own = OwnTimes()
        work.addWidget(self.own)
        self.chart = LevelChart()
        work.addWidget(self.chart)
        self.development = Development()
        work.addWidget(self.development)
        self.numbers = table(["Stufe", "Quali", "Beste\nRunde", "Renn-\nPace", "Top 5\nQuali", "Top 5\nRunde",
                              "Top 5\nPace", "Fahrer", "Splits"])
        work.addWidget(self.numbers)
        self.seasons = table(["Saison", "Du", *(name.replace("geschritten", "ge-\nschritten") for name in NAMES), "Rennen",
                              "Luft\n°C"])
        self.seasons.setToolTip("Klick zeigt diese Saison oben an")
        work.addWidget(self.seasons)
        for view in (self.numbers, self.seasons):
            view.verticalHeader().setDefaultSectionSize(32)
            view.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            view.horizontalScrollBar().rangeChanged.connect(lambda *_, v=view: fit(v))
            header = view.horizontalHeader()
            header.setStretchLastSection(False)
            header.setDefaultAlignment(Qt.AlignCenter)
            header.setMinimumSectionSize(56)
            header.setSectionResizeMode(QHeaderView.Stretch)
            header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
            view.horizontalHeaderItem(0).setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.numbers.setSelectionMode(QAbstractItemView.NoSelection)
        self.numbers.horizontalHeaderItem(7).setToolTip("Alle Fahrer der Stufe, auch ohne gewertete Runde")
        self.numbers.horizontalHeaderItem(8).setToolTip(f"Rennen, deren Fahrer im Schnitt in dieser Stufe liegen, ab {sz.MIN_SPLIT} Fahrern")
        self.method = label(METHOD)
        self.method.setObjectName("muted")
        work.addWidget(self.method)
        work.addStretch()
        scroll.setWidget(right)
        split.addWidget(scroll)
        split.setSizes([706, 620])
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)

        self.kind.currentChanged.connect(self.fill)
        self.who.currentIndexChanged.connect(self.fill)
        self.group.currentIndexChanged.connect(self.fill)
        self.period.currentIndexChanged.connect(self.choose_period)
        self.query.textChanged.connect(self.fill)
        self.driven.toggled.connect(self.fill)
        self.overview.modelReset.connect(self.mark)
        self.list.selectionModel().currentRowChanged.connect(self.select)
        self.overview.resorted.connect(self.list.scrollToTop)
        self.seasons.cellClicked.connect(self.pick_season)
        self.watch = QTimer(self, interval=60000)
        self.watch.timeout.connect(self.look)

    # ------------------------------------------------------ reading new files
    def showEvent(self, event):
        super().showEvent(event)
        if not self.loaded:
            self.reload()
        elif self.stale:
            self.update_own()
        self.watch.start()
        self.look()

    def hideEvent(self, event):
        self.watch.stop()
        super().hideEvent(event)

    def look(self):
        """Read again only if files were added since the last time."""
        folders = [f for f in (self.folder, self.folder / "laps") if f.is_dir()]
        if [f.stat().st_mtime_ns for f in folders] != self.seen:
            self.start()

    def start(self):
        if self.process is not None:
            return
        if not self.folder.is_dir():
            self.status.setText("Noch keine Rennen geladen. Sie gehören in den Ordner eventresults.")
            return
        self.seen = [f.stat().st_mtime_ns for f in (self.folder, self.folder / "laps") if f.is_dir()]
        self.output = ""
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyRead.connect(self.progress)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.failed)
        self.refresh.setEnabled(False)
        self.process.start(sys.executable, [str(Path(sz.__file__).resolve()), "--einlesen", str(self.folder)])

    def progress(self):
        self.output += bytes(self.process.readAll()).decode("utf-8", "replace")
        done, _, total = self.output.strip().rpartition("\n")[2].partition("/")
        if done.isdigit() and total.isdigit() and int(total):
            self.status.setText(f"Lese neue Rennen   {count(int(done))} / {count(int(total))}")

    def failed(self, error):
        if error == QProcess.FailedToStart:
            self.output = self.process.errorString()
            self.finished(-1)

    def finished(self, code, *_):
        self.process.deleteLater()
        self.process = None
        self.refresh.setEnabled(True)
        self.reload()
        if code:
            self.seen = None
            self.status.setText("Einlesen fehlgeschlagen: " + (self.output.strip().splitlines() or ["unbekannter Fehler"])[-1])
            self.status.setToolTip(self.output)

    def shutdown(self):
        self.watch.stop()
        if self.process is not None:
            self.process.finished.disconnect()
            self.process.errorOccurred.disconnect()
            self.process.kill()  # every race already read is stored
            self.process.waitForFinished(3000)
            self.process = None

    # ---------------------------------------------------- the driver's times
    def bind_catalogue(self, garage):
        """The recordings the driver's own times come from."""
        self.garage = garage
        garage.index_ready.connect(self.update_own)

    def update_own(self):
        self.stale = not self.isVisible()
        if self.loaded and not self.stale:  # else showEvent makes up for it
            self.read_own()
            self.fill()

    def read_own(self):
        """The driver's times per combination and season. Results and recordings go by the sim's numbers."""
        self.mine, self.drives, self.shapes, self.stale = {}, {}, {}, False
        if self.garage is None:
            return
        tracks, cars, starts = sz.nummern(self.folder)
        starts = sorted(((date.fromisoformat(first), season) for season, first in starts.items()), reverse=True)
        driven, known = own_times.sessions(self.garage.db), own_times.tracks(self.garage.db)
        for own in driven.values():
            for session in own:
                past = [(date.fromisoformat(session["date"]) - first, season) for first, season in starts]
                # A season has 13 weeks. Later drives belong to one no results are here of yet.
                session["season"] = next((season for days, season in past if 0 <= days.days < 7 * 13), None)
        classes = {}
        for (group, *_), saisons in self.data.items():
            classes.setdefault(group, set()).update(cars.get(name) for d in saisons.values() for name in d["autos"])
        for kombi in self.data:
            if tracks.get(kombi[1:]) in known:
                self.shapes[kombi] = self.garage.names.full(known[tracks[kombi[1:]]])
            own = [session for car in classes[kombi[0]] for session in driven.get((car, tracks.get(kombi[1:])), ())]
            if own:
                self.drives[kombi] = own
                self.mine[kombi] = {season: own_times.times([s for s in own if season in (sz.ALLE, s["season"])])
                                    for season in {sz.ALLE} | {s["season"] for s in own} - {None}}

    def own_time(self, kombi, season, kind):
        """The driver's time of the season shown, else of all seasons: here tells which. None without one."""
        own = self.mine.get(kombi, {})
        for wanted in (season, sz.ALLE):
            value = own[wanted][kind] if wanted in own else dict(zeit=None)
            if value["zeit"]:
                here, n = wanted == season, value["n"]
                return dict(value, here=here, source=f"{n} {SESSIONS[kind][n != 1]}, " + (
                    "alle Saisons" if wanted == sz.ALLE else season))

    # ------------------------------------------------------------ overview
    def reload(self):
        top = self.list.rowAt(0)
        top = self.overview.rows[top]["kombi"] if top >= 0 else None
        self.data, total = sz.ergebnisse(self.folder)
        self.loaded = True
        self.read_own()
        parts = [f"{count(total['trocken'])} trockene Rennen", f"{count(total['nass'])} nasse weggelassen"]
        if total["fehler"]:
            parts.append(f"{len(total['fehler'])} Dateien nicht lesbar")
        self.status.setText("   ·   ".join(parts) if self.data else "Noch keine Rennen eingelesen")
        self.status.setToolTip("\n".join(total["fehler"][:20]))
        groups = sorted({kombi[0] for kombi in self.data}, key=str.casefold)
        periods = sorted({s for saisons in self.data.values() for s in saisons} - {sz.ALLE}, reverse=True)
        for box, items in ((self.group, [("Alle Klassen", None), *((g, g) for g in groups)]),
                           (self.period, [("Neueste Saison", None), ("Alle Saisons zusammen", sz.ALLE),
                                          *((f"Saison {s}", s) for s in periods)])):
            if items == [(box.itemText(i), box.itemData(i)) for i in range(box.count())]:
                continue
            before = box.currentData()
            box.blockSignals(True)
            box.clear()
            for name, value in items:
                box.addItem(name, value)
            box.setCurrentIndex(max(0, box.findData(before)))
            box.blockSignals(False)
        self.fill()
        top = self.overview.find(top)
        if top is not None:  # stay where the user scrolled to
            self.list.verticalScrollBar().setValue(top)

    def choose_period(self):
        self.season = None
        self.fill()

    def listed(self, saisons):
        """The season a combination is listed with. None when it lacks data."""
        wanted = self.period.currentData()
        if wanted is None:
            return sz.neueste(saisons)
        if wanted == sz.ALLE and wanted not in saisons:
            wanted = next(iter(saisons))  # only one season, so there is no sum
        return wanted if wanted in saisons and saisons[wanted]["fahrer"] >= sz.MIN_FAHRER else None

    def choice(self):
        return self.kind.tabData(self.kind.currentIndex()), self.who.currentData() == "top5"

    def fill(self, *_):
        choice, group, period = self.choice(), self.group.currentData(), self.period.currentData()
        words = self.query.text().casefold().split()
        rows, small, shares = [], 0, [[] for _ in NAMES]
        for kombi, saisons in self.data.items():
            cars = {car for d in saisons.values() for car in d["autos"]}
            if group not in (None, kombi[0]) or not all(w in " ".join([*kombi, *cars]).casefold() for w in words):
                continue
            if self.driven.isChecked() and kombi not in self.mine:
                continue
            season = self.listed(saisons)
            if season is None:
                small += period in (None, sz.ALLE, *saisons)
                continue
            d = saisons[season]
            values = [pick(level, *choice) for level in d["stufen"]]
            own = self.own_time(kombi, season, choice[0])
            level = standing(own["zeit"], values)[0] if own else None
            rows.append(dict(kombi=kombi, season=season, values=values, races=d["rennen"], cars=list(d["autos"]),
                             own=own, level=level))
            if values[-1]["n"] >= sz.MIN_ZEITEN:
                for share, v in zip(shares, values):
                    if v["n"] >= sz.MIN_ZEITEN:
                        share.append((v["zeit"] / values[-1]["zeit"] - 1) * 100)
        self.overview.show_rows(rows)
        self.gaps.setText("Typischer Rückstand auf Alien:   " + "   ·   ".join(
            f"{name} {dec(median(share), '+.1f')} %" for name, share in zip(NAMES[:-1], shares) if share) if shares[-1] else "")
        self.gaps.setToolTip(f"Median über {len(shares[-1])} Kombinationen, bei denen die Stufe und Alien genug Fahrer haben")
        self.found.setText("   ·   ".join([
            f"{len(rows)} Kombinationen", *([f"{small} weitere mit unter {sz.MIN_FAHRER} Fahrern"] if small else []),
            *(["Orange hinterlegt: das Niveau, das du dort fährst"] if any(row["level"] is not None for row in rows) else []),
            *(["Deine Zeit in Grau: aus einer anderen Saison"] if any(row["own"] and not row["own"]["here"] for row in rows)
              else [])]))
        self.show_detail()

    def mark(self):
        """Select the shown combination again after the list was rebuilt, the first one if it is gone."""
        row = self.overview.find(self.current)
        if row is None:
            row, self.season = 0, None
            self.current = self.overview.rows[0]["kombi"] if self.overview.rows else None
        self.list.doItemsLayout()  # it scrolls no further than the old number of rows otherwise
        self.list.setCurrentIndex(self.overview.index(row, 0))

    # -------------------------------------------------------------- detail
    def select(self, index, *_):
        if index.isValid() and self.overview.rows[index.row()]["kombi"] != self.current:
            self.current, self.season = self.overview.rows[index.row()]["kombi"], None
            self.show_detail()

    def pick_season(self, row, _):
        self.season = self.order[row]
        self.show_detail()

    def show_detail(self):
        kombi = self.current
        for part in (self.about, self.own, self.chart, self.numbers, self.seasons, self.method):
            part.setVisible(kombi is not None)
        if kombi is None:
            self.development.hide()
            self.title.setText("Keine Kombination gefunden" if self.data else "")
            return
        saisons, choice = self.data[kombi], self.choice()
        season = self.season if self.season in saisons else self.overview.rows[self.overview.find(kombi)]["season"]
        d = saisons[season]
        self.title.setText("   /   ".join(part for part in (kombi[0], short(kombi[1]), kombi[2]) if part))
        self.shape.show_track(self.shapes.get(kombi))
        self.own.setVisible(kombi in self.mine)
        if kombi in self.mine:
            self.own.show_times(self.mine[kombi][sz.ALLE]["rekord"], self.own_time(kombi, season, "quali"),
                                self.own_time(kombi, season, "pace"), d["stufen"])
        dates = day(d["von"]) if d["von"] == d["bis"] else f"{day(d['von'])} bis {day(d['bis'])}"
        self.about.setText("   ·   ".join([
            "Alle Saisons" if season == sz.ALLE else f"Saison {season}", f"{count(d['rennen'])} Rennen, {dates}",
            f"{count(d['fahrer'])} Fahrer", *([] if d["luft"] is None else [f"Luft {dec(d['luft'], '.0f')} °C"])]))
        self.about.setToolTip("\n".join([
            *(f"{n} × {name}" for name, n in d["serien"].items()),
            *([f"{d['nass']} weitere wegen nasser Strecke weggelassen"] if d["nass"] else [])]))
        self.chart.show_levels(d["stufen"], choice[0], [pick(level, *choice) for level in d["stufen"]],
                               self.own_time(kombi, season, choice[0]))
        self.development.show_days(own_times.days(self.drives.get(kombi, []), choice[0]), choice[0], saisons)

        rows = [[name, *(shown(level[key]) for key, _ in sz.ARTEN), *(clock(level[key]["top5"]) for key, _ in sz.ARTEN),
                 count(level["fahrer"]), count(level["splits"])] for name, level in zip(NAMES, d["stufen"])]
        if kombi in self.mine:
            own = [self.own_time(kombi, season, key) for key, _ in sz.ARTEN]
            rows.append(["Du", *(clock(t and t["zeit"]) for t in own), *["—"] * 5])
        put(self.numbers, rows, own_row=len(NAMES))
        self.order = sorted(saisons, key=lambda s: (s != sz.ALLE, s), reverse=True)
        mine = self.mine.get(kombi, {})
        put(self.seasons, [
            [season_name(s), clock(mine[s][choice[0]]["zeit"] if s in mine else None),
             *(shown(pick(level, *choice)) for level in saisons[s]["stufen"]), count(saisons[s]["rennen"]),
             "—" if saisons[s]["luft"] is None else dec(saisons[s]["luft"], ".0f")] for s in self.order], own_column=1)
        self.seasons.setVisible(len(saisons) > 1)
        self.seasons.selectRow(self.order.index(season))
