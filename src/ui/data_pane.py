"""The graph, the file it is drawn from, and the sheet preview underneath it.

Everything that turns a workbook into a picture lives here: reading the file, deciding
which rows and columns are the measurements, drawing the figure into the window, and
working out which bar or point a click landed on. The data preview is here too, because
it shows the worksheet the graph is read from, with session-only group assignments layered
over the source cells.
"""

from __future__ import annotations

import tkinter as tk
import warnings
import zipfile
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import pandas as pd
from matplotlib.backend_bases import PickEvent
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

from src.app_state import AppState
from src.excel_reader import (
    ExcelLayoutError,
    SheetLayout,
    cell_text,
    detect_layout,
    detect_scatter_layout,
    parse_columns,
    read_dataset,
    read_dataset_from_table,
    read_table,
    read_xy,
)
from src.models import (
    DEFAULT_X_DIRECTION,
    MAX_DECIMALS,
    MIN_DECIMALS,
    SAMPLE_CHARTS,
    X_DIRECTION_LABELS,
    X_DIRECTIONS,
    Dataset,
    Sample,
    XDirection,
    XYSeries,
)
from src.plotting import plot_dataset
from src.sheet_view import Role, SheetView
from src.ui.base import (
    _SYNTHETIC_EVENT,
    NO_FILE,
    _AppBase,
)
from src.ui.fields import (
    INDEX_X,
    first_of,
    label_to,
    optional_number,
    where_word,
    x_position,
    x_text,
)

# The modifiers that make a click add to the selection rather than replace it, matching the
# Ctrl and Shift that the sample list itself uses. The names are matplotlib's own, taken
# from the modifiers carried on the mouse event.
MODIFIER_KEYS = frozenset({'ctrl', 'control', 'shift'})
# A window opened before a file is chosen still needs a dataset, so there is something to
# draw and the panel can be built and tested without a workbook.
EMPTY_DATASET = Dataset(samples=())
# Size of the empty starter sheet offered when the user opens a blank bar or bar-grouped
# graph: one label column plus measured columns, and enough replicate rows to paste into.
EMPTY_SHEET_MEASURED_COLUMNS = 12
EMPTY_SHEET_ROWS = 6
# Default starting height of the data preview below the graph. The user can drag the divider
# to change it, and the grid scrolls inside the preview. The preferred height can be tuned in
# Preferences -> Data and overrides this default.
DEFAULT_SHEET_PANE_HEIGHT = 190


