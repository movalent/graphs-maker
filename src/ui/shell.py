"""The frame the window is built in: the panel, the file bar, the notebook and the buttons.

This is the part of the window that exists before any setting is chosen. It puts the file
bar at the top, the save and reset buttons at the bottom, the scrollable column between
them, and the notebook of tabs inside that. Nothing here knows what any setting means; it
only decides where the settings are put.
"""

from __future__ import annotations

import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont

from matplotlib.text import Text

from src.cli import resolve_output
from src.preferences import Preferences, save_preferences
from src.ui.base import _SYNTHETIC_EVENT, MIN_CANVAS_WIDTH, MIN_WINDOW_HEIGHT, NO_FILE, PANEL_WIDTH, _AppBase
from src.ui.preferences_dialog import PreferencesDialog
from src.ui.widgets import bind_wheel, wheel_units


class _TabManager:
    """A tab manager that mimics ttk.Notebook interface for tests.

    Uses buttons instead of a real notebook, with tabs fixed in the header
    and content in the scrollable body.
    """

    def __init__(self, tab_names: tuple[str, ...]):
        self._tab_names = tab_names
        self._tabs: list[ttk.Button] = []
        self._name_to_frame: dict[str, tk.Frame] = {}
        self._current_tab: str = ''
        self._switch_callback: callable = None

    def _build(
        self,
        header: ttk.Frame,
        content_parent: ttk.Frame,
        switch_callback: callable,
    ) -> dict[str, tk.Frame]:
        """Build the tab buttons and content frames.

        Args:
            header: The fixed header frame for tab buttons.
            content_parent: The scrollable container for tab content.
            switch_callback: Called with tab name when selection changes.

        Returns:
            Dictionary mapping tab names to their content frames.
        """
        from tkinter import ttk
        tab_button_frame = ttk.Frame(header)
        tab_button_frame.pack(fill=tk.X, pady=(8, 0))

        self._switch_callback = switch_callback
        self._tab_buttons = []
        self._tab_frames = {}

        for name in self._tab_names:
            content_frame = ttk.Frame(content_parent, padding=6)
            self._tab_frames[name] = content_frame

            btn = ttk.Button(
                tab_button_frame,
                text=name,
                command=lambda n=name: self._on_button_click(n),
            )
            btn.pack(side=tk.LEFT, fill=tk.X, expand=True)
            self._tabs.append(btn)
            # Store mapping from button name to content frame for tests
            self._name_to_frame[btn.winfo_name()] = content_frame

        return self._tab_frames

    def _on_button_click(self, tab_name: str) -> None:
        """Handle tab button click."""
        if self._switch_callback:
            self._switch_callback(tab_name)

    def tab(self, index_or_widget: int | str, option: str | None = None) -> str | None:
        """Mimic ttk.Notebook.tab() for tests.

        Returns tab text when called with index.
        """
        if isinstance(index_or_widget, int):
            if 0 <= index_or_widget < len(self._tabs):
                return self._tab_names[index_or_widget]
            return None
        return None

    def select(self, widget_or_index: int | str | None = None) -> None:
        """Mimic ttk.Notebook.select() for tests."""
        if widget_or_index is None:
            return
        if isinstance(widget_or_index, int):
            if 0 <= widget_or_index < len(self._tabs):
                self._tabs[widget_or_index].invoke()
        elif isinstance(widget_or_index, str):
            # Could be tab name like "General" or widget path like ".!frame.!button2"
            if widget_or_index in self._tab_names:
                self._on_button_click(widget_or_index)
            else:
                # Handle widget path strings like '.!frame.!button2'
                # The test passes the full path, so match the last component
                for i, btn in enumerate(self._tabs):
                    btn_path = btn.winfo_pathname(btn.winfo_id())
                    if widget_or_index == btn_path or widget_or_index in btn_path:
                        self._tabs[i].invoke()
                        break

    def index(self, option: str = None) -> int:
        """Mimic ttk.Notebook.index() for tests."""
        if option == 'end':
            return len(self._tabs)
        return 0

    def tabs(self) -> list[str]:
        """Return list of tab widget path strings for tests."""
        return [btn.winfo_pathname(btn.winfo_id()) for btn in self._tabs]

    def nametowidget(self, name: str) -> tk.Misc:
        """Return a widget by name for tests.

        Returns the content frame associated with the tab button name.
        """
        # Handle both full path and last component
        parts = name.split('.')
        key = parts[-1]
        if key in self._name_to_frame:
            return self._name_to_frame[key]
        raise tk.TclError(f'unknown widget name: {name}')

    def set_current_tab(self, name: str) -> None:
        """Set the currently selected tab name."""
        self._current_tab = name

    def update_tab_style(self) -> None:
        """Update button styles to show which tab is active."""
        for _, (name, btn) in enumerate(zip(self._tab_names, self._tabs)):
            if name == self._current_tab:
                btn.state(['pressed'])
            else:
                btn.state(['!pressed'])


