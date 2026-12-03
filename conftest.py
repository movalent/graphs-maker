"""Pytest bootstrap.

The variables below are set before any test imports numpy. ``MKL_THREADING_LAYER`` is
required because the free-threaded numpy build in this environment aborts inside MKL as
soon as a matrix product runs, and matplotlib triggers that on every draw.
"""

import os
from pathlib import Path

import pandas as pd
import pytest

os.environ.setdefault('MKL_THREADING_LAYER', 'SEQUENTIAL')
os.environ.setdefault('MPLBACKEND', 'Agg')

# The window tests read their sheets from these rows rather than from ``input/``, which is
# gitignored and so may be re-saved at any time. The rows below are the shapes the assertions
# were written against: a bar sheet with eight measured columns, and a tidy XY sheet whose five
# merged Group/Condition headers each span two replicate columns.
BAR_ROWS: list[list[object]] = [
    ['Group', None, None, None, None, None, None, None, None],
    ['Condition', 'Control', '42C', 'Low Mg', 'Low pDNA', 'Phi29-XT', 'EquiPhi29', 'Saiyan 1', 'Saitan 2'],
    ['Conc.1, ng/uL', 200, 100, 105, '120.224', 560, 600, 800, 495],
    ['Conc.2, ng/uL', 210, 90, 110, 111, 570, 610, 805, 500],
    ['Conc.3, ng/uL', 205, 92, 107, 130, 555, 590, 790, 501],
    [None, 217, 105, 120, 115, 561, 595, 798, 480],
]

SCATTER_ROWS: list[list[object]] = [
    ['Group', 'WT Phi29', None, 'WT Phi29', None, 'WT Phi29', None, 'WT Phi29', None, 'Phi29-XT', None],
    ['Condition', 'Control', None, '42C', None, 'Low Mg', None, 'Low pDNA', None, 'Standard', None],
    ['X', 'Y1', 'Y2', 'Y1', 'Y2', 'Y1', 'Y2', 'Y1', 'Y2', 'Y1', 'Y2'],
    [50, 200, 205, 202, 235.6851359, 325.869954, 395.713797, 448.177694, 419.677193, 537.563207, 492.438042],
    [100, 300, 295, 310, 427.778317, 367.447297, 497.724787, 387.385115, 697.223665, 484.486257, 825.653644],
    [200, 400, 389, 420, 567.553063, 396.703656, 755.083627, 466.469912, 791.874423, 517.949575, 987.853001],
]


def _write_book(folder: Path, rows: list[list[object]], name: str) -> Path:
    """Write a header-less worksheet so the reader sees the same layout as Excel.

    Args:
        folder: Directory the workbook is written into.
        rows: Worksheet content, one list per row.
        name: File name to write under.

    Returns:
        The path of the written workbook.

    """
    path = folder / name
    pd.DataFrame(rows).to_excel(path, index=False, header=False)
    return path


@pytest.fixture(scope='session')
def bar_book(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Return a bar sheet with eight measured columns and four replicate rows."""
    return _write_book(tmp_path_factory.mktemp('workbooks'), BAR_ROWS, 'bar_book.xlsx')


@pytest.fixture(scope='session')
def scatter_book(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Return a tidy XY sheet whose five series each hold two replicate columns."""
    return _write_book(tmp_path_factory.mktemp('workbooks'), SCATTER_ROWS, 'scatter_book.xlsx')


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register opt-in execution for the slower GUI undo/redo tests."""
    parser.addoption(
        '--run-undo-redo',
        action='store_true',
        help='run GUI undo/redo tests (omitted by default)',
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Omit GUI undo/redo tests unless explicitly enabled."""
    if config.getoption('--run-undo-redo'):
        return

    selected = [item for item in items if 'undo_redo' not in item.keywords]
    deselected = [item for item in items if 'undo_redo' in item.keywords]
    items[:] = selected
    config.hook.pytest_deselected(items=deselected)