class DataPaneMixin(_AppBase):
    """Reading the workbook, drawing the graph, and the sheet preview it is read from."""

    def _build_canvas(self) -> None:
        """Create the embedded figure canvas and the data preview beneath it.

        The canvas sits in a resize-aware area. Its figure keeps its natural size where it
        fits, shrinks uniformly when the area is smaller, and stays centred as the window
        changes size.

        There is no navigation toolbar. Its home, pan, zoom and save buttons duplicate the
        save buttons in the panel, and panning or zooming a graph that is deliberately held
        at one size fights the rule that fixes the size in the first place.
        """
        self._main_panes = ttk.Panedwindow(self.root, orient=tk.VERTICAL)
        self._main_panes.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)
        self._sheet_pane_sized = False
        self._canvas_area = ttk.Frame(self._main_panes)
        self._main_panes.add(self._canvas_area, weight=1)
        self.canvas = FigureCanvasTkAgg(Figure(), master=self._canvas_area)
        natural_width, natural_height = (float(value) for value in self.canvas.figure.get_size_inches())
        self._natural_figure_size = natural_width, natural_height
        # The pick handler is connected by redraw, because every new figure replaces the
        # canvas callback registry and takes the connection with it.
        self.canvas.get_tk_widget().place(relx=0.5, rely=0.5, anchor=tk.CENTER)
        self._canvas_area.bind('<Configure>', self._on_canvas_resize)
        self._build_sheet_pane(self._main_panes)
        self._main_panes.bind('<Configure>', self._on_main_panes_resize)

    def _on_main_panes_resize(self, event: tk.Event[tk.Misc]) -> None:
        """Set the preview's initial height after the pane layout has been calculated.

        Args:
            event: The resize event for the graph and preview panes.

        """
        if not self._sheet_pane_sized and event.height > self._sheet_pane_height():
            self._main_panes.after_idle(self._set_initial_sheet_pane_height)

    def _sheet_pane_height(self) -> int:
        """Return the configured data preview pane height, falling back to the default.

        The height can be tuned in Preferences -> Data.
        """
        return getattr(self.preferences, 'preview_pane_height', DEFAULT_SHEET_PANE_HEIGHT)

    def _set_initial_sheet_pane_height(self) -> None:
        """Place the divider so the preview starts at its configured height."""
        if self._sheet_pane_sized:
            return
        height = self._main_panes.winfo_height()
        pane_height = self._sheet_pane_height()
        if height > pane_height:
            self._main_panes.sashpos(0, height - pane_height)
            self._sheet_pane_sized = True
    def _size_to_canvas(self, figure: Figure, width: int, height: int) -> None:
        """Centre the figure and shrink it uniformly only when the canvas is too small.

        The natural dimensions are saved separately because a fitted figure's own dimensions
        are smaller. Reusing those reduced dimensions on the next resize would make the
        graph shrink again even when more room became available.

        Args:
            figure: The figure to size.
            width: Available width in pixels.
            height: Available height in pixels.

        """
        if width <= 1 or height <= 1:
            return
        dpi = figure.dpi
        natural_w, natural_h = self._natural_figure_size
        fit = min(width / dpi / natural_w, height / dpi / natural_h, 1.0)
        canvas_width = max(1, round(natural_w * dpi * fit))
        canvas_height = max(1, round(natural_h * dpi * fit))
        self.canvas.get_tk_widget().configure(width=canvas_width, height=canvas_height)
        figure.set_size_inches(canvas_width / dpi, canvas_height / dpi, forward=False)

    def _on_canvas_resize(self, event: tk.Event[tk.Misc]) -> None:
        """Fit and centre the figure when the space around it changes size.

        Args:
            event: The resize event for the area holding the embedded canvas.

        """
        self._size_to_canvas(self.canvas.figure, event.width, event.height)

    def redraw(self, mark_dirty: bool = True) -> None:
        """Rebuild the figure from the current state and show it.

        The figure returns to its natural dimensions before being fitted to the available
        area, so a control change or a later larger window cannot leave it accidentally
        shrunken from an earlier resize.

        ``draw_idle`` coalesces rapid changes, such as dragging the spread slider, into a
        single repaint instead of redrawing on every intermediate value.

        Args:
            mark_dirty: Whether this redraw represents a user adjustment. Redraws that only
                put existing state on screen, such as after loading a file or resetting,
                pass ``False``.

        """
        if mark_dirty and not self.preferences.auto_refresh_preview:
            self.preview_stale = True
            self._mark_dirty()
            self._update_refresh_button()
            return

        figure = plot_dataset(self.state.dataset, self.state.config)
        natural_width, natural_height = (float(value) for value in figure.get_size_inches())
        self._natural_figure_size = natural_width, natural_height
        self._size_to_canvas(figure, self._canvas_area.winfo_width(), self._canvas_area.winfo_height())
        # The canvas has to be told about the new figure, not just the other way round.
        # Assigning ``canvas.figure`` alone leaves ``figure.canvas`` pointing at the figure
        # the canvas was built with, and every artist then looks like it belongs to a
        # different canvas, so matplotlib discards all picking and a click on a bar reaches
        # nothing. ``set_canvas`` is what the canvas constructor itself calls.
        figure.set_canvas(self.canvas)
        self.canvas.figure = figure
        # ``set_canvas`` gives the canvas a fresh callback registry, so the pick handler
        # connected once at build time is gone by now and has to be connected again. Without
        # this the graph would look right and still ignore every click.
        self.canvas.mpl_connect('pick_event', self._on_pick)
        self._connect_annotation_events()
        self._sync_annotation_selection()
        self.canvas.draw_idle()
        self.preview_stale = False
        self._update_refresh_button()
        if mark_dirty:
            self._mark_dirty()
    def _on_pick(self, event: PickEvent) -> None:
        """Select the sample whose bar was clicked.

        A plain click replaces the selection and Ctrl or Shift adds to it, mirroring what
        clicking a row in the sample list does, so the graph and the list behave as one
        control. Selecting a bar also reveals the style panel, which is the quickest way to
        reach the fill, outline and hatch controls for it.

        Nothing is recoloured as a side effect: the colour chooser stays on the swatch and
        the outline button, so a click only ever chooses a sample.

        Clicks are ignored while the navigation toolbar is panning or zooming, because there
        the same press is part of dragging the axes rather than a request to select.

        Args:
            event: The matplotlib pick event.

        """
        if self._toolbar_is_active() or self._annotation_placing:
            return
        name = getattr(self.canvas.figure, 'sample_by_bar', {}).get(id(event.artist))
        if not name:
            return
        index = self.state.index_of(name)
        if index < 0:
            return
        self._select_bar(index, extend=self._has_selection_modifier(event))

    @staticmethod
    def _has_selection_modifier(event: PickEvent) -> bool:
        """Return whether Ctrl or Shift was held during a click.

        The modifiers arrive as a list, so they are intersected rather than combined with
        ``&``, which only works between two sets.

        Args:
            event: The matplotlib pick event.

        Returns:
            ``True`` when the click should extend the selection.

        """
        modifiers = getattr(getattr(event, 'mouseevent', None), 'modifiers', ())
        return bool(MODIFIER_KEYS.intersection(modifiers or ()))
    def _toolbar_is_active(self) -> bool:
        """Return whether the navigation toolbar is panning or zooming.

        The toolbar keeps its state in an enum whose inactive member is still truthy, and that
        enum is private to matplotlib. The underlying text is read instead: it is empty when
        the toolbar is idle and names the mode otherwise, which also covers a plain string.
        """
        toolbar = getattr(self.canvas, 'toolbar', None)
        mode = getattr(toolbar, 'mode', None)
        return bool(getattr(mode, 'value', mode))
    def _select_bar(self, index: int, extend: bool) -> None:
        """Highlight the row for a clicked bar, adding to the selection when asked to.

        Args:
            index: Position of the clicked sample in the current order.
            extend: Whether Ctrl or Shift was held, which keeps the rows already highlighted
                and toggles this one, matching the list's own multi selection.

        """
        if not extend:
            self._select_row(index)
            return
        rows = set(self._selected_indices()) ^ {index}
        self._apply_indices(sorted(rows))
        self.listbox.focus(self._row_id(index))
        self.listbox.see(self._row_id(index))
        self._show_selected_color()
        self._show_selected_style()
    def _build_sheet_pane(self, body: ttk.Panedwindow) -> None:
        """Create the sheet-like preview of the imported data, below the graph.

        Args:
            body: The pane holding the graph and preview.

        """
        box = ttk.Frame(body)
        body.add(box, weight=0)
        ttk.Separator(box, orient=tk.HORIZONTAL).pack(fill=tk.X)

        # Caption bar with label on left, help button on right
        caption_bar = ttk.Frame(box)
        caption_bar.pack(fill=tk.X, padx=4, pady=(3, 0))

        self.sheet_caption = ttk.Label(
            caption_bar,
            text='No file loaded',
            font=('Segoe UI', 8),
            foreground='#666666',
        )
        self.sheet_caption.pack(side=tk.LEFT)

        help_btn = ttk.Button(
            caption_bar,
            text='?',
            width=3,
            command=self._show_help_dialog,
        )
        help_btn.pack(side=tk.RIGHT)
        # Tooltip-like binding
        def _enter(e):
            help_btn.configure(text='?')
        def _leave(e):
            help_btn.configure(text='?')
        help_btn.bind('<Enter>', _enter)
        help_btn.bind('<Leave>', _leave)

        self.sheet = SheetView(
            box,
            self._on_sheet_changed,
            self._on_sheet_cell_edited,
            self._on_column_reordered,
        )
        self.sheet._on_cell_edit_batch = self._on_sheet_cell_edited_batch
        self.sheet.pack(fill=tk.BOTH, expand=True, padx=4, pady=(2, 4))
        self._preview_row_offset = 0
        self._source_table: pd.DataFrame | None = None

    def _show_empty_sheet(self, grouped: bool = False) -> None:
        """Install an empty, editable worksheet so data can be pasted straight in.

        Used by the welcome window for ``'bar'`` and ``'bar_grouped'`` starts, so the
        data pane is not left showing ``No file loaded`` with nothing to paste into.
        The sheet lives only in memory until the user opens a real workbook, which
        replaces it through the normal :meth:`load_file` flow.

        Args:
            grouped: Whether the graph should use grouped (nested) bar layout.

        """
        table = pd.DataFrame(
            [[None] * (EMPTY_SHEET_MEASURED_COLUMNS + 1) for _ in range(EMPTY_SHEET_ROWS)]
        )
        self._source_table = table
        self.sheet.set_table(table)
        self.sheet.set_mode('columns')
        self.sheet.set_assignment({})
        self.sheet.select_all_columns()
        self._preview_row_offset = 0
        self.sheet_caption.configure(
            text='Empty sheet — paste data into the measured columns to plot'
        )
        if grouped:
            self.state.config.grouped_layout = True
        self.redraw(mark_dirty=False)

    def _show_help_dialog(self) -> None:
        """Show the data pane shortcuts help dialog."""
        from src.ui.help_dialog import show_help_dialog
        show_help_dialog(self.root)

    def _sync_sheet_pane(self) -> None:
        """Show the loaded worksheet in the preview and mark what is being plotted.

        Called after the file is read and whenever the chart type changes, so the grid
        always shows the sheet that produced the graph above it. A freshly opened file has
        every column selected, which is exactly what the reader read on its own.
        """
        table = self._current_table()
        self._source_table = table
        self._preview_row_offset = 0
        self.sheet.set_table(table)
        if table is None:
            self._preview_row_offset = 0
            self.sheet_caption.configure(text=NO_FILE)
            return
        self.sheet.set_mode('x_and_y' if self.state.config.chart == 'scatter' else 'columns')
        # A sheet that carries the usual markers is read correctly without any attention, so
        # the preview is seeded with the rows the reader found. A sheet without detectable
        # markers has no role rows to display.
        self._seed_roles(table)
        if self.state.config.chart == 'scatter':
            self.sheet.set_selection(self.sheet.columns, self.state.config.x_row)
            self._describe_scatter_selection()
        else:
            self.sheet.select_all_columns()
            self._describe_column_selection()
        self._sync_group_preview()

    def _sync_preview_from_state(self) -> None:
        """Restore the sheet table, roles and selection represented by the current snapshot."""
        table = self._current_table()
        self._source_table = table
        self.sheet.set_table(table)
        if table is None:
            self._preview_row_offset = 0
            self.sheet_caption.configure(text=NO_FILE)
            return
        scatter = self.state.config.chart == 'scatter'
        self.sheet.set_mode('x_and_y' if scatter else 'columns')
        assignment = {Role(role): columns for role, columns in self.state.preview_assignment}
        self._preview_row_offset = int(not scatter and Role.GROUP not in assignment)
        source_assignment = {
            role: tuple(row - self._preview_row_offset for row in rows) for role, rows in assignment.items()
        }
        if scatter:
            self.sheet.set_selection(self.state.config.x_columns, self.state.config.x_row)
        else:
            columns = self.state.columns
            if columns is None:
                columns = self.sheet.measured_columns()
            self.sheet.set_selection(columns, None)
        display_table, display_assignment, self._preview_row_offset = self._group_preview(table, source_assignment)
        self.sheet.set_table(display_table)
        self.sheet.set_assignment(display_assignment)
        if scatter:
            self._describe_scatter_selection()
        else:
            self._describe_column_selection()

    def _sync_group_preview(self) -> None:
        """Show the current sample groups in a preview-only Group row."""
        if self._source_table is None and self.sheet.table is None:
            return
        if self._source_table is None:
            self._source_table = self._current_table()
        table = self._source_table
        if table is None:
            self._preview_row_offset = 0
            return
        source_assignment = {
            role: tuple(row - self._preview_row_offset for row in rows) for role, rows in self.sheet.assignment.items()
        }
        if self.input_path is not None:
            try:
                detected = detect_layout(table, self.input_path)
            except ExcelLayoutError:
                pass
            else:
                if Role.GROUP not in source_assignment and detected.group_row is not None:
                    source_assignment[Role.GROUP] = (detected.group_row,)
                if Role.CONDITIONS not in source_assignment and detected.condition_row is not None:
                    source_assignment[Role.CONDITIONS] = (detected.condition_row,)
        display_table, display_assignment, self._preview_row_offset = self._group_preview(table, source_assignment)
        self.sheet.set_table(display_table)
        self.sheet.set_assignment(display_assignment)

    def _group_preview(
        self,
        table: pd.DataFrame,
        assignment: dict[Role, tuple[int, ...]],
    ) -> tuple[pd.DataFrame, dict[Role, tuple[int, ...]], int]:
        """Build a display table with the groups the samples currently use.

        Args:
            table: The worksheet table with only its saved preview edits applied.
            assignment: Worksheet roles using source-table row positions.

        Returns:
            The preview table, its display-row assignments, and the inserted-row offset.

        """
        if self.state.config.chart == 'scatter':
            return table, assignment, 0
        if not table.shape[1]:
            return table, assignment, 0

        groups_by_column = self._groups_by_column(table, assignment)
        group_rows = assignment.get(Role.GROUP)
        if group_rows:
            display = table.copy(deep=True)
            for column, group in groups_by_column.items():
                display.iat[group_rows[0], column] = group
            return display, assignment, 0

        row: list[object] = [None] * table.shape[1]
        row[0] = 'Group'
        for column, group in groups_by_column.items():
            row[column] = group
        synthetic = pd.DataFrame([row], columns=table.columns)
        display = pd.concat((synthetic, table), ignore_index=True)
        shifted = {role: tuple(index + 1 for index in rows) for role, rows in assignment.items()}
        return display, shifted, 1

    def _groups_by_column(
        self,
        table: pd.DataFrame,
        assignment: dict[Role, tuple[int, ...]],
    ) -> dict[int, str]:
        """Match current sample groups to their worksheet columns."""
        sample_groups = {sample.name: self.state.group_of(sample.name) for sample in self.state.dataset.samples}
        if not sample_groups:
            return {}

        name_rows = assignment.get(Role.CONDITIONS) or assignment.get(Role.GROUP)
        if name_rows is None and self.input_path is not None:
            try:
                layout = detect_layout(table, self.input_path)
            except ExcelLayoutError:
                layout = None
            if layout is not None:
                name_row = layout.condition_row if layout.condition_row is not None else layout.group_row
                name_rows = None if name_row is None else (name_row,)
        if name_rows:
            row = name_rows[0]
            matched = {
                column: sample_groups[name]
                for column in self.sheet.columns
                if (name := cell_text(table.iat[row, column])) in sample_groups
            }
            if matched:
                return matched

        if len(sample_groups) != len(self.sheet.columns):
            return {}
        return dict(zip(self.sheet.columns, sample_groups.values(), strict=True))
    def _describe_column_selection(self) -> None:
        """Say how many columns of the sheet the bar graph is drawn from."""
        chosen = self.sheet.columns
        total = len(self.sheet.measured_columns())
        self.sheet_caption.configure(
            text=f'{len(chosen)} of {total} columns plotted — click a column number to add or remove it'
        )
    def _describe_scatter_selection(self) -> None:
        """Say which row and columns the scatter plot is taking its values from.

        The numbers are one based because that is how the sheet numbers them, so the caption
        and the preview the user clicks always agree.
        """
        columns = ', '.join(str(column) for column in self.sheet.columns)
        direction = label_to(X_DIRECTIONS, X_DIRECTION_LABELS, self.x_direction_var.get(), DEFAULT_X_DIRECTION)
        # The caption is written in the field's own terms, so a tidy sheet reads as
        # "index" and a GraphPad XY table reads as a row number, which is what was typed.
        position = x_position(self.x_var.get()) if direction == 'column' else None
        x = x_text(position) if position is not None else self.x_var.get().strip()
        if not x or not self.sheet.columns:
            self.sheet_caption.configure(
                text='No x values chosen \u2014 tick the columns to plot and set the x values on the left'
            )
            return
        where = 'index' if direction == 'column' and x == INDEX_X else f'{where_word(direction)} {x}'
        self.sheet_caption.configure(text=f'x values: {where}    y series: columns {columns}')

    def _on_sheet_changed(self) -> None:
        """Re-read the sheet when its plotted columns change in the preview."""
        if self.syncing or self.input_path is None:
            return
        if self.state.config.chart == 'scatter':
            self._apply_scatter_selection()
        else:
            self._apply_column_selection()

    def _on_column_reordered(self, source_column: int, target_column: int) -> None:
        """Reorder one plotted series to the position of another in the graph.

        The sheet holds columns in worksheet order, while the graph draws entries in the
        order of ``config.sample_order`` (bar) or ``config.series_order`` (scatter). Moving
        a plotted column onto another plotted column moves that entry in the drawing order,
        then rebuilds the sample list and redraws the graph so both follow the new order.

        Args:
            source_column: Worksheet column being dragged.
            target_column: Worksheet column it is dropped on.

        """
        if self.syncing or self.input_path is None:
            return
        plotted = list(self.sheet.columns)
        if len(plotted) < 2:
            return
        name_by_column = self._column_to_name_map()
        source_name = name_by_column.get(source_column)
        target_name = name_by_column.get(target_column)
        if source_name is None or target_name is None or source_name == target_name:
            return
        order = self.state.entry_order
        source_pos = order.index(source_name)
        target_pos = order.index(target_name)
        if source_pos == target_pos:
            return
        # Materialise the current colour of every entry as an explicit colour so it
        # travels with the entry when reordered. Palette colours are otherwise computed
        # by position in ``color_of`` and would stick to the position instead of the bar.
        # Explicit colours are unchanged by this. Re-applying the palette clears them so
        # colours are reassigned by position again.
        self.state.materialise_colours()
        step = 1 if target_pos > source_pos else -1
        current = source_pos
        while current != target_pos:
            self.state.move_entries((current,), step)
            current += step
        # Keep the data pane in step with the graph: the plotted columns follow the new
        # drawing order so group, sample name and data points appear at the same position
        # in the sheet as they do in the graph.
        self._sync_sheet_column_order()
        self._refresh_list()
        self.redraw()

    def _column_to_name_map(self) -> dict[int, str]:
        """Return a mapping of each plotted worksheet column to the entry it belongs to.

        Columns are read into samples (bar) or series (scatter) in worksheet order, so a
        column's position among the plotted columns identifies its entry. A scatter series
        owns one or more adjacent plotted columns, so every column of a series maps to that
        series' name.
        """
        # The column-to-name mapping must be built in worksheet order so that it stays
        # correct no matter what order the sheet's columns are currently drawn in.
        plotted = sorted(self.sheet.columns)
        mapping: dict[int, str] = {}
        if self.state.config.chart == 'scatter':
            # A scatter series owns one or more adjacent plotted columns, so map every
            # plotted column to the series it belongs to. This only works when the columns
            # divide evenly among the series; otherwise the mapping is ambiguous.
            entries: tuple[XYSeries, ...] = self.state.dataset.series
            if not entries or len(plotted) % len(entries) != 0:
                return mapping
            chunk = len(plotted) // len(entries)
            for series_index, entry in enumerate(entries):
                base = series_index * chunk
                for offset in range(chunk):
                    mapping[plotted[base + offset]] = entry.name
        else:
            for column, sample in zip(plotted, self.state.dataset.samples, strict=True):
                mapping[column] = sample.name
        return mapping

    def _sync_sheet_column_order(self) -> None:
        """Order the sheet's plotted columns to match the graph's drawing order.

        After a drag reorder (or a column toggled back in) the sheet preview shows the
        plotted columns in the same left-to-right order as the bars or points in the graph,
        so group, sample name and data points stay in step across the two views.
        """
        if self.syncing or self.input_path is None:
            return
        visible = self.state.visible_order
        mapping = self._column_to_name_map()
        column_by_name = {name: column for column, name in mapping.items()}
        self.sheet.columns = tuple(column_by_name[name] for name in visible if name in column_by_name)
        # Repaint the preview so the reordered columns (group, names, values) are
        # visible in the data pane, matching the new bar order on the graph.
        self.sheet._draw()

    def _on_sheet_cell_edited(self, row: int, column: int, text: str) -> None:
        """Apply a sample rename or group assignment to the in-memory worksheet and graph."""
        if self.syncing:
            return
        source_row = row - self._preview_row_offset
        table = self._source_table if self._source_table is not None else self.sheet.table
        if table is None:
            return
        if not 0 <= source_row < len(table.index):
            return

        previous_edits = {
            (edit_row, edit_column): value for edit_row, edit_column, value in self.state.preview_edits
        }
        edits = dict(previous_edits)
        edits[(source_row, column)] = text
        candidate = table.copy(deep=True)
        candidate.iat[source_row, column] = text

        if self.state.config.chart == 'scatter':
            previous_series_row = self.series_var.get()
            self.syncing = True
            try:
                self.series_var.set(str(row + 1))
            finally:
                self.syncing = False
            self.state.set_preview_edits(edits)
            if not self._update_xy_from_table(candidate):
                self.state.set_preview_edits(previous_edits)
                self.syncing = True
                try:
                    self.series_var.set(previous_series_row)
                finally:
                    self.syncing = False
                return
            self.sheet.set_table(candidate)
            return

        layout = self._layout_from_roles(candidate)
        if layout is None:
            messagebox.showerror(
                'Cannot rename this row',
                'There must be at least one measurement row below the assigned name rows.',
                parent=self.root,
            )
            return
        try:
            dataset = read_dataset_from_table(
                candidate, self.input_path or Path('<empty sheet>'), layout, self.sheet.columns
            )
        except (ExcelLayoutError, ValueError) as error:
            messagebox.showerror('Cannot read the edited sheet', str(error), parent=self.root)
            return
        if not dataset.samples:
            messagebox.showerror(
                'Cannot rename this row',
                'The selected columns do not contain any measurements.',
                parent=self.root,
            )
            return

        self.state.set_preview_edits(edits)
        if len(self.state.dataset.samples) == len(dataset.samples):
            renamed = {
                previous.name: current.name
                for previous, current in zip(self.state.dataset.samples, dataset.samples, strict=True)
            }
            self.state.config.sample_order = tuple(
                renamed.get(name, name) for name in self.state.config.sample_order
            )
        self.state.replace_dataset(dataset)
        self.state.set_columns(self.sheet.columns)
        if row == self.sheet.role_row(Role.GROUP):
            for sample, sample_column in zip(self.state.dataset.samples, self.sheet.columns, strict=True):
                if sample_column == column:
                    self.state.set_group(sample.name, sample.group)
                elif sample_column > column and not cell_text(candidate.iat[source_row, sample_column]):
                    self.state.split_sample(sample.name)
        if self._source_table is None:
            self.sheet.set_table(candidate)
        else:
            self._source_table = candidate
            self._sync_group_preview()
        self._refresh_list()
        self._refresh_groups()
        self._on_row_selected(_SYNTHETIC_EVENT)
        self._describe_column_selection()
        self.redraw()

    def _on_sheet_cell_edited_batch(self, edits: list[tuple[int, int, str]]) -> None:
        """Apply multiple cell edits at once, then rebuild dataset and redraw once."""
        if self.syncing:
            return
        table = self._source_table if self._source_table is not None else self.sheet.table
        if table is None:
            return

        # Apply all edits to source table
        previous_edits = {
            (edit_row, edit_column): value for edit_row, edit_column, value in self.state.preview_edits
        }
        edits_dict = dict(previous_edits)
        candidate = table.copy(deep=True)

        for row, col, text in edits:
            source_row = row - self._preview_row_offset
            if 0 <= source_row < len(candidate.index) and 0 <= col < candidate.shape[1]:
                candidate.iat[source_row, col] = text
                edits_dict[(source_row, col)] = text

        # Rebuild dataset from modified table
        if self.state.config.chart == 'scatter':
            self.state.set_preview_edits(edits_dict)
            if not self._update_xy_from_table(candidate):
                self.state.set_preview_edits(previous_edits)
                return
            self.sheet.set_table(candidate)
        else:
            layout = self._layout_from_roles(candidate)
            if layout is None:
                return
            try:
                dataset = read_dataset_from_table(
                    candidate, self.input_path or Path('<empty sheet>'), layout, self.sheet.columns
                )
            except (ExcelLayoutError, ValueError):
                return
            if not dataset.samples:
                return

            self.state.set_preview_edits(edits_dict)
            if len(self.state.dataset.samples) == len(dataset.samples):
                renamed = {
                    previous.name: current.name
                    for previous, current in zip(self.state.dataset.samples, dataset.samples, strict=True)
                }
                self.state.config.sample_order = tuple(
                    renamed.get(name, name) for name in self.state.config.sample_order
                )
            self.state.replace_dataset(dataset)
            self.state.set_columns(self.sheet.columns)
            self._source_table = candidate
            self._sync_group_preview()
            self._refresh_list()
            self._refresh_groups()

        self._on_row_selected(_SYNTHETIC_EVENT)
        if self.state.config.chart != 'scatter':
            self._describe_column_selection()
        else:
            self._describe_scatter_selection()
        self.redraw()
        self.state.record_edit()

    def _update_xy(self, _event: object = None) -> None:
        """Re-read the current worksheet as a scatter plot."""
        self._update_xy_from_table(self._current_table())

    def _update_xy_from_table(self, table: pd.DataFrame | None) -> bool:
        """Re-read the sheet as a scatter plot using the rows and columns that were named.

        A choice that cannot be read is reported and the previous graph is kept, rather than
        replacing a working graph with a broken one.
        """
        if self.syncing or self.state.config.chart != 'scatter':
            return False
        if table is None:
            return False
        direction = label_to(X_DIRECTIONS, X_DIRECTION_LABELS, self.x_direction_var.get(), DEFAULT_X_DIRECTION)
        # A row is addressed by its number and a column by its heading, so the field is
        # read the way the chosen direction means it rather than as a number either way.
        # The local is named apart from the helper of the same name, so that reading the
        # field here is not read as calling the local.
        x_at: int | None
        if direction == 'row':
            rows = parse_columns(self.x_var.get())
            x_at = rows[0] - 1 if len(rows) == 1 else None
        else:
            x_at = x_position(self.x_var.get())
        # The y values are the columns ticked in the preview rather than a list typed on the
        # panel, so there is only ever one answer to which series are plotted. An empty grid
        # selection means nothing is ticked, which the reader already reports on.
        y = list(self.sheet.columns)
        if x_at is None:
            return False
        series_row = first_of(parse_columns(self.series_var.get()))
        scatter_layout = detect_scatter_layout(table)
        grouped_layout = (
            scatter_layout
            if scatter_layout is not None
            and scatter_layout.series_columns
            and scatter_layout.x_direction == direction
            and scatter_layout.x_index == x_at
            else None
        )
        try:
            series, x_label = read_xy(
                table,
                x_row=x_at if direction == 'row' else None,
                x_column=x_at if direction == 'column' else None,
                y_columns=tuple(y),
                series_row=None if series_row is None else series_row - 1,
                first_data_row=(
                    grouped_layout.first_data_row
                    if grouped_layout is not None
                    else self._first_xy_row(table, direction, x_at, series_row)
                ),
                path=self.input_path,
                series_columns=None if grouped_layout is None else grouped_layout.series_columns,
                series_names=None if grouped_layout is None else grouped_layout.series_names,
                x_label_row=None if grouped_layout is None else grouped_layout.x_label_row,
            )
        except (OSError, zipfile.BadZipFile, ExcelLayoutError, ValueError) as error:
            messagebox.showerror('Cannot read the sheet', str(error), parent=self.root)
            return False
        if not series:
            messagebox.showerror(
                'Cannot read the sheet', 'None of the named columns held any points.', parent=self.root
            )
            return False
        self.state.dataset = replace(self.state.dataset, series=series, x_label=x_label)
        self.state.config.x_row = x_at if direction == 'row' else None
        self.state.config.x_column = x_at if direction == 'column' else None
        self.state.config.x_direction = direction
        self.state.config.x_columns = tuple(y)
        self.state.config.series_row = None if series_row is None else series_row - 1
        self.state.config.connect_points = self.connect_var.get()
        # The preview is brought into step whether the choice came from its grid or from
        # the fields, so the two controls can never show different rows and columns.
        self.sheet.set_selection(self.state.config.x_columns, self.state.config.x_row)
        self._describe_scatter_selection()
        self.redraw()
        return True

    @staticmethod
    def _first_xy_row(
        table: pd.DataFrame,
        direction: XDirection,
        x_index: int,
        series_row: int | None,
    ) -> int:
        """Return the first sheet row a scatter point may come from.

        The first row is a heading, and whichever of the x row and the series names row
        comes further down is also read as names rather than as data, so points start
        below both of them.

        Args:
            table: The trimmed worksheet table.
            direction: Whether the x values run down a column or across a row.
            x_index: Worksheet position of the x values, zero based.
            series_row: Worksheet row naming each series, one based, or ``None``.

        Returns:
            The first row a point may be read from.

        """
        named = [row - 1 for row in (series_row,) if row is not None]
        if direction == 'row':
            named.append(x_index)
        return max(named, default=0) + 1
    def _apply_column_selection(self) -> None:
        """Rebuild the bar graph from only the columns left selected in the preview.

        The sheet is re-read rather than the parsed samples being filtered, because a
        column that was left out must not influence the names, groups or counts of the ones
        that stayed. A read that fails leaves the previous graph and the previous selection
        in place, so a column can always be ticked back in.
        """
        table = self._current_table()
        if table is None or self.input_path is None:
            return
        columns = self.sheet.columns
        layout = self._layout_from_roles(table)
        if layout is None:
            return
        try:
            dataset = read_dataset_from_table(table, self.input_path, layout, columns=columns)
        except (OSError, zipfile.BadZipFile, ExcelLayoutError, ValueError) as error:
            messagebox.showerror('Cannot read the sheet', f'{self.input_path.name}\n\n{error}', parent=self.root)
            self.sheet.select_all_columns()
            return
        if not dataset.samples:
            messagebox.showerror(
                'Cannot read the sheet',
                'None of the selected columns held any measurements.',
                parent=self.root,
            )
            self.sheet.select_all_columns()
            return
        self.state.replace_dataset(dataset)
        self.state.set_columns(columns)
        self._source_table = table
        # Keep the data pane column order in step with the graph's drawing order so a
        # column toggled back in does not reappear at the end of the sheet.
        self._sync_sheet_column_order()
        self._sync_group_preview()
        self._refresh_list()
        self._refresh_groups()
        self._on_row_selected(_SYNTHETIC_EVENT)
        self._describe_column_selection()
        self.redraw()
        # self.state.record_edit()
    def _apply_scatter_selection(self) -> None:
        """Rebuild the scatter plot from the selected columns and existing chart fields."""
        if not self.sheet.columns:
            # Nothing is chosen yet, so there is no graph to draw. The caption already says
            # what to click, and the graph is left as it is rather than being emptied.
            self._describe_scatter_selection()
            return
        self._update_xy()
        self._describe_scatter_selection()
        # self.state.record_edit()
    def _layout_from_roles(self, table: pd.DataFrame) -> SheetLayout | None:
        """Build the rows to read the sheet by from its detected roles.

        The first measurement row is not a role of its own: it is everything below the last
        row that carries a name, so a sheet with no group row can still be read once the user
        has said where the sample names are.

        Args:
            table: The trimmed worksheet table, used to check the rows fall inside the sheet.

        Returns:
            The rows to read, or ``None`` when the sheet is too short for what was chosen.

        """
        named = [self._source_role_row(Role.GROUP), self._source_role_row(Role.CONDITIONS)]
        first = max((row for row in named if row is not None), default=-1) + 1
        if not 0 <= first < len(table.index):
            return None
        return SheetLayout(
            group_row=self._source_role_row(Role.GROUP),
            condition_row=self._source_role_row(Role.CONDITIONS),
            first_data_row=first,
        )

    def _source_role_row(self, role: Role) -> int | None:
        """Return a role's row in the worksheet rather than the displayed preview."""
        row = self.sheet.role_row(role)
        return None if row is None else row - self._preview_row_offset
    def _seed_roles(self, table: pd.DataFrame) -> None:
        """Show the roles the reader worked out for itself, so the preview starts correct.

        A sheet with the usual markers needs no attention, so the roles it implies are shown
        in the preview. A sheet without detectable markers has no inferred roles.

        Args:
            table: The trimmed worksheet table.

        """
        if self.input_path is None:
            self.sheet.set_assignment({})
            self.sheet.select_all_columns()
            return
        try:
            layout = detect_layout(table, self.input_path)
        except ExcelLayoutError:
            self.sheet.set_assignment({})
            self.sheet.select_all_columns()
            return
        assignment: dict[Role, tuple[int, ...]] = {}
        if layout.group_row is not None:
            assignment[Role.GROUP] = (layout.group_row,)
        if layout.condition_row is not None:
            assignment[Role.CONDITIONS] = (layout.condition_row,)
        assignment[Role.Y_VALUES] = self.sheet.measured_columns()
        self.sheet.set_assignment(assignment)
        self.sheet.set_selection(self.sheet.measured_columns(), None)
    def _seed_scatter_fields(self) -> None:
        """Fill the scatter fields from a recognized XY worksheet layout."""
        table = self._current_table()
        found = None if table is None else detect_scatter_layout(table)
        if found is None:
            self.syncing = True
            try:
                self.x_var.set('')
                self.series_var.set('')
            finally:
                self.syncing = False
            self.sheet.set_selection((), None)
            self._describe_scatter_selection()
            return
        self.syncing = True
        try:
            self.x_direction_var.set(X_DIRECTION_LABELS[found.x_direction])
            self.x_var.set(str(found.x_index + 1) if found.x_direction == 'row' else x_text(found.x_index))
            self.series_var.set('' if found.series_row is None else str(found.series_row + 1))
            # The y values are read from the preview rather than from a field, so the
            # detected columns are ticked in the grid instead of being written anywhere.
            self.sheet.set_selection(found.y_columns, None)
        finally:
            self.syncing = False
        self._update_xy()
    def _current_table(self) -> pd.DataFrame | None:
        """Return the trimmed worksheet table, or ``None`` when it cannot be read."""
        if self.input_path is None:
            return None
        try:
            table = read_table(self.input_path)
        except (OSError, zipfile.BadZipFile, ValueError):
            return None
        for row, column, text in self.state.preview_edits:
            if 0 <= row < len(table.index) and 0 <= column < table.shape[1]:
                table.iat[row, column] = text
        return table
    def load_file(self, path: Path) -> bool:
        """Read a workbook and show it, keeping the current data if the read fails.

        The state is only replaced once the file has been read successfully, so a broken
        file never leaves the window showing a graph that no longer matches the sheet. A
        sheet whose rows the reader cannot work out is still opened, because the preview
        below the graph is where those rows are chosen by hand.

        Args:
            path: Workbook to load.

        Returns:
            ``True`` when the file was loaded, ``False`` when it could not be read at all.

        """
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            try:
                table = read_table(path)
            except (OSError, zipfile.BadZipFile, ValueError) as error:
                messagebox.showerror('Cannot open file', f'{path.name}\n\n{error}', parent=self.root)
                return False

        scatter_layout = detect_scatter_layout(table)
        layout = None if scatter_layout is not None else self._remembered_layout.get(path.name)
        if layout is None and scatter_layout is None:
            try:
                layout = detect_layout(table, path)
            except ExcelLayoutError:
                # The usual markers are missing, so the sheet opens empty while remaining
                # available in the preview.
                layout = None
        try:
            dataset = read_dataset(path, layout) if layout is not None else EMPTY_DATASET
        except (OSError, zipfile.BadZipFile, ExcelLayoutError, ValueError) as error:
            messagebox.showerror('Cannot open file', f'{path.name}\n\n{error}', parent=self.root)
            return False

        self.state = AppState(dataset, preferences=self.preferences)
        self.available_chart_kinds = ('scatter',) if scatter_layout is not None else SAMPLE_CHARTS
        if scatter_layout is not None:
            self.state.config.chart = 'scatter'
        self.state.set_columns(None)
        self.input_path = path
        self._remember_directory('input', path.parent)
        self.dirty = False
        self.file_var.set(self._file_label())
        self._sync_from_state()
        self.redraw(mark_dirty=False)
        self._select_row(0) if self.state.dataset.samples else None
        self.root.title(f'{path.name} — GraphPad Prism style graph')
        # The preview reads the file again, so it is filled last and only once the sheet is
        # known to be readable.
        self._sync_sheet_pane()
        self.state.set_preview_assignment(
            {role.value: columns for role, columns in self.sheet.assignment.items()}
        )
        if scatter_layout is not None:
            self._seed_scatter_fields()
            self._refresh_list()
            self._sync_secondary_y_assignments()
            self._sync_secondary_y_axis_availability()
            self._refresh_groups()
            self._on_row_selected(_SYNTHETIC_EVENT)
            self.dirty = False
        self.state.clear_history()
        self._warn_about(caught)
        return True
    def _open_file(self) -> None:
        """Ask for a workbook and load it, confirming first if there are unsaved changes."""
        if self.preferences.show_confirmations and self.dirty and not messagebox.askyesno(
            'Discard changes?',
            'The graph has unsaved adjustments. Open another file anyway?',
            parent=self.root,
        ):
            return
        initial_dir = (
            self.last_input_dir
            if self.preferences.remember_last_directories
            else self.preferences.default_input_dir or '.'
        )
        chosen = filedialog.askopenfilename(
            parent=self.root,
            title='Open Excel file',
            initialdir=initial_dir,
            filetypes=[('Excel workbooks', '*.xlsx *.xlsm'), ('All files', '*.*')],
        )
        if chosen:
            self.load_file(Path(chosen))
    def _warn_about(self, caught: Sequence[warnings.WarningMessage]) -> None:
        """Show any repair notices the reader produced while loading a file.

        Args:
            caught: The warnings recorded during the read.

        """
        notes = [f'• {entry.message}' for entry in caught]
        if notes:
            messagebox.showwarning('File loaded with warnings', '\n'.join(notes), parent=self.root)
    def _sync_data(self) -> None:
        """Sync preview precision even while its former tab is absent from the panel."""
        if not hasattr(self, 'decimals_var'):
            self.decimals_var = tk.StringVar(self.root)
        chosen = self.state.config.preview_decimals
        self.decimals_var.set('' if chosen is None else str(chosen))
        self.sheet.set_decimals(chosen)

    def _update_preview_decimals(self, _event: object = None) -> None:
        """Round what the data preview prints, or show the sheet exactly when empty.

        The field is corrected to the number actually applied, so a value outside the
        allowed range cannot leave the preview rounding to something the field does not
        say. Only the grid is redrawn: no value the reader produced has changed.

        Args:
            _event: Unused; the field applies the rounding itself.

        """
        if self.syncing:
            return
        text = self.decimals_var.get().strip()
        if not text:
            chosen: int | None = None
        else:
            number = optional_number(text)
            if number is None or number != int(number):
                return
            chosen = max(MIN_DECIMALS, min(int(number), MAX_DECIMALS))
            self.decimals_var.set(str(chosen))
        self.state.config.preview_decimals = chosen
        self.sheet.set_decimals(chosen)
        self.state.set_preview_assignment(
            {role.value: columns for role, columns in self.sheet.assignment.items()}
        )
        self.state.record_edit()
