"""The interactive window: assembling it, and the two ways into it.

The window itself is in :mod:`src.ui`, one module per part of it, and this module is the
small part that has to know about all of them: it composes the parts into
:class:`GraphPadApp`, and it holds the two entry points, the command line parser and
:func:`main`, that the outside world uses to reach the window.

Because the parts are composed rather than nested, almost nothing here is a method. What is
left is the constructor, the few calls that cross between parts, and the running of the
thing.

This file also runs when executed directly, as ``python src/app.py``, not just as
``python -m src.app``, so the imports below are deliberately placed after the start up
block and are marked accordingly.
"""

from __future__ import annotations

import argparse
import os
import sys
import tkinter as tk
from collections.abc import Callable, Sequence
from pathlib import Path
from tkinter import filedialog, ttk
from tkinter import font as tkfont

# Running this file directly, as ``python src/app.py``, puts src/ on sys.path instead of
# the project root, so the ``src`` package would not be importable. Adding the parent
# directory makes both that form and ``python -m src.app`` work. This has to happen before
# the package is imported below.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

# The window embeds the figure, so the interactive backend has to be selected before
# pyplot or any canvas is created.
os.environ.setdefault('MPLBACKEND', 'TkAgg')
os.environ.setdefault('MKL_THREADING_LAYER', 'SEQUENTIAL')

