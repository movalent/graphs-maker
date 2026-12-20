"""A spreadsheet style preview of the imported worksheet, shown under the graph.

The pane is deliberately a plain grid of the raw cells rather than a table of parsed
samples, because the whole point is to let the user see the sheet itself and click a
column heading to leave that column out of the graph. A Treeview is not used because it
cannot hold a per column highlight down a whole column of rows without rebuilding every
row, and rebuilding on each click is what makes a large sheet feel slow.
"""

from __future__ import annotations

import math
import tkinter as tk
from collections.abc import Callable, Sequence
from enum import StrEnum
from statistics import fmean, median, stdev
from tkinter import ttk
from typing import Literal

import pandas as pd

from src.excel_reader import cell_number, cell_text
from src.models import DEFAULT_DECIMALS

# Which kind of sheet is shown. The mode also decides which summary rows are useful.
SheetMode = Literal['columns', 'x_and_y']


class Role(StrEnum):
    """What a chosen part of the sheet is used for.

    A row or a column carries one role at a time, which is why the roles are exclusive: the
    same cells cannot be both the group names and the sample names.
    """

    GROUP = 'Group'
    CONDITIONS = 'Conditions'
    Y_VALUES = 'Y values'


CELL_WIDTH = 92
CELL_HEIGHT = 20
# How far the pointer must travel from a column-heading press before a short toggle
# becomes a long-press reorder drag. Keeps a plain click from starting a drag accidentally.
COLUMN_DRAG_THRESHOLD = 8
# Width of the strip down the left edge, and of the row number at the head of it. The
# strip carries the description that used to be a column of its own, so it has to be wide
# enough for a row label such as ``Conc.1, ng/uL`` to be read without being cut short. The
# row number stays because the scatter controls address rows by number, and the caption
# names them the same way.
ROW_HEADER_WIDTH = 150
ROW_NUMBER_WIDTH = 26
COLUMN_HEADER_HEIGHT = 22
# Enough rows to recognise the shape of a sheet. A worksheet can hold tens of thousands of
# rows and drawing them all would make every scroll stutter, so the preview shows the top
# of the sheet and says how much more there is.
MAX_PREVIEW_ROWS = 200
# Longest description shown in the index strip. The strip is narrower than a full cell, so
# row labels are cut a little earlier than cell values are.
INDEX_TEXT_LIMIT = 20

# Colours of the grid, kept close to the Windows theme so the pane matches the rest of
# the window rather than inventing a shade of its own.
GRID_FACE = '#ffffff'
GRID_LINE = '#d0d0d0'
HEADER_FACE = '#f0f0f0'
HEADER_SELECTED_FACE = '#cfe2ff'
HEADER_SELECTED_LINE = '#7aa7e8'
ROW_SELECTED_FACE = '#ffe9b3'
ROW_SELECTED_LINE = '#d9ad3c'
HEADER_TEXT = '#202020'
# Visual feedback while a column heading is being dragged to reorder the series.
DRAG_SOURCE_OUTLINE = '#10305c'   # strong blue border around the column being dragged
DROP_LINE_COLOR = '#007acc'       # vertical drop line showing where it will land
HEADER_SELECTED_TEXT = '#10305c'
CELL_TEXT = '#303030'
# The worksheet column holding the row descriptions, shown down the left index rather than
# as a column of the grid, so that every numbered column of the grid is a measurement. It
# is still position 0 of the table, so every index elsewhere stays as it was.
LABEL_COLUMN = 0
# Held as module constants because the canvas stubs type a font as a tuple, and a tuple
# built inline infers as a fixed length that the overload does not accept.
CELL_FONT: tuple[str, int] = ('Segoe UI', 8)
HEADER_FONT: tuple[str, int, str] = ('Segoe UI', 8, 'bold')


def _rounded(value: object, decimals: int | None) -> str | None:
    """Return a number as fixed width text, or ``None`` when it is not a number.

    The trailing zeros are kept on purpose. A column read at two decimal places shows the
    same width for every row, so the digits line up down the pane and a value that happens
    to be a whole number is visibly a rounded one rather than a shorter entry.

    A number typed into the sheet as text is rounded as well, because the reader already
    reads it as that number and the graph is already drawn from it. Leaving it at the
    sheet's own precision would show one value in a column behind the others, which reads
    as a fault in the preview rather than as the typing it really was.

    A number too small for the chosen precision has nothing to show, and a value that
    rounds to zero from below would otherwise print as ``-0.00``, which reads as a fault in
    the sheet rather than as a rounded number.

    Args:
        value: Raw cell value taken from the worksheet.
        decimals: Decimal places to show, or ``None`` to leave the value alone.

    Returns:
        The formatted number, or ``None`` when the cell is not numeric or is blank.

    """
    if decimals is None:
        return None
    number = cell_number(value)
    if number is None or math.isnan(number) or math.isinf(number):
        return None
    text = f'{number:.{decimals}f}'
    return text[1:] if text.startswith('-') and float(text) == 0.0 else text


def _short(value: object, limit: int = 14, decimals: int | None = DEFAULT_DECIMALS) -> str:
    """Return the text of a cell, shortened to fit the grid without wrapping.

    Args:
        value: Raw cell value taken from the worksheet.
        limit: Longest string to show before it is cut short.
        decimals: Decimal places a number is rounded to, or ``None`` to show it exactly.

    Returns:
        The cell as text, with an ellipsis when it had to be shortened.

    """
    text = _rounded(value, decimals)
    if text is None:
        text = cell_text(value)
    return text if len(text) <= limit else f'{text[: limit - 1]}…'



