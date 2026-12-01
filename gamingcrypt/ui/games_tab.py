"""Games tab: search installed games, enter a source (Steam) and navigate deeper."""

from __future__ import annotations

import shiboken6
from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QStackedWidget,
                               QVBoxLayout, QWidget)

from gamingcrypt.steam.models import SteamGame
from gamingcrypt.steam.sorting import filter_games, sort_games
from gamingcrypt.ui.combo import ComboBox
from gamingcrypt.ui.game_widgets import (Cover, GameCard, SourceCard, format_date, format_playtime, load_cover,
                                        placeholder_cover)
from gamingcrypt.ui import theme
from gamingcrypt.ui.tasks import run_async
from gamingcrypt.ui.widgets import (
    FlowLayout,
    FoldingHeader,
    KeyboardFocusFilter,
    OnScreenKeyboard,
    big_button,
    enable_touch_scroll,
    focus_and_reveal,
    set_status,
)


# Libraries on the Games tab: id -> name (Settings -> Games -> Libraries hides them)
LIBRARIES = {"favorites": "Favorites", "steam": "Steam", "recent": "Recently played", "windows": "Windows games",
             "linux": "Linux games", "minecraft": "Minecraft"}


def heading(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("section")  # the same headings everywhere
    return label


CONTINUE = "continue"  # in the hidden libraries: no Continue playing on the Games tab
START_FOCUS_MS, START_FOCUS_TRIES = 250, 120  # the start's highlight waits this long for the page to be free


class ContinueCard(QFrame):
    """The game played last, right at the top: one tap to play on."""

    def __init__(self, tab: "GamesTab"):
        super().__init__()
        self.tab = tab
        self.game: SteamGame | None = None
        self.setObjectName("card")
        row = QHBoxLayout(self)
        row.setContentsMargins(18, 16, 18, 16)
        row.setSpacing(20)
        self.cover = Cover()
        self.cover.setFixedSize(150, 225)
        row.addWidget(self.cover)
        text = QVBoxLayout()
        caption = QLabel("Continue playing")
        caption.setObjectName("cardMeta")
        text.addWidget(caption)
        self.title = QLabel("")
        self.title.setObjectName("sourceTitle")
        self.title.setWordWrap(True)
        text.addWidget(self.title)
        self.meta = QLabel("")
        self.meta.setObjectName("cardMeta")
        text.addWidget(self.meta)
        text.addStretch()
        buttons = QHBoxLayout()
        self.play_button = big_button("▶  Play", "primary")
        self.play_button.setMinimumWidth(220)
        self.play_button.clicked.connect(self.play)
        self.details_button = big_button("Details")
        self.details_button.clicked.connect(self.details)
        buttons.addWidget(self.play_button)
        buttons.addWidget(self.details_button)
        buttons.addStretch()
        text.addLayout(buttons)
        row.addLayout(text, 1)

    @property
    def emulated(self) -> bool:
        from gamingcrypt.emulation.library import RomGame

        return isinstance(self.game, RomGame)

    @property
    def windows(self) -> bool:
        """A Windows game - or a Linux one (the same, without Proton / Wine)."""
        from gamingcrypt.wine.library import WindowsGame

        return isinstance(self.game, WindowsGame)

    def set_game(self, game) -> None:
        """A Steam game or an emulated one (RomGame)."""
        self.game = game
        self.setVisible(game is not None)
        if game is None:
            return
        away = getattr(game, "away", "")  # (remembered: its stick isn't in)
        self.play_button.setEnabled(not away)
        self.play_button.setText(f"Put {away} in" if away else "▶  Play")
        self.title.setText(game.name)
        if self.windows:
            from gamingcrypt.ui.wine_pages import load_windows_cover

            self.meta.setText(f"{game.LABEL} · last played {format_date(game.last_played)} · "
                              f"{format_playtime(game.minutes)}")
            load_windows_cover(self.cover, game, getattr(self.tab, f"{game.KIND}_covers"), 150, 225)
            return
        if self.emulated:
            from gamingcrypt.emulation.systems import short_name
            from gamingcrypt.ui.emulation_pages import load_rom_cover

            self.meta.setText(f"{short_name(game.system.id)} · last played {format_date(game.last_played)} · "
                              f"{format_playtime(game.minutes)}")
            load_rom_cover(self.cover, game, self.tab.covers, 150, 225)
            return
        self.meta.setText(f"Last played {format_date(game.last_played)} · {format_playtime(game.playtime_minutes)}")
        self.cover.setPixmap(placeholder_cover(game.name, 150, 225))
        load_cover(self.tab.service, game.appid, self.cover, 150, 225)

    def play(self) -> None:
        if self.game is None or getattr(self.game, "away", ""):
            return
        if self.windows:
            launcher = getattr(self.tab, f"{self.game.KIND}_launcher")
            ok, message = launcher(self.game) if launcher else (False, f"{self.game.LABEL} games can't be started here")
            if not ok:
                self.tab.home.show_notice(message, error=True)
            return
        if self.emulated:
            launcher = self.tab.rom_launcher
            ok, message = launcher(self.game) if launcher else (False, "RetroArch isn't set up yet")
            if not ok:
                self.tab.home.show_notice(message, error=True)
            return
        ok = self.tab.service.client.play(self.game.appid)
        if not ok:
            self.tab.home.show_notice("Could not reach Steam - is it installed?", error=True)

    def details(self) -> None:
        if self.game is None:
            return
        if self.windows:
            getattr(self.tab, f"open_{self.game.KIND}_game")(self.game)
        elif self.emulated:
            self.tab.open_rom(self.game)
        else:
            self.tab.open_game(self.game.appid)


COMPACT_FROM = 9  # more library cards than this: the small ones


def last_played(games: list[SteamGame], roms: list | None = None):
    """The game played last: installed Steam games and emulated ones."""
    played = [g for g in games if g.installed and g.last_played] + [r for r in roms or [] if r.last_played]
    return max(played, key=lambda g: g.last_played) if played else None


class GamesHome(QWidget):
    def __init__(self, tab: "GamesTab"):
        super().__init__()
        self.tab = tab
        self.installed: list[SteamGame] = []
        self.cards: dict[int, GameCard] = {}
        self.selected_appid: int | None = None
        self.result_appids: list[int] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 20, 30, 10)

        self.header = QWidget()
        header = QVBoxLayout(self.header)
        header.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.header)
        self.search = QLineEdit()
        self.search.setPlaceholderText("🔍  Search installed games")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh_results)
        self.search.textChanged.connect(lambda text: self.left_start() if text.strip() else None)
        header.addWidget(self.search)
        # filters of the installed games (genres and years from the store - see game_facts)
        from gamingcrypt import game_facts

        self.facts: dict = {}  # app id -> Facts, made when needed (invalidate_facts: new info)
        filters = QHBoxLayout()
        filters.setSpacing(10)
        self.genre_combo = ComboBox()
        self.genre_combo.addItem("All genres", "")
        self.platform_combo = ComboBox()
        self.platform_combo.addItem("All platforms", "")
        self.decade_combo = ComboBox()
        self.decade_combo.addItem("Any year", "")
        for key, label in game_facts.DECADES.items():
            self.decade_combo.addItem(label, key)
        self.sort_combo = ComboBox()
        for key, label in game_facts.SORTS.items():
            self.sort_combo.addItem(label, key)
        from gamingcrypt.ui import view_state

        kept = view_state.load("games")  # as they were left
        for combo, key in ((self.genre_combo, "genre"), (self.platform_combo, "platform"),
                           (self.decade_combo, "decade"), (self.sort_combo, "sort")):
            view_state.restore(combo, kept.get(key))
            combo.currentIndexChanged.connect(lambda _i: self.filters_changed())
            combo.activated.connect(lambda _i: self.left_start())  # chosen by hand
            filters.addWidget(combo, 1)
        # A fresh start: "Continue playing" is there - also over filters left on the last time - and
        # the controller starts on its Play, until something is searched or filtered.
        self.at_start = True
        self.start_focus = QTimer(self)
        self.start_focus.setInterval(START_FOCUS_MS)
        self.start_focus.timeout.connect(self.focus_continue)
        self.start_focus_tries = 0
        self.clear_button = big_button("✕  Clear filters")
        self.clear_button.clicked.connect(self.clear_filters)
        filters.addWidget(self.clear_button)
        self.clear_button.setVisible(self.filtering())
        # games copied onto the drive another way (a terminal, a USB stick): look for them now
        self.reload_button = big_button("⟳  Reload")
        self.reload_button.clicked.connect(self.reload)
        filters.addWidget(self.reload_button)
        self.reloading = False
        header.addLayout(filters)
        self.notice = QLabel("")
        self.notice.setObjectName("status")
        self.notice.setWordWrap(True)
        self.notice.hide()
        header.addWidget(self.notice)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        enable_touch_scroll(scroll)
        content = QWidget()
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(0, 10, 0, 10)

        self.continue_card = ContinueCard(tab)
        self.continue_card.hide()
        self.content_layout.addWidget(self.continue_card)
        self.sources_heading = heading("Libraries")
        self.content_layout.addWidget(self.sources_heading)
        self.sources = QWidget()
        sources = FlowLayout(self.sources, stretch=True)  # wraps: one card per emulated system can be many
        from gamingcrypt.ui import library_icons as icons

        self.favorites_card = SourceCard("Favorites", "Your starred games", icon=lambda w, h: icons.star(h))
        self.favorites_card.tapped.connect(tab.open_favorites)
        sources.addWidget(self.favorites_card)
        self.steam_card = SourceCard("Steam", "Your Steam library", icon=lambda w, h: icons.steam(h))
        self.steam_card.tapped.connect(tab.open_steam)
        sources.addWidget(self.steam_card)
        self.recent_card = SourceCard("Recently played", "Your last 10 games", icon=lambda w, h: icons.clock(h))
        self.recent_card.tapped.connect(tab.open_recent)
        sources.addWidget(self.recent_card)
        self.windows_card = SourceCard("Windows games", "Proton / Wine", icon=lambda w, h: icons.window(w, h))
        self.windows_card.tapped.connect(tab.open_windows_library)
        sources.addWidget(self.windows_card)
        self.linux_card = SourceCard("Linux games", "Native games", icon=lambda w, h: icons.penguin(w, h))
        self.linux_card.tapped.connect(tab.open_linux_library)
        sources.addWidget(self.linux_card)
        self.minecraft_card = SourceCard("Minecraft", "Java Edition", icon=lambda w, h: icons.block(w, h))
        self.minecraft_card.tapped.connect(tab.open_minecraft_library)
        sources.addWidget(self.minecraft_card)
        self.add_card = SourceCard("⬆ Add ROMs", "Emulator games, cores, BIOS · over Wi-Fi")
        self.add_card.tapped.connect(tab.open_upload)
        self.add_card.setVisible(tab.emulation is not None)
        sources.addWidget(self.add_card)
        self.sources_row = sources
        self.system_cards: dict[str, SourceCard] = {}  # emulated systems with games
        self.stick_cards: dict[str, SourceCard] = {}  # USB sticks / SD cards (stick_memory.stick_key) with games
        self.content_layout.addWidget(self.sources)

        self.results_heading = heading("Installed games")
        self.content_layout.addWidget(self.results_heading)
        self.grid_widget = QWidget()
        self.grid = FlowLayout(self.grid_widget)
        self.content_layout.addWidget(self.grid_widget)
        self.empty_label = QLabel("")
        self.empty_label.setObjectName("subtitle")
        self.content_layout.addWidget(self.empty_label)
        self.content_layout.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        self.folding = FoldingHeader(scroll, self.header)

        self.keyboard = OnScreenKeyboard(self.search)
        self.keyboard.submitted.connect(self.keyboard.hide)
        self.keyboard.hide()
        self.keyboard.dismissable = True
        self._focus_filter = KeyboardFocusFilter(self.keyboard, self)
        self._focus_filter.watch(self.search)
        layout.addWidget(self.keyboard)

    def retheme(self) -> None:
        """Dark / light: the cards (covers without artwork are drawn) and icons again."""
        for card in self.cards.values():
            card.deleteLater()
        self.cards.clear()
        for card in self.library_cards().values():
            card._paint_icon()
        self.add_card._paint_icon()
        self.update_continue()
        self.refresh_results()

    def update_continue(self) -> None:
        roms = [game for games in self.tab.roms.values() for game in games] + self.tab.pc_games()
        self.continue_card.set_game(last_played(self.installed, roms))
        self.show_continue()

    def filtering(self) -> bool:
        return bool(self.genre_combo.currentData() or self.platform_combo.currentData()
                    or self.decade_combo.currentData())

    def narrowed(self) -> bool:
        """Searching or filtering: the results come first (no libraries, no Continue playing)."""
        return bool(self.search.text().strip()) or self.filtering()

    def filters_changed(self) -> None:
        from gamingcrypt.ui import view_state

        view_state.save("games", {"genre": self.genre_combo.currentData() or "",
                                  "platform": self.platform_combo.currentData() or "",
                                  "decade": self.decade_combo.currentData() or "",
                                  "sort": self.sort_combo.currentData() or "name"})
        self.clear_button.setVisible(self.filtering())
        self.refresh_results()

    def clear_filters(self) -> None:
        """Every game again (the order stays)."""
        for combo in (self.genre_combo, self.platform_combo, self.decade_combo):
            combo.blockSignals(True)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        self.left_start()
        self.filters_changed()
        self.genre_combo.setFocus()  # (the button is gone: the highlight stays in the row)

    def show_continue(self) -> None:
        """Continue playing: when there's a game, nothing is searched, and it isn't switched off
        (Settings -> Games -> Libraries)."""
        wanted = CONTINUE not in self.tab.library_settings.get("hidden", [])
        searching = bool(self.search.text().strip()) or (self.filtering() and not self.at_start)
        self.continue_card.setVisible(wanted and not searching and self.continue_card.game is not None)
        if self.at_start and self.continue_card.game is not None and not self.start_focus.isActive():
            self.focus_continue()

    def left_start(self) -> None:
        """Something was searched or filtered: from here on the page is as always."""
        if self.at_start:
            self.at_start = False
            self.start_focus.stop()
            self.show_continue()

    def focus_continue(self) -> None:
        """After a start the controller is on "Continue playing" → Play: one press to play on.
        Once - and not while something lies over the page (What's new, the tour) or it isn't up yet."""
        card = self.continue_card
        if not self.at_start or self.start_focus_tries < 0:
            self.start_focus.stop()
            return
        window = self.window()
        root = getattr(window, "nav_root", None)
        covered = callable(root) and root() is not window
        if self.tab.currentWidget() is not self:
            self.start_focus_tries = -1  # already somewhere else: it's not a start any more
            self.start_focus.stop()
            return
        if covered or not card.play_button.isVisibleTo(window) or not window.isVisible():
            self.start_focus_tries += 1
            if self.start_focus_tries > START_FOCUS_TRIES:
                self.start_focus_tries = -1
                self.start_focus.stop()
            elif not self.start_focus.isActive():
                self.start_focus.start()
            return
        self.start_focus.stop()
        self.start_focus_tries = -1
        from gamingcrypt.ui.widgets import focus_and_reveal

        focus_and_reveal(card.play_button)

    def library_cards(self) -> dict:
        cards = {"favorites": self.favorites_card, "steam": self.steam_card, "recent": self.recent_card}
        cards.update({f"emu:{sid}": card for sid, card in self.system_cards.items()})
        cards.update({f"stick:{key}": card for key, card in self.stick_cards.items()})
        if self.tab.windows_root is not None:
            cards["windows"] = self.windows_card
        if self.tab.linux_root is not None:
            cards["linux"] = self.linux_card
        if self.tab.minecraft_root is not None:
            cards["minecraft"] = self.minecraft_card
        return cards

    def set_systems(self, found: dict) -> None:
        """One card per emulated system that has games (Emulation/roms/<system> on the drive)."""
        from gamingcrypt.emulation.systems import short_name

        for sid in list(self.system_cards):
            if sid not in found:
                self.system_cards.pop(sid).deleteLater()
        for sid, games in found.items():
            card = self.system_cards.get(sid)
            if card is None:
                from gamingcrypt.ui import library_icons as icons

                card = SourceCard(short_name(sid), "", icon=lambda w, h, s=sid: icons.console(s, w, h))
                card.tapped.connect(lambda s=sid: self.tab.open_system(s))
                self.system_cards[sid] = card
            card.subtitle.setText(f"{len(games)} game{'s' if len(games) != 1 else ''}")
        self.order_sources()

    def order_sources(self) -> None:
        """Favorites, Steam, Recently played, the systems (as in SYSTEMS), the sticks, Add ROMs last."""
        from gamingcrypt.emulation.systems import SYSTEMS

        self.sources_row.take_all()
        for card in [self.favorites_card, self.steam_card, self.recent_card, self.windows_card, self.linux_card,
                     self.minecraft_card,
                     *(self.system_cards[s.id] for s in SYSTEMS if s.id in self.system_cards),
                     *(self.stick_cards[k] for k in sorted(self.stick_cards, key=self._stick_order)), self.add_card]:
            self.sources_row.addWidget(card)
        self.apply_libraries()

    def _stick_order(self, key: str):
        card = self.stick_cards[key]
        return (bool(card.property("away")), card.title.text().casefold())

    def sticks(self) -> dict:
        """Every stick with games: the ones that are in, and remembered ones that aren't (their games
        greyed out): key -> (name, kind, games, away)."""
        from gamingcrypt.stick_memory import stick_key

        found: dict = {}
        for drive in self.tab.drives:
            found[stick_key(drive)] = [drive.name, drive.kind, [], False]
        for game in self.all_games():
            key = getattr(game, "stick", "")
            if not key:
                continue
            if key not in found:
                found[key] = [game.away or "USB stick", game.removable or "usb", [], bool(game.away)]
            found[key][2].append(game)
        return {k: tuple(v) for k, v in found.items()}

    def set_sticks(self) -> None:
        """One card per USB stick / USB drive / SD card - its games on a page of their own."""
        from gamingcrypt.ui import library_icons as icons

        sticks = self.sticks()
        changed = False
        for key in [k for k in self.stick_cards if k not in sticks]:
            self.stick_cards.pop(key).deleteLater()
            changed = True
        for key, (name, kind, games, away) in sticks.items():
            card = self.stick_cards.get(key)
            if card is None or card.property("kind") != kind:
                if card is not None:
                    card.deleteLater()
                card = SourceCard(name, "", icon=lambda w, h, k=kind: icons.removable(k, min(w, h), theme.TEXT))
                card.setProperty("kind", kind)
                card.tapped.connect(lambda k=key: self.tab.open_stick(k))
                self.stick_cards[key] = card
                changed = True
            card.title.setText(name)
            count = len(games)
            card.subtitle.setText(f"{count} game{'s' if count != 1 else ''}" + (" · not in" if away else ""))
            if bool(card.property("away")) != away:
                card.setProperty("away", away)
                changed = True
        if changed:
            self.order_sources()

    def apply_libraries(self) -> None:
        """Only the libraries chosen in Settings; no heading when none is left."""
        hidden = set(self.tab.library_settings.get("hidden", []))
        for card, games, idle, noun in ((self.windows_card, self.tab.windows_games, "Proton / Wine", "game"),
                                        (self.linux_card, self.tab.linux_games, "Native games", "game"),
                                        (self.minecraft_card, self.tab.minecraft_games, "Java Edition", "instance")):
            card.setVisible(False)  # (shown below when the drive has the folder)
            count = len(games)
            card.subtitle.setText(f"{count} {noun}{'s' if count != 1 else ''}" if count else idle)
        for key, card in self.library_cards().items():
            card.setVisible(key not in hidden)
        any_shown = any(key not in hidden for key in self.library_cards()) or self.add_card.isVisibleTo(self)
        shown = sum(key not in hidden for key in self.library_cards()) + (not self.add_card.isHidden())
        for card in [*self.library_cards().values(), self.add_card]:
            card.set_compact(shown > COMPACT_FROM)  # many libraries: smaller cards, five per row
        searching = self.narrowed()
        self.sources.setVisible(any_shown and not searching)
        self.sources_heading.setVisible(any_shown and not searching)
        self.sources_row.invalidate()  # cards shown / hidden: new height
        self.show_continue()

    def update_favorites(self) -> None:
        count = len(self.tab.favorites())
        self.favorites_card.subtitle.setText(f"{count} game{'s' if count != 1 else ''}" if count
                                             else "Your starred games")

    def remember_selection(self, appid: int) -> None:
        self.selected_appid = appid

    def reload(self) -> None:
        """Every library looked through again (Steam, emulated, Windows and Linux games)."""
        if self.reloading:
            return
        self.reloading = True
        self.reload_button.setText("⟳  Reloading…")
        self.tab.reload_installed()

    def reloaded(self) -> None:
        self.reloading = False
        self.reload_button.setText("⟳  Reload")

    def show_notice(self, text: str, error: bool = False) -> None:
        set_status(self.notice, text, error=error)
        self.notice.setVisible(bool(text))

    def set_installed(self, games: list[SteamGame]) -> None:
        self.installed = sort_games([g for g in games if g.installed], "name")
        self.invalidate_facts()
        self.update_continue()
        self.update_favorites()
        self.refresh_results()

    def _card(self, game):
        """GameCard for an installed Steam game, RomCard (with its system) for an emulated one."""
        from gamingcrypt.emulation.library import RomGame

        from gamingcrypt.wine.library import WindowsGame

        if isinstance(game, WindowsGame):
            from gamingcrypt.ui.wine_pages import WindowsCard

            card = WindowsCard(game, covers=getattr(self.tab, f"{game.KIND}_covers"))
            card.meta.setText(f"{game.LABEL} · {card.meta.text()}")
            card.clicked.connect(getattr(self.tab, f"open_{game.KIND}_game"))
            return card
        if isinstance(game, RomGame):
            from gamingcrypt.emulation.systems import short_name
            from gamingcrypt.ui.emulation_pages import RomCard

            card = RomCard(game, covers=self.tab.covers)
            card.meta.setText(f"{short_name(game.system.id)} · {card.meta.text()}")
            card.clicked.connect(self.tab.open_rom)
            return card
        card = GameCard(game, self.tab.service)
        card.clicked.connect(self.tab.open_game)
        return card

    def all_games(self) -> list:
        """Every installed game: Steam, emulated, Windows and Linux."""
        return [*self.installed, *(g for games in self.tab.roms.values() for g in games), *self.tab.pc_games()]

    def invalidate_facts(self) -> None:
        """New genres / years (fetched in the background): asked again."""
        self.facts.clear()

    stick_choice = False  # "On a USB stick / SD card" is offered (some game is on one)

    def update_facts(self, games: list) -> None:
        from gamingcrypt import game_facts

        on_sticks = any(getattr(g, "removable", "") for g in games)
        if on_sticks != self.stick_choice:
            self.stick_choice = on_sticks
            self.facts.pop(-1, None)
            missing = True  # (the platforms offered anew)
        else:
            missing = [g for g in games if g.appid not in self.facts]
        if not missing:
            return
        for game in [g for g in games if g.appid not in self.facts]:
            self.facts[game.appid] = game_facts.facts_of(game, self.tab)
        known = {g.appid: self.facts[g.appid] for g in games}
        for combo, choices in ((self.genre_combo, game_facts.all_genres(known)),
                               (self.platform_combo, game_facts.all_platforms(known))):
            current = combo.currentData()
            combo.blockSignals(True)
            while combo.count() > 1:
                combo.removeItem(1)
            for choice in choices:
                combo.addItem(choice, choice)
            if combo is self.platform_combo and self.stick_choice:
                combo.addItem(STICK_CHOICE, game_facts.ON_A_STICK)
            if current and combo.findData(current) < 0:
                combo.addItem(STICK_CHOICE if current == game_facts.ON_A_STICK else current,
                              current)  # (still chosen, even with no game left)
            combo.setCurrentIndex(max(0, combo.findData(current)))
            combo.blockSignals(False)

    def refresh_results(self) -> None:
        from gamingcrypt import game_facts

        query = self.search.text()
        searching = bool(query.strip())
        filtering = self.narrowed() and not searching
        self.apply_libraries()  # (and Continue playing)
        everything = self.all_games()
        self.update_facts(everything)
        words = query.casefold().split()
        roms = [g for games in [*self.tab.roms.values(), self.tab.pc_games()] for g in games
                if all(w in g.name.casefold() for w in words)]
        # Steam games and emulated ones together, by name
        matches = game_facts.choose(filter_games(self.installed, query, installed_only=True) + roms, self.facts,
                                    self.genre_combo.currentData() or "", self.platform_combo.currentData() or "",
                                    self.decade_combo.currentData() or "", self.sort_combo.currentData() or "name")
        if searching:
            self.results_heading.setText(f'Results for "{query.strip()}"')
        elif filtering:
            self.results_heading.setText(f"Installed games · {len(matches)} of {len(everything)}")
        else:
            self.results_heading.setText("Installed games")
        from gamingcrypt.ui.emulation_pages import RomCard
        from gamingcrypt.ui.wine_pages import WindowsCard

        focused = self.window().focusWidget() if self.window() else None
        if isinstance(focused, (GameCard, RomCard, WindowsCard)):
            self.selected_appid = focused.game.appid
        # cards are made once and only re-ordered: typing must stay fast
        ordered = []
        for game in matches:
            card = self.cards.get(game.appid)
            # a library looked through again (every Back) has new, equal games: their cards
            # stay - each new one loads its cover, hundreds of them stood the UI still
            if card is not None and card.game == game:
                card.game = game
            else:
                if card is not None:
                    card.deleteLater()
                card = self._card(game)
                self.cards[game.appid] = card
            ordered.append(card)
        if ordered != self.grid.widgets() or not all(card.isVisibleTo(self.grid_widget) for card in ordered):
            with self.grid.batch():  # laid out once, not once per card shown
                shown = set(ordered)
                for card in self.grid.take_all():
                    if card not in shown:
                        card.hide()
                for card in ordered:
                    self.grid.put(card)
                    card.show()
        self.result_appids = [g.appid for g in matches]
        card = self.cards.get(self.selected_appid) if self.selected_appid is not None else None
        if card is not None and card.isVisible() and isinstance(focused, (GameCard, RomCard, WindowsCard)):
            focus_and_reveal(card)  # hiding/re-adding cards must not lose the selection
        if matches:
            self.empty_label.setText("")
        elif searching or filtering:
            self.empty_label.setText("No installed game matches" + (" your search" if searching else " these filters"))
        else:
            self.empty_label.setText("No installed games found")


