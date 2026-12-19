"""Help dialog for data pane keyboard shortcuts and features."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable


class HelpDialog:
    """Non-modal help window showing data pane shortcuts and features."""

    _instance: "HelpDialog | None" = None

    def __init__(self, parent: tk.Misc) -> None:
        """Create the help dialog window.

        Args:
            parent: Parent widget (main window).
        """
        self._parent = parent
        self._window = tk.Toplevel(parent)
        self._window.title("Data Pane Shortcuts")
        self._window.geometry("800x650")
        self._window.minsize(600, 400)

        # Make it non-modal but transient to parent
        self._window.transient(parent)

        # Restore geometry if saved
        self._restore_geometry()

        # Build UI
        self._build_ui()

        # Handle window close
        self._window.protocol("WM_DELETE_WINDOW", self._on_close)

        # Focus handling
        self._window.bind('<Escape>', lambda e: self._on_close())
        self._window.bind('<F1>', lambda e: self._on_close())

        # Track instance
        HelpDialog._instance = self

    @classmethod
    def show(cls, parent: tk.Misc) -> "HelpDialog":
        """Show or raise the help dialog.

        Args:
            parent: Parent widget.

        Returns:
            The HelpDialog instance.
        """
        if cls._instance is not None and cls._instance._window.winfo_exists():
            cls._instance._window.lift()
            cls._instance._window.focus_set()
            return cls._instance
        return cls(parent)

    def _build_ui(self) -> None:
        """Build the help dialog UI."""
        # Main frame
        main_frame = ttk.Frame(self._window, padding=8)
        main_frame.pack(fill=tk.BOTH, expand=True)
        main_frame.rowconfigure(1, weight=1)
        main_frame.columnconfigure(0, weight=1)

        # Search bar
        search_frame = ttk.Frame(main_frame)
        search_frame.grid(row=0, column=0, sticky='ew', pady=(0, 8))
        search_frame.columnconfigure(1, weight=1)

        ttk.Label(search_frame, text="Search:").grid(row=0, column=0, padx=(0, 4))
        self._search_var = tk.StringVar()
        self._search_var.trace_add('write', self._on_search)
        search_entry = ttk.Entry(search_frame, textvariable=self._search_var)
        search_entry.grid(row=0, column=1, sticky='ew')
        search_entry.focus_set()

        # Content area with scrollbar
        content_frame = ttk.Frame(main_frame)
        content_frame.grid(row=1, column=0, sticky='nsew')
        content_frame.rowconfigure(0, weight=1)
        content_frame.columnconfigure(0, weight=1)

        self._text = tk.Text(
            content_frame,
            wrap=tk.WORD,
            font=('Segoe UI', 9),
            padx=8,
            pady=8,
            borderwidth=1,
            relief='solid',
        )
        self._text.grid(row=0, column=0, sticky='nsew')

        scrollbar = ttk.Scrollbar(content_frame, orient=tk.VERTICAL, command=self._text.yview)
        scrollbar.grid(row=0, column=1, sticky='ns')
        self._text.configure(yscrollcommand=scrollbar.set)

        # Configure text tags for formatting
        self._configure_tags()

        # Populate content
        self._populate_content()

        # Make text read-only
        self._text.configure(state=tk.DISABLED)

        # Button bar at bottom
        button_frame = ttk.Frame(main_frame)
        button_frame.grid(row=2, column=0, sticky='ew', pady=(8, 0))

        ttk.Button(button_frame, text="Print…", command=self._on_print).pack(side=tk.LEFT)
        ttk.Button(button_frame, text="Close", command=self._on_close).pack(side=tk.RIGHT)

    def _configure_tags(self) -> None:
        """Configure text tags for formatting."""
        font_normal = ('Segoe UI', 9)
        font_bold = ('Segoe UI', 9, 'bold')
        font_header = ('Segoe UI', 11, 'bold')
        font_subheader = ('Segoe UI', 10, 'bold')
        font_mono = ('Consolas', 9)
        font_mono_bold = ('Consolas', 9, 'bold')

        self._text.tag_configure('header', font=font_header, spacing3=12, foreground='#1a1a1a')
        self._text.tag_configure('subheader', font=font_subheader, spacing3=8, spacing1=8, foreground='#2c2c2c')
        self._text.tag_configure('normal', font=font_normal, spacing1=2, spacing3=2)
        self._text.tag_configure('bold', font=font_bold, spacing1=2, spacing3=2)
        self._text.tag_configure('mono', font=font_mono, spacing1=2, spacing3=2, foreground='#005a9e')
        self._text.tag_configure('mono_bold', font=font_mono_bold, spacing1=2, spacing3=2, foreground='#005a9e')
        self._text.tag_configure('table_header', font=font_mono_bold, spacing1=2, spacing3=2, background='#f0f0f0')
        self._text.tag_configure('table_row', font=font_mono, spacing1=1, spacing3=1)
        self._text.tag_configure('table_alt', font=font_mono, spacing1=1, spacing3=1, background='#fafafa')
        self._text.tag_configure('tip', font=font_normal, spacing1=4, spacing3=4, foreground='#666666', lmargin1=20, lmargin2=20)
        self._text.tag_configure('example', font=font_mono, spacing1=2, spacing3=2, foreground='#006400', lmargin1=20, lmargin2=20)
        self._text.tag_configure('divider', font=font_normal, spacing1=12, spacing3=4)
        self._text.tag_configure('link', font=font_normal, foreground='#0066cc', underline=True)

        # Bind tag events for links
        self._text.tag_bind('link', '<Button-1>', self._on_link_click)
        self._text.tag_bind('link', '<Enter>', lambda e: self._text.config(cursor='hand2'))
        self._text.tag_bind('link', '<Leave>', lambda e: self._text.config(cursor=''))

    def _populate_content(self) -> None:
        """Populate the help content."""
        self._text.configure(state=tk.NORMAL)
        self._text.delete('1.0', tk.END)

        # Title
        self._append('Data Pane Shortcuts & Features\n', 'header')
        self._append('GraphPad Prism Style Graph — Interactive Data Preview\n\n', 'normal')

        # Quick Reference Card
        self._append('═══ QUICK REFERENCE ═══\n', 'subheader')
        self._append_quick_reference()

        # Navigation
        self._append('\n═══ NAVIGATION ═══\n', 'subheader')
        self._append_navigation_table()

        # Selection
        self._append('\n═══ SELECTION ═══\n', 'subheader')
        self._append_selection_table()

        # Editing
        self._append('\n═══ EDITING ═══\n', 'subheader')
        self._append_editing_table()

        # Clipboard
        self._append('\n═══ CLIPBOARD OPERATIONS ═══\n', 'subheader')
        self._append_clipboard_table()
        self._append_paste_behavior_detail()

        # Column Headers
        self._append('\n═══ COLUMN HEADERS ═══\n', 'subheader')
        self._append_column_headers()

        # Row Headers
        self._append('\n═══ ROW HEADERS (INDEX STRIP) ═══\n', 'subheader')
        self._append_row_headers()

        # Summary Rows
        self._append('\n═══ SUMMARY ROWS (BAR CHARTS ONLY) ═══\n', 'subheader')
        self._append_summary_rows()

        # Visual Indicators
        self._append('\n═══ VISUAL INDICATORS ═══\n', 'subheader')
        self._append_visual_indicators()

        # Workflow Examples
        self._append('\n═══ WORKFLOW EXAMPLES ═══\n', 'subheader')
        self._append_workflow_examples()

        # Tips
        self._append('\n═══ TIPS & TROUBLESHOOTING ═══\n', 'subheader')
        self._append_tips()

        self._text.configure(state=tk.DISABLED)

    def _append(self, text: str, tag: str = 'normal') -> None:
        """Append text with a tag."""
        self._text.insert(tk.END, text, tag)

    def _append_line(self, text: str, tag: str = 'normal') -> None:
        """Append a line of text."""
        self._append(text + '\n', tag)

    def _append_quick_reference(self) -> None:
        """Append quick reference card."""
        lines = [
            ('Navigation:', 'bold'),
            ('  ↑ ↓ ← →                    Move active cell', 'mono'),
            ('  Shift+↑ ↓ ← →              Extend selection from anchor', 'mono'),
            ('  Ctrl+Home / Ctrl+End       Jump to first/last data cell', 'mono'),
            ('  Page Up / Page Down        Scroll by page', 'mono'),
            ('', 'normal'),
            ('Selection:', 'bold'),
            ('  Click cell                 Select single cell (blue border)', 'mono'),
            ('  Drag                       Select rectangular range', 'mono'),
            ('  Shift+Click                Extend selection from anchor', 'mono'),
            ('  Ctrl+A                     Select all data cells', 'mono'),
            ('  Escape                     Clear multi-cell selection', 'mono'),
            ('', 'normal'),
            ('Editing:', 'bold'),
            ('  Double-click / Enter / F2  Start inline edit (GROUP/CONDITIONS rows)', 'mono'),
            ('  Enter / KP_Enter           Commit edit', 'mono'),
            ('  Escape                     Cancel edit', 'mono'),
            ('', 'normal'),
            ('Clipboard:', 'bold'),
            ('  Ctrl+C                     Copy selection as TSV', 'mono'),
            ('  Ctrl+V                     Paste (context-aware)', 'mono'),
            ('', 'normal'),
        ]
        for text, tag in lines:
            self._append_line(text, tag)

    def _append_navigation_table(self) -> None:
        """Append navigation shortcuts table."""
        headers = ('Shortcut', 'Action', 'Context')
        rows = [
            ('↑ ↓ ← →', 'Move active cell', 'Single cell selected'),
            ('Shift+↑ ↓ ← →', 'Extend selection from anchor', 'Multi-cell selection'),
            ('Home', 'Jump to first column in row', 'Data area'),
            ('End', 'Jump to last column in row', 'Data area'),
            ('Ctrl+Home', 'Jump to top-left data cell (row 0, col 1)', 'Anywhere in grid'),
            ('Ctrl+End', 'Jump to bottom-right data cell', 'Anywhere in grid'),
            ('Page Up / Page Down', 'Scroll grid by page', 'Grid focused'),
            ('Tab / Shift+Tab', 'Next/previous editable cell', 'GROUP/CONDITIONS rows'),
        ]
        self._append_table(headers, rows)

    def _append_selection_table(self) -> None:
        """Append selection methods table."""
        headers = ('Action', 'Method', 'Visual Feedback')
        rows = [
            ('Select single cell', 'Click data cell', 'Blue border on cell'),
            ('Select range', 'Drag mouse', 'Light blue fill + blue border'),
            ('Extend selection', 'Shift+Click', 'Expands from anchor cell'),
            ('Extend with keyboard', 'Shift+Arrow keys', 'Expands from anchor'),
            ('Select all data', 'Ctrl+A', 'All data cells highlighted'),
            ('Clear selection', 'Escape key', 'Returns to single cell'),
            ('Clear selection', 'Click column header', 'Returns to single cell'),
            ('Clear selection', 'Double-click to edit', 'Returns to single cell'),
        ]
        self._append_table(headers, rows)

    def _append_editing_table(self) -> None:
        """Append editing shortcuts table."""
        headers = ('Shortcut', 'Action', 'Notes')
        rows = [
            ('Double-click', 'Start inline edit', 'Only GROUP/CONDITIONS cells'),
            ('Enter / F2', 'Start inline edit', 'On focused editable cell'),
            ('Enter / KP_Enter', 'Commit edit', 'While editing'),
            ('Escape', 'Cancel edit', 'While editing'),
            ('FocusOut (click away)', 'Commit edit', 'While editing'),
        ]
        self._append_table(headers, rows)

    def _append_clipboard_table(self) -> None:
        """Append clipboard shortcuts table."""
        headers = ('Shortcut', 'Action', 'Format')
        rows = [
            ('Ctrl+C', 'Copy selection', 'TSV (tab-separated values)'),
            ('Ctrl+V', 'Paste', 'Context-aware (see detail below)'),
        ]
        self._append_table(headers, rows)

    def _append_paste_behavior_detail(self) -> None:
        """Append detailed paste behavior table."""
        self._append_line('\nPaste Behavior (Ctrl+V):', 'bold')
        headers = ('Selection', 'Clipboard Content', 'Result')
        rows = [
            ('Single cell', 'Single value', 'Pastes at cursor position'),
            ('Single cell', 'Grid (2×2 or larger)', 'Pastes grid at cursor position'),
            ('Multi-cell', 'Single value', 'Fills ALL selected cells with that value'),
            ('Multi-cell', 'Same-size grid', 'Matches cell-for-cell'),
            ('Multi-cell', 'Smaller grid', 'Tiles pattern across selection'),
            ('Multi-cell', 'Larger grid', 'Truncates to selection bounds'),
        ]
        self._append_table(headers, rows)

        self._append_line('\nPaste Tiling Example:', 'bold')
        self._append_line('  Clipboard (2×2):        Selection (4×4):        Result:', 'example')
        self._append_line('  ┌───┬───┐               ┌───┬───┬───┬───┐      ┌───┬───┬───┬───┐', 'example')
        self._append_line('  │ A │ B │               │   │   │   │   │      │ A │ B │ A │ B │', 'example')
        self._append_line('  ├───┼───┤      ─────►   ├───┼───┼───┼───┤      ├───┼───┼───┼───┤', 'example')
        self._append_line('  │ C │ D │               │   │   │   │   │      │ C │ D │ C │ D │', 'example')
        self._append_line('  └───┴───┘               │   │   │   │   │      ├───┼───┼───┼───┤', 'example')
        self._append_line('                          │   │   │   │   │      │ A │ B │ A │ B │', 'example')
        self._append_line('                          └───┴───┴───┴───┘      ├───┼───┼───┼───┤', 'example')
        self._append_line('                                                     │ C │ D │ C │ D │', 'example')
        self._append_line('                                                     └───┴───┴───┴───┘', 'example')

    def _append_column_headers(self) -> None:
        """Append column header interactions."""
        headers = ('Action', 'Result')
        rows = [
            ('Click column number', 'Toggle column in/out of graph'),
            ('Blue header', 'Column is included in graph'),
            ('Gray header', 'Column is excluded from graph'),
        ]
        self._append_table(headers, rows)

    def _append_row_headers(self) -> None:
        """Append row header (index strip) info."""
        headers = ('Element', 'Meaning')
        rows = [
            ('Row number (left)', 'Worksheet row index (1-based)'),
            ('Description text', 'Row label from column A (label column)'),
            ('Amber highlight', 'X-values row (scatter mode only)'),
        ]
        self._append_table(headers, rows)

    def _append_summary_rows(self) -> None:
        """Append summary rows info for bar charts."""
        headers = ('Row', 'Calculation')
        rows = [
            ('Min', 'Minimum value per column'),
            ('Mean/Median', 'Arithmetic mean / median'),
            ('Max', 'Maximum value per column'),
            ('SD', 'Standard deviation (n-1 denominator)'),
            ('%CV', 'Coefficient of variation (%)'),
        ]
        self._append_table(headers, rows)
        self._append_line('\nNote: Summary rows appear below data for bar/box/violin charts.', 'tip')

    def _append_visual_indicators(self) -> None:
        """Append visual indicators reference."""
        headers = ('Indicator', 'Appearance', 'Meaning')
        rows = [
            ('Single paste target', 'Blue border only', 'Active cell for paste (no multi-selection)'),
            ('Multi-cell selection', 'Light blue fill + blue border', 'Selected range (Ctrl+V fills all)'),
            ('X-values row', 'Amber row highlight', 'Scatter plot X-values row'),
            ('Included column', 'Blue column header', 'Column plotted in graph'),
            ('Excluded column', 'Gray column header', 'Column not plotted'),
            ('Row number', 'Left index strip', 'Worksheet row (1-based)'),
        ]
        self._append_table(headers, rows)

    def _append_workflow_examples(self) -> None:
        """Append workflow examples."""
        examples = [
            ('Example 1: Quick Group/Condition Entry', [
                '1. Click cell in GROUP row → blue border appears',
                '2. Type "Control" → press Enter',
                '3. Press Tab → moves to next GROUP cell',
                '4. Type "Treated" → press Enter',
                '5. Ctrl+A → select all data cells',
                '6. Ctrl+C → copy to Excel for reference',
            ]),
            ('Example 2: Bulk Value Replacement', [
                '1. Drag to select 3×4 range of data values',
                '2. Press Ctrl+C → copy original values (backup)',
                '3. Type "0" in any cell → press Enter (single edit)',
                '4. Select same range again',
                '5. Press Ctrl+V → all cells become "0"',
            ]),
            ('Example 3: Pattern Fill (Tiling)', [
                '1. Copy 2×2 pattern from Excel:  A B',
                '                                       C D',
                '2. Select 4×4 range in preview',
                '3. Ctrl+V → tiles pattern across selection',
            ]),
            ('Example 4: Scatter Plot Setup', [
                '1. Click X-values row → row highlights amber',
                '2. Select Y columns by clicking headers',
                '3. Use Graph tab to set X direction (Column/Row)',
                '4. Paste X values from Excel into X row',
            ]),
        ]
        for title, steps in examples:
            self._append_line(f'\n{title}:', 'bold')
            for step in steps:
                self._append_line(f'  {step}', 'example')

    def _append_tips(self) -> None:
        """Append tips and troubleshooting."""
        tips = [
            ('Paste doesn\'t work', 'Click a data cell first to set keyboard focus on the grid.'),
            ('Selection disappears', 'Clicking a column header or double-clicking to edit clears the selection.'),
            ('Can\'t edit a cell', 'Only GROUP and CONDITIONS rows are editable. Data value cells cannot be edited directly.'),
            ('Graph not updating', 'Check "Auto-refresh preview" in Preferences → General. Or press the "Refresh graph" button.'),
            ('Power user: Batch clear', 'Select large range → type "0" → Enter → reselect → Ctrl+V to clear all.'),
            ('Power user: Export to Excel', 'Ctrl+A → Ctrl+C → paste into Excel for full data export.'),
            ('Power user: Test data', 'Paste small pattern (e.g., 1 2 / 3 4) into large selection to generate test data.'),
        ]
        for title, desc in tips:
            self._append_line(f'  {title}:', 'bold')
            self._append_line(f'    {desc}\n', 'tip')

    def _append_table(self, headers: tuple[str, ...], rows: list[tuple[str, ...]]) -> None:
        """Append a formatted table."""
        # Calculate column widths
        col_widths = [len(h) for h in headers]
        for row in rows:
            for i, cell in enumerate(row):
                col_widths[i] = max(col_widths[i], len(cell))

        # Header
        header_line = '  '.join(h.ljust(w) for h, w in zip(headers, col_widths))
        self._append_line(header_line, 'table_header')
        sep_line = '  '.join('-' * w for w in col_widths)
        self._append_line(sep_line, 'table_header')

        # Rows
        for idx, row in enumerate(rows):
            row_line = '  '.join(cell.ljust(w) for cell, w in zip(row, col_widths))
            tag = 'table_alt' if idx % 2 == 1 else 'table_row'
            self._append_line(row_line, tag)

        self._append_line('')  # blank line after table

    def _on_search(self, *args) -> None:
        """Handle search filter."""
        query = self._search_var.get().lower()
        if not query:
            # Show all - remove any hidden tags
            self._text.tag_remove('hidden', '1.0', tk.END)
            return

        # Simple search: highlight matches (full implementation would filter)
        self._text.tag_remove('search_match', '1.0', tk.END)
        start = '1.0'
        while True:
            pos = self._text.search(query, start, tk.END, nocase=True)
            if not pos:
                break
            end = f'{pos}+{len(query)}c'
            self._text.tag_add('search_match', pos, end)
            start = end

        self._text.tag_configure('search_match', background='#ffff00', foreground='#000000')

    def _on_link_click(self, event: tk.Event[tk.Misc]) -> None:
        """Handle link clicks."""
        # Could open URLs if we add them
        pass

    def _on_print(self) -> None:
        """Print the help content."""
        try:
            import tempfile
            import os
            content = self._text.get('1.0', tk.END)
            with tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False, encoding='utf-8') as f:
                f.write(content)
                temp_path = f.name
            os.startfile(temp_path, 'print')
        except Exception:
            # Fallback: copy to clipboard
            self._window.clipboard_clear()
            self._window.clipboard_append(self._text.get('1.0', tk.END))

    def _on_close(self) -> None:
        """Close the dialog and save geometry."""
        self._save_geometry()
        self._window.destroy()
        HelpDialog._instance = None

    def _save_geometry(self) -> None:
        """Save window geometry to preferences."""
        try:
            geom = self._window.geometry()
            # Could save to preferences file
        except Exception:
            pass

    def _restore_geometry(self) -> None:
        """Restore window geometry from preferences."""
        # Could restore from preferences file
        pass


def show_help_dialog(parent: tk.Misc) -> HelpDialog:
    """Convenience function to show the help dialog.

    Args:
        parent: Parent widget.

    Returns:
        The HelpDialog instance.
    """
    return HelpDialog.show(parent)