class SheetView(ttk.Frame):
    """The imported worksheet drawn as a clickable grid, used to choose what is plotted.

    The grid is drawn on one canvas rather than built from widgets, so a sheet of a few
    thousand cells costs a few thousand canvas items instead of a few thousand widgets. A
    widget per cell would take seconds to create, and every change of highlight would mean
    rebuilding all of them.

    Clicking a column heading toggles that column in and out of the graph. Role state is
    supplied by worksheet detection or the chart fields rather than assigned in the preview.

    Attributes:
        canvas: The canvas the grid is drawn on.
        table: The worksheet being previewed, or ``None`` when no file is loaded.
        columns: Worksheet columns currently included in the graph, zero based and counting
            the label column.
        x_row: Worksheet row holding the scatter x values, or ``None`` when unset.

    """

    def __init__(
        self,
        master: tk.Misc,
        on_change: Callable[[], None] | None = None,
        on_cell_edit: Callable[[int, int, str], None] | None = None,
        on_column_reordered: Callable[[int, int], None] | None = None,
    ) -> None:
        """Build the empty grid.

        Args:
            master: The widget the pane is packed into.
            on_change: Called whenever the user picks different columns or a different x
                row, so the window can re-read the sheet and redraw the graph.
            on_cell_edit: Called with the worksheet row, column, and new text when a name
                cell is committed.
            on_column_reordered: Called with the worksheet column being dragged and the
                worksheet column it is dropped on, when the user reorders a plotted column
                with a long press on its heading.

        """
        super().__init__(master)
        self._on_change = on_change
        self._on_cell_edit = on_cell_edit
        self._on_column_reordered = on_column_reordered
        self.table: pd.DataFrame | None = None
        self.columns: tuple[int, ...] = ()
        self.x_row: int | None = None
        self._mode: SheetMode = 'columns'
        self._syncing = False
        self._decimals: int | None = DEFAULT_DECIMALS
        # Roles inferred from the sheet, as zero based positions. The group, conditions and
        # x roles each hold one cell, while the y role holds every measured column.
        self.assignment: dict[Role, tuple[int, ...]] = {}
        # Drag state for reordering plotted columns by heading. A press on a heading
        # records the origin; a short release toggles the column, while a move beyond the
        # threshold starts a reorder drag that ends by reporting source and target columns.
        self._drag_origin_column: int | None = None
        self._drag_origin_x: float = 0.0
        self._dragging_column: bool = False
        self._drag_target_column: int | None = None

        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0, background=GRID_FACE)
        self._vertical = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.canvas.yview)
        self._horizontal = ttk.Scrollbar(self, orient=tk.HORIZONTAL, command=self.canvas.xview)
        self.canvas.configure(xscrollcommand=self._on_x_scroll, yscrollcommand=self._on_y_scroll)
        # The grid is laid out with grid rather than pack, because the scrollbars have to
        # sit in the corner the cells do not reach. A packed canvas expands underneath
        # them, and being drawn last they would cover the last row and column.
        self.canvas.grid(row=0, column=0, sticky='nsew')
        self._vertical.grid(row=0, column=1, sticky='ns')
        self._horizontal.grid(row=1, column=0, sticky='ew')
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        self.canvas.bind('<Configure>', lambda _e: self._draw())
        self.canvas.bind('<Button-1>', self._on_click)
        self.canvas.bind('<B1-Motion>', self._on_drag)
        self.canvas.bind('<ButtonRelease-1>', self._on_release)
        self.canvas.bind('<Double-Button-1>', self._on_double_click)
        self.canvas.bind('<Motion>', self._on_motion)
        self.canvas.bind('<Control-v>', self._on_paste)
        self.canvas.bind('<Command-v>', self._on_paste)  # Mac
        self.canvas.bind('<Control-c>', self._on_copy)
        self.canvas.bind('<Command-c>', self._on_copy)  # Mac
        self.canvas.bind('<KeyPress>', self._on_key_press)
        self.canvas.bind('<Control-a>', self._on_select_all)
        self.canvas.bind('<Command-a>', self._on_select_all)  # Mac
        self.canvas.bind('<Escape>', self._on_escape)

        self._active_editor: tk.Entry | None = None
        self._edit_row: int | None = None
        self._edit_col: int | None = None
        self._original_value: str = ""
        self._canvas_edit_binding: str | None = None
        # Track the last clicked cell for paste targeting
        self._selection_start: tuple[int, int] | None = None
        # Multi-cell selection support
        self._selection_end: tuple[int, int] | None = None
        self._selecting: bool = False
        # Optional batch edit callback for multi-cell paste
        self._on_cell_edit_batch: Callable[[list[tuple[int, int, str]]], None] | None = None
        self._draw()

    def set_table(self, table: pd.DataFrame | None) -> None:
        """Show a worksheet, or clear the grid when there is none.

        Args:
            table: The trimmed worksheet table, or ``None`` when no file is loaded.

        """
        if self._active_editor is not None:
            self._cleanup_editor()
        self.table = table
        self._draw()

    def set_mode(self, mode: SheetMode) -> None:
        """Say what a click in the grid means for the graph being drawn.

        Args:
            mode: ``'columns'`` for a bar graph, or ``'x_and_y'`` for a scatter plot.

        """
        self._mode = mode
        self._draw()

    def set_selection(self, columns: Sequence[int], x_row: int | None) -> None:
        """Show a selection without reporting it as a user change.

        The window sets the selection whenever it re-reads the sheet, and a read that
        dropped a column has to be reflected here without that being mistaken for a click
        and triggering another read. The column order is preserved: the first column in
        ``columns`` is the leftmost one in the preview, which lets the data pane follow
        the graph's drawing order.

        Args:
            columns: Worksheet columns included in the graph, zero based.
            x_row: Worksheet row holding the x values, or ``None``.

        """
        self._syncing = True
        try:
            self.columns = tuple(dict.fromkeys(columns))
            self.x_row = x_row
        finally:
            self._syncing = False
        self._draw()

    def set_decimals(self, decimals: int | None) -> None:
        """Round the values the grid shows, or show them exactly when given ``None``.

        The rounding is a reading convenience and stops here: the sheet, the samples and
        the graph keep the values the reader gave them, so nothing downstream can be
        changed by what the preview happens to print.

        Args:
            decimals: Decimal places to show, or ``None`` to show the sheet as it is.

        """
        if decimals == self._decimals:
            return
        self._decimals = decimals
        self._draw()

    def measured_columns(self) -> tuple[int, ...]:
        """Return the worksheet columns that hold measurements, zero based.

        The first column holds the row descriptions, which are drawn down the left index
        instead of the grid, so it is never offered as something to plot.

        Returns:
            One index per measured column, empty when no file is loaded.

        """
        return () if self.table is None else tuple(range(LABEL_COLUMN + 1, self.table.shape[1]))

    def _display_columns(self) -> tuple[int, ...]:
        """Return the measured columns in drawing order.

        Chosen columns (those in :attr:`columns`) come first, in graph order, followed by
        unchosen columns in worksheet order. This is what lets the data pane show the same
        column order as the graph while still offering every measured column to click on.
        """
        chosen = list(self.columns)
        chosen_set = set(chosen)
        unchosen = [column for column in self.measured_columns() if column not in chosen_set]
        return tuple(chosen + unchosen)

    def select_all_columns(self) -> None:
        """Show every measured column as included in the graph.

        This only updates the preview. Re-reading the sheet is left to the caller, because
        most callers are showing a selection the window has just applied, and re-reading on
        top of that would report a change the user never made.

        """
        if self.table is not None:
            self.set_selection(self.measured_columns(), None)

    # -- drawing ---------------------------------------------------------------------

    def _draw(self) -> None:
        """Paint the grid from the current table and selection."""
        self.canvas.delete('all')
        if self.table is None or self.table.empty:
            self.canvas.configure(scrollregion=(0, 0, 0, 0))
            return
        rows = min(len(self.table.index), MAX_PREVIEW_ROWS)
        columns = self.table.shape[1]
        for row in range(rows):
            self._draw_row(row, columns)
        self._draw_headers(rows, columns)
        summary_rows = self._summary_rows()
        display_rows: tuple[tuple[str, tuple[str, ...]], ...] = ()
        if summary_rows:
            self._draw_empty_row(rows, columns)
            display_rows = (
                ('Min', tuple(self._format_summary_value(value) for value in summary_rows['Min'])),
                (
                    'Mean/Median',
                    tuple(
                        f'{self._format_summary_value(mean)} / {self._format_summary_value(median_value)}'
                        if mean is not None and median_value is not None
                        else ''
                        for mean, median_value in zip(summary_rows['Mean'], summary_rows['Median'], strict=True)
                    ),
                ),
                ('Max', tuple(self._format_summary_value(value) for value in summary_rows['Max'])),
                ('SD', tuple(self._format_summary_value(value) for value in summary_rows['SD'])),
                (
                    '%CV',
                    tuple(
                        f'{self._format_summary_value(value)}%'
                        if value is not None
                        else ''
                        for value in summary_rows['%CV']
                    ),
                ),
            )
            for offset, (label, values) in enumerate(display_rows):
                self._draw_summary_row(rows + offset + 1, label, values)
        drawn = max(columns - LABEL_COLUMN - 1, 0)
        self.canvas.configure(
            scrollregion=(
                0,
                0,
                ROW_HEADER_WIDTH + drawn * CELL_WIDTH,
                COLUMN_HEADER_HEIGHT + (rows + len(display_rows) + bool(display_rows)) * CELL_HEIGHT,
            )
        )

    def _summary_rows(self) -> dict[str, tuple[float | None, ...]]:
        """Calculate normal-table summaries from every numeric value in each column."""
        if self.table is None or self._mode != 'columns':
            return {}
        columns = [
            [
                number
                for value in self.table.iloc[:, column]
                if (number := cell_number(value)) is not None and math.isfinite(number)
            ]
            for column in self._display_columns()
        ]
        return {
            'Min': tuple(min(values) if values else None for values in columns),
            'Mean': tuple(fmean(values) if values else None for values in columns),
            'Median': tuple(median(values) if values else None for values in columns),
            'Max': tuple(max(values) if values else None for values in columns),
            'SD': tuple(stdev(values) if len(values) > 1 else 0.0 if values else None for values in columns),
            '%CV': tuple(
                stdev(values) / abs(fmean(values)) * 100.0
                if len(values) > 1 and fmean(values) != 0.0
                else 0.0
                if len(values) == 1
                else None
                for values in columns
            ),
        }

    def _format_summary_value(self, value: float | None) -> str:
        """Format a numeric statistic using the preview's current decimal setting."""
        return '' if value is None else _short(value, decimals=self._decimals)

    def _draw_empty_row(self, row: int, columns: int) -> None:
        """Draw a blank grid row between the source values and their summaries."""
        top = COLUMN_HEADER_HEIGHT + row * CELL_HEIGHT
        self.canvas.create_rectangle(0, top, ROW_NUMBER_WIDTH, top + CELL_HEIGHT, fill=HEADER_FACE, outline=GRID_LINE)
        self.canvas.create_rectangle(
            ROW_NUMBER_WIDTH,
            top,
            ROW_HEADER_WIDTH,
            top + CELL_HEIGHT,
            fill=GRID_FACE,
            outline=GRID_LINE,
        )
        for position, column in enumerate(self._display_columns()):
            left = ROW_HEADER_WIDTH + position * CELL_WIDTH
            self.canvas.create_rectangle(
                left,
                top,
                left + CELL_WIDTH,
                top + CELL_HEIGHT,
                fill=GRID_FACE,
                outline=GRID_LINE,
            )

    def _draw_summary_row(self, row: int, label: str, values: tuple[str, ...]) -> None:
        """Draw one summary label and its per-column values beneath the worksheet preview."""
        top = COLUMN_HEADER_HEIGHT + row * CELL_HEIGHT
        self.canvas.create_rectangle(0, top, ROW_NUMBER_WIDTH, top + CELL_HEIGHT, fill=HEADER_FACE, outline=GRID_LINE)
        self.canvas.create_rectangle(
            ROW_NUMBER_WIDTH,
            top,
            ROW_HEADER_WIDTH,
            top + CELL_HEIGHT,
            fill=HEADER_FACE,
            outline=GRID_LINE,
        )
        self.canvas.create_text(
            ROW_NUMBER_WIDTH + 4.0,
            top + CELL_HEIGHT / 2,
            anchor=tk.W,
            text=label,
            fill=HEADER_TEXT,
            font=CELL_FONT,
        )
        for index, value in enumerate(values):
            left = ROW_HEADER_WIDTH + index * CELL_WIDTH
            self.canvas.create_rectangle(
                left,
                top,
                left + CELL_WIDTH,
                top + CELL_HEIGHT,
                fill=GRID_FACE,
                outline=GRID_LINE,
            )
            self.canvas.create_text(
                left + 4.0,
                top + CELL_HEIGHT / 2,
                anchor=tk.W,
                text=value,
                fill=CELL_TEXT,
                font=CELL_FONT,
            )

    def _draw_row(self, row: int, columns: int) -> None:
        """Draw the index strip and the data cells of one row.

        The description of the row is drawn in the strip, so the cells themselves are only
        ever measurements and every column of the grid is numbered as one.

        Args:
            row: Zero based worksheet row to draw.
            columns: How many columns the worksheet holds, counting the label column.

        """
        table = self.table
        if table is None:
            return
        top = COLUMN_HEADER_HEIGHT + row * CELL_HEIGHT
        is_x = self._mode == 'x_and_y' and self.x_row == row
        face = ROW_SELECTED_FACE if is_x else GRID_FACE

        # Check if this row has any selected cells
        bounds = self._get_selection_bounds()
        has_selection = bounds is not None and bounds[0] <= row <= bounds[2]

        for position, column in enumerate(self._display_columns()):
            left = ROW_HEADER_WIDTH + position * CELL_WIDTH

            # Determine cell appearance
            cell_face = face
            cell_outline = GRID_LINE

            if has_selection and bounds[1] <= column <= bounds[3]:
                # Selected cell - light blue background with blue border
                cell_face = '#cce5ff'
                cell_outline = '#0078d7'
            elif self._selection_start is not None and row == self._selection_start[0] and column == self._selection_start[1]:
                # Single paste target (when no multi-selection) - blue border only
                cell_outline = '#0078d7'

            self.canvas.create_rectangle(left, top, left + CELL_WIDTH, top + CELL_HEIGHT, fill=cell_face, outline=cell_outline)
            self.canvas.create_text(
                left + 4.0,
                top + CELL_HEIGHT / 2,
                anchor=tk.W,
                text=_short(table.iat[row, column], decimals=self._decimals),
                fill=CELL_TEXT,
                font=CELL_FONT,
            )

    def _draw_headers(self, rows: int, columns: int) -> None:
        """Draw the column headings and the row numbers, highlighting the chosen ones.

        The column headings carry the one based number the rest of the window uses and the
        row numbers match the sheet's own numbering, so what is clicked here and what is
        typed into the scatter fields always mean the same cell. The label column carries
        no heading because it is not a column of the grid: it is drawn down the left strip,
        so the first heading is column 1 and every heading names a measurement.

        Args:
            rows: How many rows are being drawn.
            columns: How many columns the worksheet holds, counting the label column.

        """
        chosen = set(self.columns)
        dragging = self._dragging_column and self._drag_origin_column is not None
        for position, column in enumerate(self._display_columns()):
            left = ROW_HEADER_WIDTH + position * CELL_WIDTH
            if dragging and column == self._drag_origin_column:
                # The column being dragged keeps its chosen colour but gets a stronger
                # border so it is obvious which series is moving.
                face, text_color, outline, width = (
                    HEADER_SELECTED_FACE,
                    HEADER_SELECTED_TEXT,
                    DRAG_SOURCE_OUTLINE,
                    2,
                )
            elif column in chosen:
                face, text_color, outline, width = (
                    HEADER_SELECTED_FACE,
                    HEADER_SELECTED_TEXT,
                    HEADER_SELECTED_LINE,
                    1,
                )
            else:
                face, text_color, outline, width = HEADER_FACE, HEADER_TEXT, GRID_LINE, 1
            self.canvas.create_rectangle(
                left, 0, left + CELL_WIDTH, COLUMN_HEADER_HEIGHT, fill=face, outline=outline, width=width
            )
            self.canvas.create_text(
                left + CELL_WIDTH / 2,
                COLUMN_HEADER_HEIGHT / 2,
                text=str(column),
                fill=text_color,
                font=HEADER_FONT,
            )
        # Vertical drop line under the column the dragged series will land on, so the user
        # can see the drop position while dragging a heading left or right.
        if dragging and self._drag_target_column is not None:
            display = list(self._display_columns())
            if self._drag_target_column in display:
                position = display.index(self._drag_target_column)
                left = ROW_HEADER_WIDTH + position * CELL_WIDTH
                self.canvas.create_line(
                    left, 0, left, COLUMN_HEADER_HEIGHT, fill=DROP_LINE_COLOR, width=3
                )

        table = self.table
        for row in range(rows):
            top = COLUMN_HEADER_HEIGHT + row * CELL_HEIGHT
            picked = self._mode == 'x_and_y' and self.x_row == row
            face = ROW_SELECTED_FACE if picked else HEADER_FACE
            outline = ROW_SELECTED_LINE if picked else GRID_LINE
            # The strip is drawn in two parts. The number comes first and stays a fixed
            # width so that the descriptions line up down the column, which is what makes
            # the sheet readable at a glance rather than a ragged list of words.
            self.canvas.create_rectangle(
                0,
                top,
                ROW_NUMBER_WIDTH,
                top + CELL_HEIGHT,
                fill=face,
                outline=outline,
            )
            self.canvas.create_text(
                ROW_NUMBER_WIDTH / 2,
                top + CELL_HEIGHT / 2,
                text=str(row + 1),
                fill=HEADER_SELECTED_TEXT if picked else HEADER_TEXT,
                font=HEADER_FONT,
            )
            self.canvas.create_rectangle(
                ROW_NUMBER_WIDTH,
                top,
                ROW_HEADER_WIDTH,
                top + CELL_HEIGHT,
                fill=face,
                outline=outline,
            )
            if table is not None:
                self.canvas.create_text(
                    ROW_NUMBER_WIDTH + 4.0,
                    top + CELL_HEIGHT / 2,
                    anchor=tk.W,
                    text=_short(table.iat[row, LABEL_COLUMN], INDEX_TEXT_LIMIT, self._decimals),
                    fill=HEADER_SELECTED_TEXT if picked else HEADER_TEXT,
                    font=CELL_FONT,
                )

        # The corner closes off the two header strips. It is drawn last so it sits over
        # both of them, which is what makes the grid read as one table. It carries no
        # caption because the strip below it is the row index rather than a chosen column.
        self.canvas.create_rectangle(0, 0, ROW_HEADER_WIDTH, COLUMN_HEADER_HEIGHT, fill=HEADER_FACE, outline=GRID_LINE)

    # -- interaction -----------------------------------------------------------------

    def _on_click(self, event: tk.Event[tk.Misc]) -> None:
        """Toggle a measurement column when its heading is clicked, or set paste target.

        The click is translated back into a cell through the canvas scroll offset, so a
        click on a heading still picks the column under the pointer once the grid has been
        scrolled sideways. Clicking a data cell sets the paste target position.
        Shift+Click extends the selection from the anchor.

        Args:
            event: The mouse click, with coordinates relative to the canvas.

        """
        if self.table is None:
            return
        left = self.canvas.canvasx(event.x)
        top = self.canvas.canvasy(event.y)
        if top < COLUMN_HEADER_HEIGHT:
            # Columns are drawn in display order (graph order first, then unchosen
            # columns), so map the pointer position to the displayed column rather than
            # assuming worksheet order.
            position = int((left - ROW_HEADER_WIDTH) // CELL_WIDTH)
            display = self._display_columns()
            if not display or left < ROW_HEADER_WIDTH:
                return
            position = max(0, min(position, len(display) - 1))
            column = display[position]
            # Record where the press started. A short release toggles the column; a
            # move beyond the drag threshold starts a reorder drag instead.
            self._drag_origin_column = column
            self._drag_origin_x = left
            self._dragging_column = False
            self._drag_target_column = None
            self.canvas.focus_set()  # Ensure keyboard focus for Ctrl+V
            self._clear_selection()
            return
        # Click in data area - set paste target or extend selection
        if left >= ROW_HEADER_WIDTH:
            row = int((top - COLUMN_HEADER_HEIGHT) // CELL_HEIGHT)
            position = int((left - ROW_HEADER_WIDTH) // CELL_WIDTH)
            display = self._display_columns()
            if not display:
                return
            position = max(0, min(position, len(display) - 1))
            col = display[position]
            max_row = min(len(self.table.index), MAX_PREVIEW_ROWS)
            if 0 <= row < max_row:
                # Check for Shift modifier to extend selection
                shift_pressed = bool(event.state & 0x0001)
                if shift_pressed and self._selection_start is not None:
                    # Extend selection from anchor to clicked cell
                    self._selection_end = (row, col)
                else:
                    # New selection anchor
                    self._selection_start = (row, col)
                    self._selection_end = (row, col)
                    self._selecting = True  # Enable drag
                self._draw()  # Redraw to show selection highlight
                self.canvas.focus_set()  # Ensure canvas gets keyboard focus for Ctrl+V

    def _on_drag(self, event: tk.Event[tk.Misc]) -> None:
        """Extend a cell selection, or drag a column heading to reorder it.

        A heading press that moves past :const:`COLUMN_DRAG_THRESHOLD` horizontally starts a
        reorder drag: the source column is highlighted and a drop indicator follows the
        pointer until release. Cell-area selection drags keep their existing behaviour.
        """
        if self.table is None:
            return
        left = self.canvas.canvasx(event.x)
        top = self.canvas.canvasy(event.y)
        # A column-heading drag takes priority over extending a cell selection.
        if self._drag_origin_column is not None and not self._dragging_column:
            if abs(left - self._drag_origin_x) > COLUMN_DRAG_THRESHOLD:
                self._dragging_column = True
                self._drag_target_column = self._drag_origin_column
                self._draw()
            return
        if self._dragging_column:
            # Follow the pointer horizontally; the column under it is the drop target.
            # Columns are drawn in display order, so the pointer maps to a display position.
            position = int((left - ROW_HEADER_WIDTH) // CELL_WIDTH)
            display = self._display_columns()
            position = max(0, min(position, len(display) - 1))
            column = display[position]
            if column != self._drag_target_column:
                self._drag_target_column = column
                self._draw()
            return
        # Extend selection while dragging over data cells.
        if not self._selecting:
            return
        if left < ROW_HEADER_WIDTH or top < COLUMN_HEADER_HEIGHT:
            return
        row = int((top - COLUMN_HEADER_HEIGHT) // CELL_HEIGHT)
        position = int((left - ROW_HEADER_WIDTH) // CELL_WIDTH)
        display = self._display_columns()
        if not display:
            return
        position = max(0, min(position, len(display) - 1))
        col = display[position]
        max_row = min(len(self.table.index), MAX_PREVIEW_ROWS)
        if 0 <= row < max_row:
            self._selection_end = (row, col)
            self._draw()  # Redraw to show updated selection

    def _on_release(self, event: tk.Event[tk.Misc]) -> None:
        """End a drag: finish a column reorder or toggle a short-clicked heading."""
        if self._dragging_column:
            # A reorder drag: report source and target plotted columns to the window.
            source = self._drag_origin_column
            target = self._drag_target_column
            self._reset_drag()
            if (
                source is not None
                and target is not None
                and target != source
                and target in self.columns
                and self._on_column_reordered is not None
            ):
                self._on_column_reordered(source, target)
            return
        if self._drag_origin_column is not None:
            # Short press on a heading: toggle the column in or out of the graph.
            column = self._drag_origin_column
            self._drag_origin_column = None
            self._drag_origin_x = 0.0
            self._drag_target_column = None
            self.toggle_column(column)
            return
        self._selecting = False

    def _reset_drag(self) -> None:
        """Clear drag state and redraw so the drag feedback disappears."""
        self._dragging_column = False
        self._drag_origin_column = None
        self._drag_origin_x = 0.0
        self._drag_target_column = None
        self._draw()

    # -- selection helpers ---------------------------------------------------------

    def _get_selection_bounds(self) -> tuple[int, int, int, int] | None:
        """Return (min_row, min_col, max_row, max_col) of selection, or None."""
        if self._selection_start is None or self._selection_end is None:
            return None
        r1, c1 = self._selection_start
        r2, c2 = self._selection_end
        return (min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2))

    def _is_cell_selected(self, row: int, col: int) -> bool:
        """Check if cell is within selection bounds."""
        bounds = self._get_selection_bounds()
        if bounds is None:
            return False
        r1, c1, r2, c2 = bounds
        return r1 <= row <= r2 and c1 <= col <= c2

    def _get_selected_cells(self) -> list[tuple[int, int]]:
        """Return list of all selected (row, col) tuples."""
        bounds = self._get_selection_bounds()
        if bounds is None:
            return []
        r1, c1, r2, c2 = bounds
        return [(r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]

    def _clear_selection(self) -> None:
        """Clear multi-cell selection, keep paste target."""
        self._selection_end = None
        self._selecting = False
        self._draw()

    def _on_motion(self, event: tk.Event[tk.Misc]) -> None:
        """Change cursor to indicate editable cells on hover."""
        if self.table is None or self._active_editor is not None:
            return
        left = self.canvas.canvasx(event.x)
        top = self.canvas.canvasy(event.y)
        if top >= COLUMN_HEADER_HEIGHT and left >= ROW_HEADER_WIDTH:
            row = int((top - COLUMN_HEADER_HEIGHT) // CELL_HEIGHT)
            position = int((left - ROW_HEADER_WIDTH) // CELL_WIDTH)
            display = self._display_columns()
            if not display:
                return
            position = max(0, min(position, len(display) - 1))
            col = display[position]
            if self._is_editable_cell(row, col):
                self.canvas.config(cursor='ibeam')
                return
        self.canvas.config(cursor='')

    def _on_double_click(self, event: tk.Event[tk.Misc]) -> None:
        """Start inline editing if the clicked cell has an editable role."""
        if self.table is None or self._active_editor is not None:
            return
        left = self.canvas.canvasx(event.x)
        top = self.canvas.canvasy(event.y)
        if top < COLUMN_HEADER_HEIGHT or left < ROW_HEADER_WIDTH:
            return
        row = int((top - COLUMN_HEADER_HEIGHT) // CELL_HEIGHT)
        position = int((left - ROW_HEADER_WIDTH) // CELL_WIDTH)
        display = self._display_columns()
        if not display:
            return
        position = max(0, min(position, len(display) - 1))
        col = display[position]
        if (
            0 <= row < min(len(self.table.index), MAX_PREVIEW_ROWS)
            and self._is_editable_cell(row, col)
        ):
            self._clear_selection()
            self._start_edit(row, col)
        self.canvas.focus_set()  # Ensure canvas gets keyboard focus for Ctrl+V

    def _is_editable_cell(self, row: int, col: int) -> bool:
        """Return True if the cell at (row, col) has an editable role (GROUP or CONDITIONS)."""
        if (
            self.table is None
            or not 0 <= row < min(len(self.table.index), MAX_PREVIEW_ROWS)
            or not LABEL_COLUMN < col < self.table.shape[1]
        ):
            return False
        for role in (Role.GROUP, Role.CONDITIONS):
            assigned = self.assignment.get(role)
            if assigned and row == assigned[0]:
                return True
        return False

    def _start_edit(self, row: int, col: int) -> None:
        """Overlay an Entry widget on the specified cell for inline editing."""
        if self.table is None or not self._is_editable_cell(row, col):
            return

        original_value = cell_text(self.table.iat[row, col])
        text = original_value
        if self.assignment.get(Role.GROUP) == (row,):
            text = next(
                (
                    cell_text(self.table.iat[row, index])
                    for index in range(col, LABEL_COLUMN, -1)
                    if cell_text(self.table.iat[row, index])
                ),
                '',
            )
        self._original_value = original_value

        x: float = ROW_HEADER_WIDTH + (col - LABEL_COLUMN - 1) * CELL_WIDTH
        y: float = COLUMN_HEADER_HEIGHT + row * CELL_HEIGHT
        x -= self.canvas.canvasx(0)
        y -= self.canvas.canvasy(0)

        editor = tk.Entry(self.canvas, borderwidth=1, highlightthickness=1, relief='solid')
        editor.insert(0, text)
        editor.select_range(0, tk.END)
        editor.place(x=x, y=y, width=CELL_WIDTH, height=CELL_HEIGHT)
        editor.bind('<Return>', self._commit_edit)
        editor.bind('<KP_Enter>', self._commit_edit)
        editor.bind('<Escape>', self._cancel_edit)
        editor.bind('<FocusOut>', self._commit_edit)
        self._active_editor = editor
        self._edit_row = row
        self._edit_col = col
        self._canvas_edit_binding = self.canvas.bind('<Button-1>', self._commit_edit, add='+')
        editor.focus_set()

    def _commit_edit(self, event: object = None) -> str | None:
        """Commit the editor text and notify the owner when it changed."""
        if self._active_editor is None or self.table is None:
            return 'break' if event is not None else None
        if self._edit_row is None or self._edit_col is None:
            return 'break' if event is not None else None

        new_text = self._active_editor.get()
        row, column = self._edit_row, self._edit_col
        changed = new_text != self._original_value
        self._cleanup_editor()
        self._clear_selection()
        if changed:
            if self._on_cell_edit is not None:
                self._on_cell_edit(row, column, new_text)
            else:
                self.table.iat[row, column] = new_text
                self._draw()
        return 'break' if event is not None else None

    def _cancel_edit(self, event: object = None) -> str | None:
        """Discard changes and remove editor."""
        self._cleanup_editor()
        self._clear_selection()
        self._draw()
        return 'break' if event is not None else None

    def _get_paste_target(self) -> tuple[int, int] | None:
        """Return (row, col) where paste should start, or None if no valid target.

        Priority: active editor position > selection end (active cell) > selection start (anchor).
        """
        if self._edit_row is not None and self._edit_col is not None:
            return (self._edit_row, self._edit_col)
        # When there's a multi-cell selection, use the "active" cell (selection_end)
        # for cursor positioning, as that's the cell that was clicked last.
        if self._selection_end is not None and self._selection_end != self._selection_start:
            return self._selection_end
        return self._selection_start

    def _parse_clipboard_grid(self, text: str) -> list[list[str]]:
        """Parse clipboard text into 2D list of cell strings.

        Excel copies as tab-separated rows with newlines between rows.
        Example: "A1\tB1\nA2\tB2" -> [["A1", "B1"], ["A2", "B2"]]
        """
        rows = text.strip().split('\n')
        return [row.split('\t') for row in rows]

    def _on_paste(self, event: tk.Event[tk.Misc]) -> str | None:
        """Paste clipboard data - fills selection if multiple cells selected."""
        if self.table is None:
            return 'break'
        try:
            text = self.clipboard_get()
        except tk.TclError:
            return 'break'
        if not text:
            return 'break'

        grid = self._parse_clipboard_grid(text)
        if not grid or not grid[0]:
            return 'break'

        selected_cells = self._get_selected_cells()

        if len(selected_cells) > 1:
            # MULTI-CELL SELECTION: Fill all selected cells
            if len(grid) == 1 and len(grid[0]) == 1:
                # Single value in clipboard - fill all selected cells
                value = grid[0][0]
                edits = [(r, c, value) for r, c in selected_cells]
            else:
                # Grid in clipboard - tile across selection
                edits = self._tile_grid_to_selection(grid, selected_cells)
        else:
            # SINGLE CELL: Original behavior - paste grid at target
            target = self._get_paste_target()
            if target is None:
                return 'break'
            edits = self._apply_grid_at_target(grid, target)

        if edits:
            self._apply_edits(edits)

        return 'break'

    def _apply_grid_at_target(self, grid: list[list[str]], target: tuple[int, int]) -> list[tuple[int, int, str]]:
        """Apply clipboard grid at target position (original paste behavior)."""
        start_row, start_col = target
        n_rows = len(grid)
        n_cols = len(grid[0])

        max_row = min(len(self.table.index), MAX_PREVIEW_ROWS)
        max_col = self.table.shape[1]
        if start_row >= max_row or start_col >= max_col:
            return []

        n_rows = min(n_rows, max_row - start_row)
        n_cols = min(n_cols, max_col - start_col)
        grid = [row[:n_cols] for row in grid[:n_rows]]

        edits: list[tuple[int, int, str]] = []
        for dr, row_data in enumerate(grid):
            for dc, cell_text_val in enumerate(row_data):
                r, c = start_row + dr, start_col + dc
                if 0 <= r < max_row and c < max_col:
                    self.table.iat[r, c] = cell_text_val
                    edits.append((r, c, cell_text_val))
        return edits

    def _tile_grid_to_selection(self, grid: list[list[str]],
                                 selected_cells: list[tuple[int, int]]) -> list[tuple[int, int, str]]:
        """Tile clipboard grid across selection (Excel-like behavior)."""
        edits = []
        n_grid_rows = len(grid)
        n_grid_cols = len(grid[0])

        bounds = self._get_selection_bounds()
        if bounds is None:
            return edits
        r1, c1, r2, c2 = bounds

        selected_cells = sorted(selected_cells)

        for r, c in selected_cells:
            rel_row = r - r1
            rel_col = c - c1

            grid_row = rel_row % n_grid_rows
            grid_col = rel_col % n_grid_cols

            self.table.iat[r, c] = grid[grid_row][grid_col]
            edits.append((r, c, grid[grid_row][grid_col]))

        return edits

    def _apply_edits(self, edits: list[tuple[int, int, str]]) -> None:
        """Apply edits to table and notify callbacks."""
        if not edits:
            return

        max_row = min(len(self.table.index), MAX_PREVIEW_ROWS)
        max_col = self.table.shape[1]

        valid_edits = []
        for r, c, val in edits:
            if 0 <= r < max_row and c < max_col:
                self.table.iat[r, c] = val
                valid_edits.append((r, c, val))

        if valid_edits:
            if self._on_cell_edit_batch is not None:
                self._on_cell_edit_batch(valid_edits)
            elif self._on_cell_edit is not None:
                for r, c, val in valid_edits:
                    self._on_cell_edit(r, c, val)
            else:
                self._draw()

    def _on_copy(self, event: tk.Event[tk.Misc]) -> str | None:
        """Copy selected cells to clipboard as TSV."""
        cells = self._get_selected_cells()
        if not cells or self.table is None:
            return 'break'

        bounds = self._get_selection_bounds()
        if bounds is None:
            return 'break'
        r1, c1, r2, c2 = bounds

        rows_data = []
        for r in range(r1, r2 + 1):
            row_data = []
            for c in range(c1, c2 + 1):
                row_data.append(cell_text(self.table.iat[r, c]))
            rows_data.append('\t'.join(row_data))

        tsv_text = '\n'.join(rows_data)

        try:
            self.clipboard_clear()
            self.clipboard_append(tsv_text)
        except tk.TclError:
            pass

        return 'break'

    def _on_key_press(self, event: tk.Event[tk.Misc]) -> str | None:
        """Handle arrow keys for navigation and Shift+Arrow for selection."""
        if self.table is None or self._active_editor is not None:
            return None

        pos = self._get_paste_target()
        if pos is None:
            return None

        row, col = pos
        max_row = min(len(self.table.index), MAX_PREVIEW_ROWS) - 1
        max_col = self.table.shape[1] - 1
        shift = bool(event.state & 0x0001)

        new_row, new_col = row, col
        if event.keysym == 'Up':
            new_row = max(row - 1, 0)
        elif event.keysym == 'Down':
            new_row = min(row + 1, max_row)
        elif event.keysym == 'Left':
            new_col = max(col - 1, LABEL_COLUMN + 1)
        elif event.keysym == 'Right':
            new_col = min(col + 1, max_col)
        else:
            return None

        if shift:
            if self._selection_start is None:
                self._selection_start = (row, col)
            self._selection_end = (new_row, new_col)
        else:
            self._selection_start = (new_row, new_col)
            self._selection_end = (new_row, new_col)

        self._draw()
        self.canvas.focus_set()
        return 'break'

    def _on_select_all(self, event: tk.Event[tk.Misc]) -> str | None:
        """Select all data cells."""
        if self.table is None:
            return 'break'
        max_row = min(len(self.table.index), MAX_PREVIEW_ROWS) - 1
        max_col = self.table.shape[1] - 1
        self._selection_start = (0, LABEL_COLUMN + 1)
        self._selection_end = (max_row, max_col)
        self._draw()
        return 'break'

    def _on_escape(self, event: tk.Event[tk.Misc]) -> str | None:
        """Clear selection on Escape."""
        self._clear_selection()
        return 'break'

    def _cleanup_editor(self) -> None:
        """Destroy the active editor and reset state."""
        if self._active_editor is not None:
            self._active_editor.unbind('<Return>')
            self._active_editor.unbind('<KP_Enter>')
            self._active_editor.unbind('<Escape>')
            self._active_editor.unbind('<FocusOut>')
            self._active_editor.destroy()
            self._active_editor = None
        if self._canvas_edit_binding is not None:
            self.canvas.unbind('<Button-1>', self._canvas_edit_binding)
            self._canvas_edit_binding = None
        self._edit_row = None
        self._edit_col = None
        self._original_value = ""

    def toggle_column(self, column: int) -> None:
        """Add or remove one column from the graph, and tell the window to re-read.

        Clicking a column heading is the whole gesture, so the change is reported straight
        away. That is what lets a single column be left out of a graph instead of having to
        name every column that stayed.

        The label column is never a measurement, so it is refused rather than offered and
        then dropped. The last remaining column is also refused: a graph with nothing to
        draw is not a state the user can recover from by clicking, because there would be
        no column left to click back on.

        Args:
            column: Zero based worksheet column to add or remove.

        """
        if self.table is None or column == LABEL_COLUMN or column not in self.measured_columns():
            return
        chosen = list(self.columns)
        if column in chosen:
            if len(chosen) == 1:
                return
            chosen.remove(column)
        else:
            chosen.append(column)
        self.columns = tuple(chosen)
        self._draw()
        self._report()

    def set_assignment(self, assignment: dict[Role, tuple[int, ...]]) -> None:
        """Show an assignment made elsewhere without reporting it as a user change.

        Args:
            assignment: Role to the rows or columns carrying it.

        """
        self._syncing = True
        try:
            self.assignment = dict(assignment)
        finally:
            self._syncing = False
        self._draw()

    def role_row(self, role: Role) -> int | None:
        """Return the single row carrying a role, or ``None`` when it holds none.

        Args:
            role: The role to look up.

        Returns:
            Zero based row index, or ``None``.

        """
        held = self.assignment.get(role)
        return held[0] if held else None

    def _report(self) -> None:
        """Tell the window the selection changed, unless it was the window that changed it."""
        if not self._syncing and self._on_change is not None:
            self._on_change()

    def _on_x_scroll(self, first: float, last: float) -> None:
        """Follow the horizontal scrollbar.

        Args:
            first: Fraction of the grid shown at its left edge.
            last: Fraction of the grid shown at its right edge.

        """
        self._horizontal.set(first, last)

    def _on_y_scroll(self, first: float, last: float) -> None:
        """Follow the vertical scrollbar.

        Args:
            first: Fraction of the grid shown at its top edge.
            last: Fraction of the grid shown at its bottom edge.

        """
        self._vertical.set(first, last)