# ruff: noqa: E402 - the environment and path must be prepared before these imports.
from src.app_state import AppState
from src.excel_reader import SheetLayout
from src.models import SAMPLE_CHARTS
from src.preferences import Preferences, load_preferences
from src.ui.annotations import AnnotationMixin
from src.ui.appearance_tab import AppearanceTabMixin
from src.ui.axes_tab import AxesTabMixin
from src.ui.base import (
    _SYNTHETIC_EVENT,
    MIN_CANVAS_WIDTH,
    MIN_WINDOW_HEIGHT,
)
from src.ui.data_pane import EMPTY_DATASET, DataPaneMixin
from src.ui.graph_tab import GraphTabMixin
from src.ui.sample_list import SampleListMixin
from src.ui.shell import ShellMixin


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser for the interactive window.

    Returns:
        The configured parser.

    """
    parser = argparse.ArgumentParser(
        prog='graphpad-app',
        description='Adjust a GraphPad Prism style graph in an interactive window.',
    )
    parser.add_argument(
        '--input',
        type=Path,
        default=None,
        help='Optional file to open straight away; choose one in the window if omitted.',
    )
    parser.add_argument('--output', type=Path, help='Path suggested by default when saving.')
    return parser


class GraphPadApp(
    ShellMixin,
    SampleListMixin,
    DataPaneMixin,
    GraphTabMixin,
    AnnotationMixin,
    AxesTabMixin,
    AppearanceTabMixin,
):
    """The main window, holding the controls on the left and the graph on the right.

    The window is one window, so it is written as a class assembled from the parts it is
    made of rather than as several objects passing messages about. Each part is in
    :mod:`src.ui` and is named for what it holds, not for where it sits: the shell the
    controls are put in, the list of samples, the graph and the sheet, and one module per
    tab of the notebook. The shape each part may take is written down once in
    :mod:`src.ui.base`.

    What is left here is the window itself: the constructor that starts the parts off, the
    few calls that cross between them, and the entry points the command line uses. A part
    owns the fields it builds and puts them back itself, so nothing here has to know that
    the Plot style tab has a ``bar_width_var``.

    Attributes:
        state: The dataset and settings being edited.
        root: The Tk root window.
        listbox: Reorderable list of sample names.
        sheet: The worksheet preview below the graph, used to pick the columns to plot.
        input_path: The workbook currently loaded, if any.
        output_hint: Path suggested by default when saving.

    """

    def __init__(
        self,
        state: AppState | None = None,
        input_path: Path | None = None,
        output_hint: Path | None = None,
        preferences: Preferences | None = None,
    ) -> None:
        """Build the window and draw the graph once.

        Args:
            state: The dataset and settings to edit; an empty one is used when omitted so
                the window can be opened before a file is chosen.
            input_path: Source workbook, used to suggest a name when saving.
            output_hint: Path suggested by default when saving.
            preferences: Application defaults, loaded from disk when omitted.

        """
        self.preferences = preferences or load_preferences()
        self.state = state or AppState(EMPTY_DATASET, preferences=self.preferences)
        self.state.preferences = self.preferences
        is_xy_data = bool(self.state.dataset.series) or self.state.config.chart == 'scatter'
        self.available_chart_kinds = ('scatter',) if is_xy_data else SAMPLE_CHARTS
        if is_xy_data:
            self.state.config.chart = 'scatter'
        self.input_path = input_path
        self.output_hint = output_hint
        self._output_hint_explicit = output_hint is not None
        self.dirty = False
        self.preview_stale = False
        self._history_suspended = False
        self.last_input_dir = (
            self.preferences.last_input_dir if self.preferences.remember_last_directories else ''
        ) or self.preferences.default_input_dir or '.'
        self.last_output_dir = (
            self.preferences.last_output_dir if self.preferences.remember_last_directories else ''
        ) or self.preferences.default_output_dir or '.'
        self.last_dir = self.last_input_dir
        self.syncing = False
        # The rows chosen for each workbook, so a sheet is only asked about once. Keyed by
        # file name rather than path because the choice belongs to the sheet, not to where
        # the file happens to sit.
        self._remembered_layout: dict[str, SheetLayout] = {}
        self.palette_popup: tk.Toplevel | None = None
        self._ui_fonts: list[tkfont.Font] = []
        self._initial_wraplengths: dict[str, int] = {}

        self.root = tk.Tk()
        self.root.title('GraphPad Prism style graph')
        # Open full screen so the graph and both panes have room to breathe.
        # The window is not mapped until mainloop() starts, so there is no flashing
        # before the startup dialog is shown.
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        self.root.geometry(f'{screen_width}x{screen_height}+0+0')
        self.root.minsize(self.preferences.panel_width + MIN_CANVAS_WIDTH, MIN_WINDOW_HEIGHT)
        self.root.bind('<Control-z>', self._undo_shortcut)
        self.root.bind('<Control-y>', self._redo_shortcut)
        self.root.bind('<Control-Shift-KeyPress-Z>', self._redo_shortcut)

        style = ttk.Style(self.root)
        if 'vista' in style.theme_names():
            style.theme_use('vista')

        self._build_controls()
        self._build_canvas()
        self._apply_ui_preferences()
        self._sync_from_state()
        self.redraw(mark_dirty=False)
        if self.state.dataset.samples:
            self._select_row(0)


    def _sync_scatter_panels(self) -> None:
        """Show, hide or grey out the controls that depend on the kind of graph.

        The Graph tab has to be told where the x values are and which row names the
        series, and a bar graph decides both for itself, so that block is hidden entirely
        for a bar graph. The x range on the Axis tab is the other way round: the field is
        still shown, because a block that changes shape as the graph type changes is harder
        to follow than one that is simply greyed out and ignored.

        """
        scatter = self.state.config.chart == 'scatter'
        if scatter and not self.xy_frame.winfo_manager():
            self.xy_frame.pack(fill=tk.X)
        elif not scatter and self.xy_frame.winfo_manager():
            self.xy_frame.pack_forget()
        # A bar graph has no x values to scale, so neither the range nor the scale can mean
        # anything: its x axis is a row of categories, which has no logarithmic form. The
        # title is greyed out for the same reason, because a bar graph names its samples
        # along that axis instead of labelling it. The fields keep whatever was typed into
        # them and are simply not editable, so a switch back to a scatter plot does not
        # silently lose a title that was already worked out.
        for field in (
            self.x_max_entry,
            self.x_step_entry,
            self.x_axis_type_combo,
            self.x_title_entry,
            self.x_break_low_entry,
            self.x_break_high_entry,
        ):
            field.configure(state='normal' if scatter else 'disabled')
        self._sync_x_axis_controls()


    def _sync_from_state(self) -> None:
        """Push the state onto every widget, without the widgets reading as a user edit.

        Setting a widget runs its own callback, which would look like a user adjustment and
        mark the freshly loaded graph as edited. The guard suppresses that for the duration.

        Each part of the window puts its own fields back, rather than this method reaching
        into every variable it owns. That way a new field is filled in by the tab that builds
        it, and no field is filled in from two places, which is how a control and the setting
        it shows quietly drift apart.
        """
        self.syncing = True
        try:
            self._sync_graph()
            self._sync_axis()
            self._sync_style()
            self._sync_data()
        finally:
            self.syncing = False

    def _undo(self) -> bool:
        """Undo the latest graph or preview edit and restore the window."""
        if not self.state.undo():
            return False
        self._restore_history()
        return True

    def _redo(self) -> bool:
        """Redo the latest undone graph or preview edit and restore the window."""
        if not self.state.redo():
            return False
        self._restore_history()
        return True

    def _restore_history(self) -> None:
        """Update every visible control after AppState restores an earlier snapshot."""
        self._sync_from_state()
        self._sync_preview_from_state()
        self._on_row_selected(_SYNTHETIC_EVENT)
        self.redraw(mark_dirty=False)
        self.dirty = True

    def _text_widget_focused(self) -> bool:
        """Return whether a text-editing widget owns focus."""
        return self._focused_text_widget() is not None

    def _focused_text_widget(self) -> tk.Misc | None:
        """Return the text-editing widget that owns focus, if there is one."""
        focused = self.root.focus_get()
        if isinstance(focused, (tk.Entry, tk.Text, ttk.Entry, ttk.Combobox, ttk.Spinbox)):
            return focused
        return None

    def _undo_shortcut(self, _event: tk.Event[tk.Misc]) -> str | None:
        """Handle Ctrl+Z unless a text field should receive it."""
        if self._text_widget_focused():
            return None
        self._undo()
        return 'break'

    def _redo_shortcut(self, _event: tk.Event[tk.Misc]) -> str | None:
        """Handle Ctrl+Y or Ctrl+Shift+Z unless a text field should receive it."""
        if self._text_widget_focused():
            return None
        self._redo()
        return 'break'

    def run(self) -> None:
        """Show the window and block until it is closed."""
        self.root.mainloop()


def _startup_choice(parent: tk.Tk, on_pick: Callable[[str | None], None]) -> tk.Toplevel:
    """Show the startup dialog modally, calling ``on_pick`` with the user's choice.

    The dialog is modal (grab) and transient over ``parent``. ``on_pick`` is invoked from a
    button command while the event loop is running, so it can safely destroy the dialog and
    either show the main window or exit the application.

    Args:
        parent: The application root window.
        on_pick: Called with one of ``'bar'``, ``'bar_grouped'``, ``'open_file'``, or
            ``None`` when the user cancels or closes the dialog.

    Returns:
        The dialog ``Toplevel`` widget.

    """
    dialog = tk.Toplevel(parent)
    dialog.title('GraphPad Prism style graph')
    dialog.transient(parent)
    dialog.resizable(False, False)

    ttk.Label(
        dialog,
        text='How would you like to start?',
        padding=(20, 16, 20, 0),
    ).pack()

    buttons = ttk.Frame(dialog, padding=(20, 12, 20, 16))
    buttons.pack()

    def pick(choice: str | None) -> None:
        on_pick(choice)
        dialog.destroy()

    ttk.Button(
        buttons,
        text='Empty bar graph',
        command=lambda: pick('bar'),
        width=22,
    ).pack(pady=3)
    ttk.Button(
        buttons,
        text='Empty bar-grouped graph',
        command=lambda: pick('bar_grouped'),
        width=22,
    ).pack(pady=3)
    ttk.Button(
        buttons,
        text='Open Excel file…',
        command=lambda: pick('open_file'),
        width=22,
    ).pack(pady=3)
    ttk.Button(
        buttons,
        text='Cancel',
        command=lambda: pick(None),
        width=22,
    ).pack(pady=(3, 0))

    dialog.grab_set()
    dialog.deiconify()
    return dialog


def main(argv: Sequence[str] | None = None) -> int:
    """Run the interactive window.

    Args:
        argv: Command line arguments, or ``None`` to read them from the process.

    Returns:
        A process exit code, ``0`` on success.

    """
    args = build_parser().parse_args(argv)
    # When a file is given on the command line, load it straight away without prompting.
    if args.input is not None:
        app = GraphPadApp(output_hint=args.output)
        if not app.load_file(args.input):
            app.root.destroy()
            return 1
        app.root.deiconify()
        app.run()
        return 0

    # No input file: build the window, show the startup dialog, then run the event loop.
    app = GraphPadApp(output_hint=args.output)

    def on_startup_choice(choice: str | None) -> None:
        if choice is None:
            startup_dialog.destroy()
            app.root.destroy()
            return
        if choice == 'open_file':
            chosen = filedialog.askopenfilename(
                parent=app.root,
                title='Open Excel file',
                initialdir=app.last_input_dir,
                filetypes=[('Excel workbooks', '*.xlsx *.xlsm'), ('All files', '*.*')],
            )
            if not chosen:
                startup_dialog.destroy()
                app.root.destroy()
                return
            if not app.load_file(Path(chosen)):
                startup_dialog.destroy()
                app.root.destroy()
                return
        elif choice == 'bar_grouped':
            app._show_empty_sheet(grouped=True)
        else:
            # 'bar': EMPTY_DATASET already defaults to a bar graph.
            app._show_empty_sheet(grouped=False)
        startup_dialog.destroy()
        app.root.deiconify()

    startup_dialog = _startup_choice(app.root, on_startup_choice)
    app.run()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