def finish_moves(tab, folders) -> None:
    """(in the worker thread) Moves into these folders that were cut short - a stick pulled out right
    after a copy - are finished or undone (moving.recover); the games that came back are said."""
    from gamingcrypt import moving

    for folder in folders:
        try:
            tab.came_back.extend(moving.recover(folder))
        except OSError:
            pass


def rom_folders(paths, drives) -> list:
    from gamingcrypt.emulation.systems import SYSTEMS

    roots = [paths.root / "roms", *(r for d in drives for r in d.roms())]
    return [root / name for root in roots for s in SYSTEMS for name in (s.folder, *s.also_in)]


def with_remembered(tab, kind: str, found, drives, home=None):
    """(in the worker thread) What's on the sticks that are in is remembered (stick_memory.py); with
    the user's setting on, the games of the sticks that aren't in are added - greyed out (away)."""
    from gamingcrypt import stick_memory

    memory = tab.stick_memory
    if memory is None:
        return found
    games = [g for found_games in found.values() for g in found_games] if isinstance(found, dict) else found
    try:
        memory.update(kind, drives, [g for g in games if getattr(g, "stick", "")])
    except OSError:
        pass  # (the drive is full or gone: nothing remembered this time)
    if not (tab.stick_settings() or {}).get("remember", True):
        return found
    present = {stick_memory.stick_key(d) for d in drives}
    here = {g.appid for g in games}
    away = [g for g in stick_memory.ghosts(memory, kind, present, home) if g.appid not in here]
    if not away:
        return found
    if isinstance(found, dict):
        merged = {sid: list(gs) for sid, gs in found.items()}
        for game in away:
            merged.setdefault(game.system.id, []).append(game)
        return {sid: sorted(gs, key=lambda g: g.name.lower()) for sid, gs in merged.items()}
    return sorted([*found, *away], key=lambda g: g.name.casefold())