class ShellMixin(_AppBase):
    """The panel the settings are put in, and the notebook of tabs they sit in."""

    def _build_controls(self) -> None:
        """Create the left hand control panel.

        The action buttons are packed to the bottom edge, so they are always given their
        space before the expanding sample list can take it. Packing them in order after
        the list squeezed the last one down to a few pixels whenever the window was
        shorter than the panel needed.

        The colour row and the notebook tabs are kept fixed at the top so they never
        scroll out of view. Only the active tab's content lives in the scrollable area.
        """
        self._build_menu()
        panel = ttk.Frame(self.root, padding=8, width=self.preferences.panel_width)
        panel.pack(side=tk.LEFT, fill=tk.Y)
        panel.pack_propagate(False)
        self.panel = panel

        self._build_file_bar(panel)
        self._build_action_buttons(panel)

        # Sample list above the fixed header
        self._build_sample_list(panel)

        # Fixed header: notebook tabs (these never scroll)
        header = ttk.Frame(panel)
        header.pack(side=tk.TOP, fill=tk.X)

        # Scrollable body holds only the active tab's content
        body = ttk.Frame(panel)
        body.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self._scroll_body(body)

        # Tab content must be a real child of the canvas inner frame so the canvas clips it.
        self._build_tabs(header)

    def _build_menu(self) -> None:
        """Create the application menu and its Preferences shortcut."""
        menu = tk.Menu(self.root)
        file_menu = tk.Menu(menu, tearoff=False)
        file_menu.add_command(label='Open…', command=self._open_file)
        file_menu.add_command(
            label='Export…',
            command=lambda: self._save(self.preferences.default_export_format),
        )
        file_menu.add_separator()
        file_menu.add_command(
            label='Preferences…',
            command=self._open_preferences,
            accelerator='Ctrl+,',
        )
        file_menu.add_separator()
        file_menu.add_command(label='Exit', command=self.root.destroy)
        menu.add_cascade(label='File', menu=file_menu)

        # Help menu
        help_menu = tk.Menu(menu, tearoff=False)
        help_menu.add_command(
            label='Data Pane Shortcuts…',
            command=self._show_help_dialog,
            accelerator='F1',
        )
        menu.add_cascade(label='Help', menu=help_menu)

        self.root.configure(menu=menu)
        self.root.bind('<Control-comma>', self._preferences_shortcut)
        self.root.bind('<F1>', self._help_shortcut)

    def _help_shortcut(self, _event: tk.Event[tk.Misc]) -> str:
        """Open help dialog from F1 without allowing the key to reach another control."""
        self._show_help_dialog()
        return 'break'

    def _show_help_dialog(self) -> None:
        """Show the data pane shortcuts help dialog."""
        from src.ui.help_dialog import show_help_dialog
        show_help_dialog(self.root)

    def _preferences_shortcut(self, _event: tk.Event[tk.Misc]) -> str:
        """Open Preferences from Ctrl+, without allowing the key to reach another control."""
        self._open_preferences()
        return 'break'

    def _open_preferences(self) -> None:
        """Show the application preferences dialog."""
        PreferencesDialog(self.root, self.preferences, self._apply_preferences)

    def _apply_preferences(self, preferences: Preferences) -> bool:
        """Save and activate preferences without changing the current graph configuration."""
        try:
            save_preferences(preferences)
        except OSError as error:
            messagebox.showerror('Preferences not saved', str(error), parent=self.root)
            return False
        self.preferences = preferences
        self.state.set_preferences(preferences)
        self._sync_data()
        if not self._output_hint_explicit:
            self.output_hint = None
            self.file_var.set(self._file_label())
        self.last_input_dir = (
            preferences.last_input_dir if preferences.remember_last_directories else ''
        ) or preferences.default_input_dir or '.'
        self.last_output_dir = (
            preferences.last_output_dir if preferences.remember_last_directories else ''
        ) or preferences.default_output_dir or '.'
        self.last_dir = self.last_input_dir
        self._apply_ui_preferences()
        self._update_refresh_button()
        if preferences.auto_refresh_preview and self.preview_stale:
            self.redraw(mark_dirty=False)
        return True

    def _apply_ui_preferences(self, apply_panel: bool = True) -> None:
        """Apply UI fonts and, at startup, the configured control-panel width."""
        style = ttk.Style(self.root)
        font_spec = (self.preferences.ui_font_family, self.preferences.ui_font_size)
        style.configure('.', font=font_spec)
        style.configure('Treeview', font=font_spec)
        style.configure('Treeview.Heading', font=(*font_spec, 'bold'))
        if apply_panel:
            self.panel.configure(width=self.preferences.panel_width)
            self.root.minsize(
                self.preferences.panel_width + MIN_CANVAS_WIDTH,
                MIN_WINDOW_HEIGHT,
            )

        fonts: dict[tuple[str, str], tkfont.Font] = {}
        if not self._initial_wraplengths:
            self._record_wraplengths(self.root)

        def update_widget(widget: tk.Misc) -> None:
            options = set(widget.keys())
            if 'wraplength' in options:
                original_width = self._initial_wraplengths.get(str(widget), 0)
                if original_width > 0:
                    wrap_adjustment = PANEL_WIDTH - original_width
                    widget.tk.call(
                        str(widget),
                        'configure',
                        '-wraplength',
                        max(100, self.preferences.panel_width - wrap_adjustment),
                    )
            if 'font' in options:
                current = widget.cget('font')
                if current:
                    parsed = tkfont.Font(root=self.root, font=current)
                    actual = parsed.actual()
                    key = (str(actual['weight']), str(actual['slant']))
                    if key not in fonts:
                        fonts[key] = tkfont.Font(
                            root=self.root,
                            family=self.preferences.ui_font_family,
                            size=self.preferences.ui_font_size,
                            weight='bold' if key[0] == 'bold' else 'normal',
                            slant='italic' if key[1] == 'italic' else 'roman',
                        )
                    widget.tk.call(str(widget), 'configure', '-font', fonts[key].name)
            for child in widget.winfo_children():
                update_widget(child)

        update_widget(self.root)
        self._ui_fonts = list(fonts.values())

    def _record_wraplengths(self, widget: tk.Misc) -> None:
        """Remember existing wrap widths so subsequent preference changes remain stable."""
        for child in widget.winfo_children():
            if 'wraplength' in set(child.keys()):
                try:
                    width = int(child.cget('wraplength'))
                except (TypeError, ValueError, tk.TclError):
                    width = 0
                if width > 0:
                    self._initial_wraplengths[str(child)] = width
            self._record_wraplengths(child)

    def _update_refresh_button(self) -> None:
        """Enable manual refresh only while graph preview updates are paused."""
        if hasattr(self, 'refresh_button'):
            should_show = not self.preferences.auto_refresh_preview
            if should_show and not self.refresh_button.winfo_manager():
                self.refresh_button.pack(side=tk.BOTTOM, fill=tk.X, pady=(0, 4))
            elif not should_show and self.refresh_button.winfo_manager():
                self.refresh_button.pack_forget()
            self.refresh_button.configure(
                state='normal' if not self.preferences.auto_refresh_preview and self.preview_stale else 'disabled'
            )

    def _remember_directory(self, kind: str, directory: Path) -> None:
        """Persist the last-used folder when directory remembering is enabled."""
        if not self.preferences.remember_last_directories:
            return
        if kind == 'input':
            self.last_input_dir = str(directory)
            updated = replace(self.preferences, last_input_dir=self.last_input_dir)
        else:
            self.last_output_dir = str(directory)
            updated = replace(self.preferences, last_output_dir=self.last_output_dir)
        self.last_dir = self.last_input_dir
        try:
            save_preferences(updated)
        except OSError as error:
            messagebox.showerror('Preferences not saved', str(error), parent=self.root)
            return
        self.preferences = updated
        self.state.set_preferences(updated)

    def _build_action_buttons(self, panel: ttk.Frame) -> None:
        """Create the buttons that stay pinned to the bottom of the panel.

        Args:
            panel: The control panel the buttons are added to.

        """
        ttk.Separator(panel).pack(side=tk.BOTTOM, fill=tk.X, pady=6)
        self.refresh_button = ttk.Button(
            panel,
            text='Refresh graph',
            command=lambda: self.redraw(mark_dirty=False),
            state='disabled',
        )
        self.refresh_button.pack(side=tk.BOTTOM, fill=tk.X, pady=(0, 4))
        ttk.Button(panel, text='Save PDF…', command=lambda: self._save('pdf')).pack(side=tk.BOTTOM, fill=tk.X)
        ttk.Button(panel, text='Save PNG…', command=lambda: self._save('png')).pack(
            side=tk.BOTTOM, fill=tk.X, pady=(4, 0)
        )
        ttk.Button(panel, text='Reset', command=self._reset).pack(side=tk.BOTTOM, anchor=tk.W, pady=(4, 0))
        # The rows are only asked about when a sheet carries no markers, so a sheet that
        # does carry them can be re-read differently through this button instead.
    def _build_file_bar(self, panel: ttk.Frame) -> None:
        """Create the row that opens files and shows which one is loaded.

        Args:
            panel: The control panel the row is added to.

        """
        bar = ttk.Frame(panel)
        bar.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(bar, text='Open…', command=self._open_file).pack(side=tk.LEFT)
        self.file_var = tk.StringVar(value=self._file_label())
        ttk.Label(
            bar,
            textvariable=self.file_var,
            font=('Segoe UI', 9, 'italic'),
            foreground='#666666',
        ).pack(side=tk.LEFT, padx=8)
    def _scroll_body(self, body: ttk.Frame) -> None:
        """Fill ``body`` with a scrollable column holding every option.

        The wheel is bound to the widgets of this panel rather than to the whole window.
        A window wide binding also fires when the pointer is over the graph or the data
        preview, so scrolling there moved this column instead, which reads as though the
        two panes were joined together. Binding only here keeps the wheel where the
        content it moves actually is.

        Args:
            body: The frame that holds the scrollable area.

        """
        canvas = tk.Canvas(body, highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(body, orient=tk.VERTICAL, command=canvas.yview)
        inner = ttk.Frame(canvas)
        window = canvas.create_window((0, 0), window=inner, anchor=tk.NW)
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        inner.bind('<Configure>', lambda _e: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda e: canvas.itemconfigure(window, width=e.width))
        self._body_canvas = canvas
        self._body_inner = inner

    def _on_body_wheel(self, event: tk.Event[tk.Misc]) -> str:
        """Scroll active options only when they extend beyond the visible body.

        Args:
            event: The mouse wheel event over an active tab control.

        Returns:
            ``'break'`` so the event cannot trigger another canvas binding.

        """
        bounds = self._body_canvas.bbox('all')
        if bounds is None or bounds[3] - bounds[1] <= self._body_canvas.winfo_height():
            self._body_canvas.yview_moveto(0)
            return 'break'
        units = wheel_units(event)
        if units:
            self._body_canvas.yview_scroll(units, 'units')
        return 'break'

    def _build_tabs(self, header: ttk.Frame) -> None:
        """Create the tab buttons in the fixed header and content frames for the scrollable body.

        The tab buttons live in the header so they never scroll. Each tab's content is
        built into its own frame; all frames are packed in the scrollable body but
        only the active tab's content is visible.

        Args:
            header: The fixed header frame where the tab buttons are placed.

        """
        self._tab_manager = _TabManager(('Graph', 'Appearance', 'Axes & Scale'))
        self._tab_frames = self._tab_manager._build(header, self._body_inner, self._switch_tab)

        # Build content into the frames
        self._build_graph_tab(self._tab_frames['Graph'])
        self._build_appearance_tab(self._tab_frames['Appearance'])
        self._build_axes_tab(self._tab_frames['Axes & Scale'])

        # Expose the tab manager interface for tests
        self.tabs = self._tab_manager

        # Show initial tab (scrollable body may not exist yet; _show_tab_content handles this)
        self._current_tab = self._tab_manager._tab_names[0]
        self._tab_manager.set_current_tab(self._current_tab)
        self._update_tab_button_styles()
        self._show_tab_content()

    def _sync_visibility(self) -> None:
        """Refresh visibility across the tab mixins after a tab or chart change."""
        from src.ui.axes_tab import AxesTabMixin
        from src.ui.graph_tab import GraphTabMixin
        from src.ui.sample_list import SampleListMixin
        from src.ui.style_tab import StyleTabMixin

        SampleListMixin._sync_visibility(self)
        GraphTabMixin._sync_visibility(self)
        StyleTabMixin._sync_visibility(self)
        AxesTabMixin._sync_visibility(self)

    def _switch_tab(self, tab_name: str) -> None:
        """Switch to the given tab."""
        if tab_name == self._current_tab:
            return
        self._current_tab = tab_name
        self._tab_manager.set_current_tab(tab_name)
        self._tab_manager.update_tab_style()
        self._show_tab_content()
        self._sync_visibility()

    def _update_tab_button_styles(self) -> None:
        """Update button styles to show which tab is active."""
        self._tab_manager.update_tab_style()

    def _show_tab_content(self) -> None:
        """Show the active tab's content in the scrollable body."""
        if not hasattr(self, '_tab_frames') or not self._tab_frames:
            return
        if not hasattr(self, '_body_inner') or self._body_inner is None:
            return
        # All frames are packed in the inner frame; just show/hide
        active_frame = None
        for name, frame in self._tab_frames.items():
            if name == self._current_tab:
                frame.pack(fill=tk.BOTH, expand=True)
                active_frame = frame
            else:
                frame.pack_forget()
        # Update scroll region based on only the active frame
        if active_frame:
            active_frame.update_idletasks()
            # Bind wheel to the active frame and its children
            bind_wheel(active_frame, self._on_body_wheel)
            self._body_inner.update_idletasks()
            self._body_canvas.configure(scrollregion=self._body_canvas.bbox('all'))
            self._body_canvas.yview_moveto(0)
        else:
            self._body_inner.update_idletasks()
            self._body_canvas.configure(scrollregion=self._body_canvas.bbox('all'))

    def _file_label(self) -> str:
        """Return the text describing the loaded file.

        Returns:
            The file name, a pending note about the output path, or a prompt to open one.

        """
        if self.input_path is not None:
            return self.input_path.name
        if self.output_hint is not None:
            return f'Will save to {self.output_hint.name}'
        return NO_FILE
    def _save(self, image_format: str | None = None) -> None:
        """Save the current graph through a file dialog.

        Args:
            image_format: File format extension, or the configured default when omitted.

        """
        image_format = image_format or self.preferences.default_export_format
        if not self.state.dataset.samples and not self.state.dataset.series:
            messagebox.showinfo('Nothing to save', 'Open an Excel file first.', parent=self.root)
            return
        suggested = self.output_hint or resolve_output(self.input_path or Path('graph'), None, image_format)
        if self.output_hint is None and self.preferences.default_output_dir:
            suggested = Path(self.preferences.default_output_dir) / suggested.name
        if self.output_hint is None and self.preferences.last_output_dir and self.preferences.remember_last_directories:
            suggested = Path(self.preferences.last_output_dir) / suggested.name
        suggested = suggested.with_suffix(f'.{image_format}')
        target = filedialog.asksaveasfilename(
            parent=self.root,
            title='Save graph',
            defaultextension=f'.{image_format}',
            initialdir=str(suggested.parent) if str(suggested.parent) else self.last_output_dir,
            initialfile=suggested.name,
            filetypes=[(f'{image_format.upper()} image', f'*.{image_format}'), ('All files', '*.*')],
        )
        if not target:
            return
        transparent = self.preferences.default_transparent_background
        if self.preferences.show_confirmations:
            chosen_transparency = messagebox.askyesnocancel(
                'Export background',
                'Use a transparent background? Choose No for white.',
                parent=self.root,
                default=messagebox.YES if transparent else messagebox.NO,
            )
            if chosen_transparency is None:
                return
            transparent = chosen_transparency
        if image_format == 'jpg':
            transparent = False
        path = Path(target)
        if path.suffix.lower() != f'.{image_format}':
            path = path.with_suffix(f'.{image_format}')
        path.parent.mkdir(parents=True, exist_ok=True)
        figure = self.canvas.figure
        display_width, display_height = (float(value) for value in figure.get_size_inches())
        background_patches = [
            (patch, patch.get_facecolor())
            for text in figure.findobj(match=Text)
            if (patch := text.get_bbox_patch()) is not None
        ]
        background_patches.extend(
            (legend.get_frame(), legend.get_frame().get_facecolor())
            for axes in figure.axes
            if (legend := axes.get_legend()) is not None
        )
        figure.set_size_inches(*self._natural_figure_size, forward=False)
        try:
            if transparent:
                for patch, _facecolor in background_patches:
                    patch.set_facecolor('none')
            figure.savefig(
                path,
                format=image_format,
                dpi=self.preferences.default_export_dpi,
                bbox_inches='tight',
                transparent=transparent,
            )
        finally:
            for patch, facecolor in background_patches:
                patch.set_facecolor(facecolor)
            figure.set_size_inches(display_width, display_height, forward=False)
            self.canvas.draw_idle()
        self.output_hint = path
        self._remember_directory('output', path.parent)
        self.dirty = False
        self.file_var.set(self._file_label())
        self.root.title(f'{path.name} — GraphPad Prism style graph')
    def _reset(self) -> None:
        """Restore every setting to its default and redraw."""
        self._history_suspended = True
        try:
            self.state.reset()
            self._sync_from_state()
            self.redraw(mark_dirty=False)
            self._on_row_selected(_SYNTHETIC_EVENT)
            # The column selection is part of what a reset undoes, so the sheet is re-read
            # with every column again. Without this the graph would keep the samples the
            # user had left out while the preview showed them all back in the graph.
            if self.state.dataset.samples:
                self.sheet.select_all_columns()
                self._apply_column_selection()
        finally:
            self._history_suspended = False
        self.state.set_preview_assignment(
            {role.value: columns for role, columns in self.sheet.assignment.items()}
        )
        self.state.record_edit()
        self.dirty = False
    def _mark_dirty(self) -> None:
        """Record that the graph was adjusted, so a new file asks before discarding it."""
        if not self.syncing and (self.state.dataset.samples or self.state.dataset.series):
            self.state.set_preview_assignment(
                {role.value: columns for role, columns in self.sheet.assignment.items()}
            )
            if not self._history_suspended:
                self.state.record_edit(coalesce=self._focused_text_widget())
            self.dirty = True