STICK_CHOICE = "🔌 On a USB stick / SD card"


class GamesTab(QStackedWidget):
    """Navigation stack: home -> Steam library -> game details / store."""

    def __init__(self, service, library_path: str = "", parent: QWidget | None = None,
                 library_settings: dict | None = None, emulation_root: str = "", windows_root: str = "",
                 linux_root: str = "", minecraft_root: str = "", user=None, rate_games: bool = False,
                 people=None, stick_settings=None):
        """user: who's using the device (users.User) - None: the admin. rate_games: the game
        pages offer "Age rating" (the admin, when a user has an age). people: () -> all users."""
        super().__init__(parent)
        self.service = service
        self.user = user
        self.people = people
        self.rate_games = rate_games
        # a user with an age: only the games rated for it (ratings.py) - in every list
        self.age_limit = None if user is None or user.admin else user.age
        # or only the games the admin chose for them (ratings.PICKED)
        self.picks_of = user.id if user is not None and not user.admin and user.picked else None
        if user is not None and not user.admin:  # (and what they played, not what the Steam account did)
            from gamingcrypt.ratings import RatedService

            self.service = service = RatedService(service, self)
        self._all_roms: dict = {}  # what's on the drive, before the age filter
        self._all_windows: list = []
        self._all_linux: list = []
        # shared with the config: Settings changes it, apply_libraries() shows it
        self.library_settings = library_settings if library_settings is not None else {"hidden": []}
        from gamingcrypt.emulation.library import EmulationPaths

        own = "" if user is None or user.admin else user.id  # (the admin's saves: where they always were)
        self.emulation = EmulationPaths(emulation_root, own) if emulation_root else None
        from gamingcrypt.emulation.covers import Covers

        from gamingcrypt.emulation.names import Names

        # which game a file is, where the automatic matching was helped by hand
        self.rom_names = Names(self.emulation) if self.emulation is not None else None
        self.covers = Covers(self.emulation, names=self.rom_names) if self.emulation is not None else None  # box art
        from gamingcrypt.emulation.rom_facts import RomFacts

        self.rom_facts = (RomFacts(self.emulation, names=self.rom_names)  # genres, years
                          if self.emulation is not None else None)
        from gamingcrypt.emulation.playtime import PlayLog

        self.play_log = PlayLog(self.emulation) if self.emulation is not None else None
        self.roms: dict = {}  # system id -> games
        self.drives: list = []  # USB sticks, USB drives, SD cards that are in (system.removable): their games too
        self.came_back: list[str] = []  # games whose cut-short move was finished (finish_moves): said, then gone
        # which games are on which stick - on the encrypted drive - and whether those of a stick that isn't
        # in are shown (each user's own setting: () -> config["sticks"])
        from pathlib import Path as _P

        from gamingcrypt.stick_memory import StickMemory

        drive_root = next((_P(r).parent for r in (emulation_root, windows_root, linux_root) if r), None)
        self.stick_memory = StickMemory(drive_root) if drive_root is not None else None
        self.stick_settings = stick_settings or (lambda: {"remember": True})
        # Windows games (Proton / Wine): a folder each in <drive>/Windows Games
        from pathlib import Path as _Path

        self.windows_root = _Path(windows_root) if windows_root else None
        self.windows_games: list = []
        self.windows_launcher = None  # set by the app: WindowsGame -> (ok, message)
        self._runners = None
        if self.windows_root is not None:
            from gamingcrypt.wine.covers import Covers as WindowsCovers

            self.windows_covers = WindowsCovers(self.windows_root)
        else:
            self.windows_covers = None
        # native Linux games: the same, a folder each in <drive>/Linux Games
        self.linux_root = _Path(linux_root) if linux_root else None
        self.linux_games: list = []
        self.linux_launcher = None  # set by the app: LinuxGame -> (ok, message)
        self._linux_runners = None
        if self.linux_root is not None:
            from gamingcrypt.wine.covers import Covers as PcCovers

            self.linux_covers = PcCovers(self.linux_root)  # Steam's store knows most Linux games too
        else:
            self.linux_covers = None
        # Minecraft: an instance each in <drive>/Minecraft/Instances, installed and started by portablemc
        self.minecraft_root = _Path(minecraft_root) if minecraft_root else None
        self.minecraft_games: list = []
        self.minecraft_launcher = None  # set by the app: MinecraftInstance -> (ok, message)
        self.minecraft_covers = None  # (a drawn cover)
        self.minecraft_accounts = None  # signed in (portable.Account), looked up when the library opens
        self.rom_launcher = None  # set by the app: RomGame -> (ok, message)
        self.core_fetcher = None  # (paths, system, wanted) -> core path: downloads missing RetroArch cores
        self._fetching_cores = False
        self.upload_page_factory = None  # tests: a stand-in upload page
        self.layout_store = None  # set by the app: emulator controls (emulation/layouts.Store)
        self.shader_config: tuple = ({}, lambda _config: None)  # set by the app: (config, save) - shaders
        self.games: dict[int, SteamGame] = {}
        self._came_from: list = []
        from gamingcrypt.game_profiles import GameProfiles

        from gamingcrypt.game_profiles import for_user

        self.profiles = for_user(user)  # favorites, per-game settings: each user's own
        self.rating_profiles = GameProfiles()  # the admin's age ratings count for everybody
        self.home = GamesHome(self)
        self.addWidget(self.home)
        from gamingcrypt.ui.cover_picker import HoldToChoose

        self.hold = HoldToChoose(self)  # hold a game's picture: choose another one
        self.hold.held.connect(self.open_cover_picker)
        self.reload_installed()
        if library_path:
            self.home.show_notice("Setting up your encrypted drive as Steam library…")
            run_async(lambda: self.service.ensure_library(library_path), self._library_checked,
                      lambda exc: self.home.show_notice(f"Could not set up the Steam library: {exc}", error=True),
                      owner=self)

    def _library_checked(self, result) -> None:
        if result.status == "added":
            self.home.show_notice("✓ " + result.message)
            self.reload_installed()
        elif result.status in ("failed", "no_steam"):
            self.home.show_notice(result.message, error=True)
        else:
            self.home.show_notice("")

    # navigation -------------------------------------------------------------
    @property
    def can_delete(self) -> bool:
        """Deleting games (uninstalling, removing) is the admin's."""
        return self.user is None or self.user.can_delete_games

    def push(self, page: QWidget) -> None:
        # remember what was selected, so "back" can select it again
        came_from = self.window().focusWidget() if self.window() else None
        self._came_from.append(came_from)
        home = getattr(self, "home", None)
        if home is not None and home.start_focus_tries >= 0:
            home.start_focus_tries = -1  # somewhere else already: the start's highlight isn't waited for
            home.start_focus.stop()
        from gamingcrypt.ui import motion

        old = motion.before(self)
        cover = getattr(came_from, "cover", None)  # a game's card: its cover flies to its place on the page
        target = getattr(page, "cover", None)
        picture = cover.pixmap() if isinstance(cover, Cover) else None
        start = QRect(cover.mapTo(self, QPoint(0, 0)), cover.size()) if picture is not None else None
        self.addWidget(page)
        self.setCurrentWidget(page)
        if isinstance(target, Cover) and picture is not None and not picture.isNull():
            motion.fly(self, old, picture, start, target)
        else:
            motion.slide(self, old, 1)

    def pages_of(self, kind, exactly: bool = False) -> list:
        """The open pages of that kind (also under another one, e.g. a game opened from it)."""
        found = [self.widget(i) for i in range(self.count())]
        return [p for p in found if (type(p) is kind if exactly else isinstance(p, kind))]

    def back(self) -> None:
        page = self.currentWidget()
        if page is self.home:
            return
        from gamingcrypt.ui import motion

        old = motion.before(self)
        self.removeWidget(page)
        page.deleteLater()
        self.setCurrentIndex(self.count() - 1)
        motion.slide(self, old, -1)
        current = self.currentWidget()
        previous = self._came_from.pop() if self._came_from else None
        if previous is not None and shiboken6.isValid(previous) and current.isAncestorOf(previous):
            if isinstance(previous, GameCard) and current is self.home:
                self.home.remember_selection(previous.game.appid)
            if previous.isVisible():
                focus_and_reveal(previous)
                # once more after the page's layout settled (it was hidden meanwhile)
                QTimer.singleShot(0, lambda w=previous: shiboken6.isValid(w) and w.isVisible()
                                  and focus_and_reveal(w))
        if hasattr(current, "on_return"):
            current.on_return()
        if current is self.home:
            self.reload_installed()

    def at_top(self) -> bool:
        """On its first page: B goes back nowhere (and the hint bar doesn't say it does)."""
        return self.currentWidget() is self.home

    def gamepad_back(self) -> bool:
        if self.at_top():
            return False
        self.back()
        return True

    def back_button(self) -> QWidget:
        button = big_button("‹ Back")
        button.setProperty("back", True)  # not where a page should start (settle_focus)
        button.clicked.connect(self.back)
        return button

    # data -------------------------------------------------------------------
    def reload_installed(self) -> None:
        run_async(self.service.installed_games, self._installed_loaded, owner=self)
        self.reload_roms()

    def say_came_back(self) -> None:
        if self.came_back:
            names, self.came_back[:] = list(dict.fromkeys(self.came_back)), []
            self.home.show_notice(f"✓ Back in the list: {', '.join(names)} - its move hadn't quite finished, "
                                  "now it has")

    notify = None  # set by the app: (text, icon) -> a notice - otherwise said on the Games tab

    def check_speeds(self) -> None:
        """A stick seen the first time: how fast it is (system/drive_speed.py) - once, kept on the
        encrypted drive; a slow one gets a notice."""
        from gamingcrypt.stick_memory import stick_key
        from gamingcrypt.system import drive_speed

        memory = self.stick_memory
        if memory is None or not memory.usable:
            return
        self._measuring = getattr(self, "_measuring", set())
        for drive in self.drives:
            key = stick_key(drive)
            if key in self._measuring:
                continue
            try:
                if memory.speed(key) is not None:
                    continue
            except OSError:
                continue
            self._measuring.add(key)

            def work(d=drive, k=key):
                result = drive_speed.measure(d)
                memory.set_speed(k, d, result)
                return result

            run_async(work, lambda result, d=drive, k=key: self._measured(d, k, result),
                      lambda _e, k=key: self._measuring.discard(k), owner=self)

    def _measured(self, drive, key: str, result: dict) -> None:
        from gamingcrypt.system import drive_speed

        self._measuring.discard(key)
        if drive_speed.slow(result):
            text = drive_speed.why_slow(drive.name, result)
            if self.notify is not None:
                self.notify(text, "🐢")
            else:
                self.home.show_notice(text)

    def refresh_game_pages(self) -> None:
        """An emulated, Windows or Linux game's page that's open (on screen, or under another page):
        about the game as it's found now - on a stick put in again, moved - or, its stick taken out,
        saying it isn't there (until it's back)."""
        self.say_came_back()
        here = {g.appid: g for games in [*self.roms.values(), self.pc_games()] for g in games}
        for page in self.pages_of(QWidget):
            if hasattr(page, "game_found"):
                page.game_found(here.get(page.game.appid))

    def latest(self, kind: str, apply):
        """apply(result) - only for the newest look at that library: two looks at once (a stick put in
        while the first look still runs) may end the other way round, and the older one mustn't win."""
        self._looks = getattr(self, "_looks", {})
        self._looks[kind] = mine = self._looks.get(kind, 0) + 1
        return lambda result: apply(result) if self._looks.get(kind) == mine else None

    def set_drives(self, drives: list) -> None:
        """A USB stick, USB drive or SD card put in or taken out: its games come / go."""
        if list(drives) == self.drives:
            return
        self.drives = list(drives)
        self.reload_roms()
        self.check_speeds()
        for page in self.pages_of(QWidget):
            if hasattr(page, "drives_changed"):  # a game's page: Move offers what's in now
                page.drives_changed()

    def reload_roms(self) -> None:
        self.reload_windows()
        self.reload_linux()
        self.reload_minecraft()
        if self.emulation is None:
            return
        paths, drives = self.emulation, tuple(self.drives)

        def work():
            import os

            from gamingcrypt.emulation.library import scan_all

            if os.path.ismount(paths.root.parent) and not paths.roms.exists():
                paths.ensure()  # first time on an unlocked drive: the folders to put things in
            finish_moves(self, rom_folders(paths, drives))
            found = scan_all(paths, drives)
            return with_remembered(self, "roms", found, drives)

        run_async(work, self.latest("roms", self._roms_loaded), lambda _e: None, owner=self)

    def favorites(self) -> list[int]:
        """The starred games that are still here: a removed (or renamed) ROM, Windows or Linux game
        keeps its star - it's back when the game is - but isn't counted. Steam games always are (the
        Favorites page shows uninstalled ones too)."""
        from gamingcrypt.minecraft.library import MINECRAFT_APPID_BASE

        here = {g.appid for games in [*self.roms.values(), self.pc_games()] for g in games}
        return [appid for appid in self.profiles.favorites() if appid < MINECRAFT_APPID_BASE or appid in here]

    def rated(self, games: list) -> list:
        """The games whoever uses the tab may see."""
        from gamingcrypt import ratings

        if not ratings.limited(self):
            return games

        return [g for g in games if ratings.allowed(g, self)]

    def refilter(self, kind: str) -> None:
        """A rating came in (a user with an age): what it's about is filtered anew."""
        from gamingcrypt import ratings

        if not ratings.limited(self):
            return
        if kind == "romdb":
            self._roms_loaded(self._all_roms)
        elif kind == "steam":
            self.reload_installed()
        else:
            self._windows_loaded(self._all_windows)
            self._linux_loaded(self._all_linux)

    def _roms_loaded(self, found: dict) -> None:
        self._all_roms = found
        if self.age_limit is not None or self.picks_of is not None:
            found = {sid: kept for sid, games in found.items() if (kept := self.rated(games))}
        self.roms = found
        for games in found.values():
            if self.play_log is not None:
                self.play_log.apply(games)
            for game in games:
                self.rom_games[game.appid] = game
        self.home.set_systems(found)
        from gamingcrypt.ui.emulation_pages import SystemPage

        for page in self.pages_of(SystemPage):  # an open system's list shows what came / went
            page.set_games(found.get(page.system.id, []))
        self.home.update_continue()
        self.home.update_favorites()
        self.home.refresh_results()  # emulated games are in "Installed games" too
        self.refresh_game_pages()
        self.home.set_sticks()
        self.fill_facts()  # their genres and years
        self.fetch_missing_cores(found)

    # Windows games -------------------------------------------------------------------------
    def reload_windows(self) -> None:
        root, drives = self.windows_root, tuple(self.drives)
        if root is None:
            return

        def work():
            import os

            from gamingcrypt.wine.library import scan

            if not root.exists() and os.path.ismount(root.parent):
                root.mkdir(exist_ok=True)  # an unlocked drive: the folder to copy games into
            finish_moves(self, [root, *(d.windows for d in drives)])
            return with_remembered(self, "windows", scan(root, sizes=False, drives=drives), drives, root)

        run_async(work, self.latest("windows", self._windows_loaded), lambda _e: None, owner=self)

    def _windows_loaded(self, games: list) -> None:
        for game in games:
            profile = self.profiles.get(game.appid)
            game.last_played, game.minutes = profile.get("last_played"), profile.get("minutes", 0)
        self._all_windows = games
        games = self.rated(games)
        self.windows_games = games
        from gamingcrypt.ui.wine_pages import WindowsLibraryPage

        for page in self.pages_of(WindowsLibraryPage, exactly=True):  # open: shows what came / went - or moved
            if list(page.games) != list(games):  # (the games themselves: a moved one has the same id)
                page.set_games(games)
        self.home.apply_libraries()
        self.home.update_continue()
        self.home.update_favorites()
        self.home.refresh_results()
        self.refresh_game_pages()
        self.home.set_sticks()
        self.fill_facts()

    def windows_by_appid(self, appid: int):
        """A Windows or Linux game by its id."""
        return next((g for g in self.pc_games() if g.appid == appid), None)

    def pc_games(self) -> list:
        """The Windows and the Linux games - and the Minecraft instances."""
        return [*self.windows_games, *self.linux_games, *self.minecraft_games]

    def windows_runners(self) -> list:
        """Every Proton and Wine (looked for once - again after one was downloaded or removed)."""
        from gamingcrypt.wine import downloads

        now = downloads.generation()
        if self._runners is None or getattr(self, "_runners_generation", now) != now:
            from gamingcrypt.wine import runners

            self._runners = runners.available()
            self._runners_generation = downloads.generation()
        return self._runners

    def open_windows_library(self) -> None:
        from gamingcrypt.ui.wine_pages import WindowsLibraryPage, first_card

        page = WindowsLibraryPage(self, self.windows_games)
        self.push(page)
        first_card(page)

    def open_windows_game(self, game) -> None:
        from gamingcrypt.ui.wine_pages import WindowsGamePage

        page = WindowsGamePage(self, game)
        self.push(page)
        page.main_button.setFocus()

    def open_windows_upload(self) -> None:
        from gamingcrypt.ui.wine_pages import WindowsUploadPage

        if self.windows_root is None:
            return
        page = (self.upload_page_factory or WindowsUploadPage)(self.windows_root)
        page.closed.connect(self._windows_upload_closed)
        self.push(page)

    # Linux games: as the Windows ones ---------------------------------------------------------------
    def reload_linux(self) -> None:
        root, drives = self.linux_root, tuple(self.drives)
        if root is None:
            return

        def work():
            import os

            from gamingcrypt.linux.library import scan

            if not root.exists() and os.path.ismount(root.parent):
                root.mkdir(exist_ok=True)  # an unlocked drive: the folder to copy games into
            finish_moves(self, [root, *(d.linux for d in drives)])
            return with_remembered(self, "linux", scan(root, sizes=False, drives=drives), drives, root)

        run_async(work, self.latest("linux", self._linux_loaded), lambda _e: None, owner=self)

    def _linux_loaded(self, games: list) -> None:
        for game in games:
            profile = self.profiles.get(game.appid)
            game.last_played, game.minutes = profile.get("last_played"), profile.get("minutes", 0)
        self._all_linux = games
        games = self.rated(games)
        self.linux_games = games
        from gamingcrypt.ui.wine_pages import LinuxLibraryPage

        for page in self.pages_of(LinuxLibraryPage):  # open: shows what came / went - or moved
            if list(page.games) != list(games):  # (the games themselves: a moved one has the same id)
                page.set_games(games)
        self.home.apply_libraries()
        self.home.update_continue()
        self.home.update_favorites()
        self.home.refresh_results()
        self.refresh_game_pages()
        self.home.set_sticks()
        self.fill_facts()

    def linux_runners(self) -> list:
        """Directly - and Steam's runtime when it's there (looked for once)."""
        if self._linux_runners is None:
            from gamingcrypt.linux import runners

            self._linux_runners = runners.available()
        return self._linux_runners

    def open_linux_library(self) -> None:
        from gamingcrypt.ui.wine_pages import LinuxLibraryPage, first_card

        page = LinuxLibraryPage(self, self.linux_games)
        self.push(page)
        first_card(page)

    def open_linux_game(self, game) -> None:
        from gamingcrypt.ui.wine_pages import LinuxGamePage

        page = LinuxGamePage(self, game)
        self.push(page)
        page.main_button.setFocus()

    def open_linux_upload(self) -> None:
        from gamingcrypt.ui.wine_pages import LinuxUploadPage

        if self.linux_root is None:
            return
        page = (self.upload_page_factory or LinuxUploadPage)(self.linux_root)
        page.closed.connect(self._linux_upload_closed)
        self.push(page)

    # Minecraft -----------------------------------------------------------------------------------
    def reload_minecraft(self) -> None:
        root = self.minecraft_root
        if root is None:
            return

        def work():
            from gamingcrypt.minecraft.library import scan

            return scan(root)

        run_async(work, self._minecraft_loaded, lambda _e: None, owner=self)

    def _minecraft_loaded(self, games: list) -> None:
        for game in games:
            profile = self.profiles.get(game.appid)
            game.last_played, game.minutes = profile.get("last_played"), profile.get("minutes", 0)
        games = self.rated(games)
        self.minecraft_games = games
        from gamingcrypt.ui.minecraft_pages import MinecraftLibraryPage

        for page in self.pages_of(MinecraftLibraryPage):
            if [g.appid for g in page.games] != [g.appid for g in games]:
                page.set_games(games)
        self.home.apply_libraries()
        self.home.update_continue()
        self.home.update_favorites()
        self.home.refresh_results()

    def minecraft_paths(self):
        from gamingcrypt.minecraft.portable import Paths

        own = "" if self.user is None or self.user.admin else self.user.id  # (each user's own account)
        return Paths(self.minecraft_root, own)

    def minecraft_account(self):
        """The signed-in Microsoft account (looked up once)."""
        if self.minecraft_accounts is None and self.minecraft_root is not None:
            from gamingcrypt.minecraft import portable

            self.minecraft_accounts = portable.accounts(self.minecraft_paths()) if portable.available() else []
        return (self.minecraft_accounts or [None])[0]

    def open_minecraft_library(self) -> None:
        from gamingcrypt.ui.minecraft_pages import MinecraftLibraryPage
        from gamingcrypt.ui.wine_pages import first_card

        page = MinecraftLibraryPage(self, self.minecraft_games)
        self.push(page)
        first_card(page)

    def open_minecraft_game(self, game) -> None:
        from gamingcrypt.ui.minecraft_pages import MinecraftInstancePage

        page = MinecraftInstancePage(self, game)
        self.push(page)
        page.main_button.setFocus()

    def open_minecraft_upload(self) -> None:
        """(The library's add button:) a new instance."""
        from gamingcrypt.ui.minecraft_pages import NewInstancePage

        if self.minecraft_root is None:
            return
        page = NewInstancePage(self)
        self.push(page)
        page.name.setFocus()

    def open_minecraft_signin(self) -> None:
        from gamingcrypt.ui.minecraft_pages import SignInPage

        page = SignInPage(self)
        self.push(page)
        page.cancel_button.setFocus()

    def _linux_upload_closed(self) -> None:
        self.back()
        self.reload_linux()

    def _windows_upload_closed(self) -> None:
        self.back()
        self.reload_windows()  # the library page below shows what was copied in (_windows_loaded)

    def fetch_missing_cores(self, found: dict) -> None:
        """Systems with games get their RetroArch core in the background (see emulation/cores)."""
        fetch, paths = self.core_fetcher, self.emulation
        if fetch is None or paths is None or self._fetching_cores:
            return  # (the next reload catches what a running fetch didn't know about)
        self._fetching_cores = True
        from gamingcrypt.emulation.systems import BY_ID

        systems = [BY_ID[sid] for sid, games in found.items()
                   if games and sid in BY_ID and BY_ID[sid].emulator == "retroarch"]  # Eden: when played

        def work():
            from gamingcrypt.emulation import cores

            return [s.id for s in cores.missing(paths, systems) if fetch(paths, s, None) is not None]

        run_async(work, self._cores_fetched, lambda _e: self._cores_fetched([]), owner=self)

    def _cores_fetched(self, system_ids: list) -> None:
        self._fetching_cores = False
        if system_ids:
            from gamingcrypt.emulation.systems import short_name

            self.home.show_notice("RetroArch cores downloaded for " + ", ".join(short_name(i) for i in system_ids))

    @property
    def rom_games(self) -> dict:
        if not hasattr(self, "_rom_games"):
            self._rom_games = {}
        return self._rom_games

    def open_system(self, system_id: str) -> None:
        from gamingcrypt.emulation.systems import BY_ID
        from gamingcrypt.ui.emulation_pages import SystemPage

        page = SystemPage(self, BY_ID[system_id], self.roms.get(system_id, []))
        self.push(page)
        from gamingcrypt.ui.widgets import settle_focus

        first = page.cards.get(page.shown[0]) if page.shown else None
        settle_focus(page, first or page.search)  # the first game, not "‹ Back"

    def open_upload(self) -> None:
        from gamingcrypt.ui.upload_page import UploadPage

        if self.emulation is None:
            return
        page = (self.upload_page_factory or UploadPage)(self.emulation)
        page.closed.connect(self._upload_closed)
        self.push(page)

    def open_controls(self, system_id: str) -> None:
        from gamingcrypt.ui.controls_page import ControlsPage

        if self.layout_store is None:
            return
        page = ControlsPage(self.layout_store, system_id)
        page.closed.connect(self.back)
        self.push(page)

    def shader_picture(self, system, names: list[str]):
        """What the shader preview draws on: the newest screenshot of these games."""
        from pathlib import Path

        from gamingcrypt.ui import shader_preview

        folders = [Path.home() / "Pictures" / "GamingCrypt"]
        if self.emulation is not None:
            folders.insert(0, self.emulation.screenshots)
        return shader_preview.sample(system.id, shader_preview.find_screenshot(names, folders))

    def open_shaders(self, system_id: str) -> None:
        """The shaders every game of the system gets."""
        from gamingcrypt.emulation import shaders
        from gamingcrypt.emulation.systems import BY_ID
        from gamingcrypt.ui.shader_page import ShaderPage

        config, save = self.shader_config
        system = BY_ID[system_id]
        games = self.roms.get(system_id, [])
        names = [n for g in sorted(games, key=lambda g: -(g.last_played or 0)) for n in (g.name, g.path.stem)]

        def store(ids) -> None:
            shaders.set_system_shaders(config, system_id, ids or [])
            save(config)

        self.push(ShaderPage(self, system, self.shader_picture(system, names),
                             shaders.system_shaders(config, system_id), store))

    def open_language(self, system_id: str):
        """The console's language for every game of the system (Wii, Wii U, GameCube)."""
        from gamingcrypt.emulation.systems import BY_ID
        from gamingcrypt.ui.emulation_pages import SystemLanguagePage

        config, save = self.shader_config
        page = SystemLanguagePage(self, BY_ID[system_id], config, save)
        self.push(page)
        page.combo.setFocus()
        return page

    def open_upscaling(self, system_id: str):
        """The upscaling every game of the system gets (those without their own)."""
        from gamingcrypt.emulation.systems import BY_ID
        from gamingcrypt.ui.emulation_pages import SystemUpscalingPage

        config, save = self.shader_config
        page = SystemUpscalingPage(self, BY_ID[system_id], config, save)
        self.push(page)
        page.scaler_combo.setFocus()
        return page

    def open_game_shaders(self, game):
        """The game's own shaders - or its system's."""
        from gamingcrypt.emulation import shaders
        from gamingcrypt.ui.shader_page import ShaderPage

        config, _save = self.shader_config
        own = shaders.own_shaders(self.profiles.get(game.appid))
        page = ShaderPage(self, game.system, self.shader_picture(game.system, [game.name, game.path.stem]), own,
                          lambda ids: self.profiles.set(game.appid, "shaders", ids),
                          default=shaders.system_shaders(config, game.system.id), game_name=game.name)
        self.push(page)
        return page

    def _upload_closed(self) -> None:
        self.back()
        self.reload_roms()  # new games show up right away

    def open_rom(self, game) -> None:
        from gamingcrypt.ui.emulation_pages import RomGamePage

        page = RomGamePage(self, game)
        self.push(page)
        page.main_button.setFocus()

    def _installed_loaded(self, games: list[SteamGame]) -> None:
        for game in games:
            self.games[game.appid] = game
        self.home.set_installed(games)
        self.home.reloaded()
        self.fill_facts()

    # genres and release dates, from the store - one game after the other ---------------------
    FACTS_DELAY_MS = 1500  # the store answers only so many questions a minute

    def facts_queue(self) -> list:
        """What's still unknown: ("romdb", system) - the genres / years of its games; ("steam",
        game) - its store page; ("match", game) - which Steam game a Windows / Linux game is;
        ("store", appid) - the store page of that one."""
        queue = []
        if self.rom_facts is not None:  # emulated games: one list per system (libretro-database)
            # (every game there is, also those a user with an age doesn't see yet: their ratings come this way)
            queue += [("romdb", sid) for sid, games in (self._all_roms or self.roms).items()
                      if games and self.rom_facts.needs_fetch(sid)]
        needs = getattr(self.service, "needs_metadata", None)
        if needs is None:
            return queue
        queue += [("steam", g) for g in [*self.home.installed, *getattr(self.service, "unrated", [])] if needs(g)]
        needs_for = getattr(self.service, "needs_metadata_for", None)
        for game in ([*self._all_windows, *self._all_linux] if self.age_limit is not None or self.picks_of is not None
                     else self.pc_games()):
            covers = getattr(self, f"{game.KIND}_covers", None)
            if covers is None:
                continue
            appid = covers.known_appid(game)
            if appid is None:
                queue.append(("match", game))
            elif appid and needs_for is not None and needs_for(appid):
                queue.append(("store", appid))
        return queue

    def fill_facts(self) -> None:
        if getattr(self, "_filling_facts", False):
            return
        queue = self.facts_queue()
        if not queue:
            return
        self._filling_facts = True
        kind, what = queue[0]
        service = self.service

        def work():
            if kind == "steam":
                service.fetch_metadata(what.appid)
                service.apply_metadata(what)
            elif kind == "store":
                service.fetch_metadata(what)
            elif kind == "romdb":
                if not self.rom_facts.fetch(what):
                    raise OSError("offline")
            else:
                appid = getattr(self, f"{what.KIND}_covers").match_appid(what)
                if appid is None:
                    raise OSError("offline")
                if appid and getattr(service, "needs_metadata_for", lambda _a: False)(appid):
                    service.fetch_metadata(appid)

        def done(_result=None) -> None:
            self.refilter(kind)  # (before the next one may start)
            self._filling_facts = False
            home = self.home
            home.invalidate_facts()
            if home.narrowed() or (home.sort_combo.currentData() or "name") != "name":
                home.refresh_results()  # what's shown may change
            else:
                home.update_facts(home.all_games())  # only the choices: the list doesn't jump while browsing
            QTimer.singleShot(self.FACTS_DELAY_MS, self, self.fill_facts)

        def failed(_exc) -> None:
            self._filling_facts = False  # offline: again with the next reload

        run_async(work, done, failed, owner=self)

    # which game an emulated file is, chosen by hand -----------------------------
    def open_identify(self, game) -> None:
        from gamingcrypt.ui.identify_page import IdentifyPage

        if self.rom_names is None:
            return
        page = IdentifyPage(self, game)
        page.chosen.connect(lambda name: self.identified(game, name))
        self.push(page)
        page.search.setFocus()

    def identified(self, game, name) -> None:
        """Its cover, genre and year by that name from now on (name None: found automatically again)."""
        from PySide6.QtGui import QPixmapCache

        self.rom_names.set(game, name or None)
        self.covers.forget(game)
        self.rom_facts.forget(game)
        QPixmapCache.clear()  # the same file name, a new picture
        self.back()
        self.refresh_covers(game)
        self.home.invalidate_facts()
        self.home.refresh_results()  # the filters know its genre and year now
        from gamingcrypt.ui.emulation_pages import RomGamePage

        for page in self.pages_of(RomGamePage):
            if page.game.appid == game.appid:
                page.show_recognised()

    # a game's picture, chosen by hand ----------------------------------------
    def open_saves(self, game) -> None:
        """Who has which saves of it (a Windows or an emulated game)."""
        from gamingcrypt import saves
        from gamingcrypt.emulation.library import RomGame
        from gamingcrypt.ui.saves_page import SavesPage

        box = saves.RomSaves(self.emulation.root, game) if isinstance(game, RomGame) else saves.PrefixSaves(game)
        self.push(SavesPage(self, game, box))

    def open_cover_picker(self, game) -> None:
        from gamingcrypt.ui.cover_picker import open_picker

        open_picker(self, game, self.refresh_covers, lambda text: self.home.show_notice(text, error=True))

    def gamepad_west(self) -> bool:
        """X: the highlighted game (card or page) in or out of Favorites."""
        from gamingcrypt.ui.cover_picker import game_of

        window = self.window()
        game = game_of(window.focusWidget() if window else None, self)
        if game is None:
            return False
        page = self.currentWidget()
        button = getattr(page, "favorite_button", None)
        if button is not None and getattr(page, "game", None) is game:
            button.toggle()  # the page saves it and shows it
            on = button.isChecked()
        else:
            on = not self.profiles.is_favorite(game.appid)
            try:
                self.profiles.set(game.appid, "favorite", True if on else None)
            except OSError:
                return True
            self.home.update_favorites()
        notify = getattr(window, "notify", None)
        if callable(notify):
            notify(f"{game.name}: {'added to' if on else 'removed from'} Favorites", "★" if on else "☆")
        return True

    def gamepad_north(self) -> bool:
        """Y: another picture for the game (its page - on a page with a search field Y searches,
        ui/search_key.py)."""
        from gamingcrypt.ui.cover_picker import game_of

        window = self.window()
        game = game_of(window.focusWidget() if window else None, self)
        if game is None:
            return False
        self.open_cover_picker(game)
        return True

    def refresh_covers(self, game) -> None:
        """Every picture of that game in the tab (cards, Continue playing, its page) anew."""
        from gamingcrypt.ui.cover_picker import game_of, load_game_cover

        for cover in self.findChildren(Cover):
            other = game_of(cover, self)
            if other is not None and type(other) is type(game) and other.appid == game.appid:
                load_game_cover(cover, other, self, cover.width(), cover.height())

    # entry points -----------------------------------------------------------
    def open_steam(self) -> None:
        from gamingcrypt.ui.steam_page import SteamLibraryPage

        self.push(SteamLibraryPage(self))

    def open_game(self, appid: int) -> None:
        from gamingcrypt.ui.game_detail import GameDetailPage

        game = self.games.get(appid)
        if game is not None:
            page = GameDetailPage(self, game)
            self.push(page)
            page.main_button.setFocus()  # Play / Download is the obvious next step

    def open_favorites(self) -> None:
        from gamingcrypt.ui.recent_page import FavoritesPage

        self.push(FavoritesPage(self))

    def open_stick(self, key: str) -> None:
        from gamingcrypt.ui.recent_page import StickPage

        self.push(StickPage(self, key))

    def open_recent(self) -> None:
        from gamingcrypt.ui.recent_page import RecentPage

        self.push(RecentPage(self))

    def open_store(self) -> None:
        from gamingcrypt.ui.store_page import StorePage

        page = StorePage(self)
        self.push(page)
        page.search.setFocus()  # ready to search: A opens the keyboard (it isn't up by itself)
