"""Tests for the Prism style rendering and the command line entry point."""

from __future__ import annotations

import itertools
import struct
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
import src  # noqa: F401  (sets the MKL workaround before matplotlib is imported)
from matplotlib import colors
from matplotlib import dates as mdates
from matplotlib.axes import Axes
from matplotlib.collections import LineCollection
from matplotlib.colors import to_hex
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.text import Text
from src.app_state import HEX_PATTERN
from src.cli import main as cli_main
from src.cli import resolve_output
from src.curve_fitting import _student_t_critical, fit_polynomial
from src.graphpad_style import (
    DEFAULT_PALETTE,
    LEGACY_PALETTE,
    OKABE_ITO,
    PALETTE_KINDS,
    PALETTES,
    PRISM_COLORS,
    palette_colors,
    resolve_font,
)
from src.models import (
    DEFAULT_POINT_TYPE,
    LOG_HEADROOM,
    ORIENTATIONS,
    POINT_MARKERS,
    POINT_TYPES,
    SOLID_POINTS,
    ChartKind,
    Dataset,
    ErrorBarDirection,
    LegendPosition,
    Orientation,
    PlotConfig,
    PointType,
    ReferenceLine,
    Sample,
    TextAnnotation,
    TimeAxisUnit,
    XYPoint,
    XYSeries,
)
from src.plotting import (
    BAR_EDGE,
    BAR_GAP,
    BAR_WIDTH,
    BOTTOM_MARGIN,
    DEFAULT_LINE_WIDTH,
    INTER_GROUP_GAP,
    POINT_FACE,
    SAMPLE_LABEL_FONT,
    compute_layout,
    plot_dataset,
)

# The colour left at the middle of a point, which the tests compare a drawn fill against
# rather than hard coding the web colour name at each use.
POINT_FACE_HEX = to_hex(POINT_FACE)

INPUT_FILE = Path(__file__).resolve().parents[1] / 'input' / 'Conc_bar_26-09-27.xlsx'
# Three samples with two replicates each, shared by the tests that need a bar graph to
# compare against rather than a purpose built one.
BAR_SAMPLES = (
    Sample('Control', 'A', (10.0, 12.0)),
    Sample('42C', 'A', (20.0, 24.0)),
    Sample('Other', 'B', (30.0, 36.0)),
)


@pytest.fixture
def simple_dataset() -> Dataset:
    return Dataset(
        samples=(
            Sample('Control', 'A', (10.0, 12.0)),
            Sample('42C', 'A', (20.0, 24.0)),
            Sample('Other', 'B', (30.0, 36.0)),
        ),
        y_label='Value',
        replicate_labels=('Value 1', 'Value 2'),
    )


def axes_of(figure: Figure) -> Axes:
    return figure.axes[0]


def axes_size_cm(figure: Figure) -> tuple[float, float]:
    axes = axes_of(figure).get_position()
    width, height = figure.get_size_inches()
    return axes.width * width * 2.54, axes.height * height * 2.54


def axes_bounds_inches(figure: Figure) -> tuple[float, float, float, float]:
    axes = axes_of(figure).get_position()
    width, height = figure.get_size_inches()
    return axes.x0 * width, axes.y0 * height, axes.x1 * width, axes.y1 * height


def test_the_figure_has_a_border_around_its_outer_boundary(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset)

    assert colors.to_hex(figure.patch.get_edgecolor()) == '#000000'
    assert figure.patch.get_linewidth() == pytest.approx(DEFAULT_LINE_WIDTH)


@pytest.mark.parametrize('chart', ('bar', 'box', 'violin', 'box_violin'))
def test_text_annotations_are_drawn_in_plot_relative_coordinates(
    simple_dataset: Dataset,
    chart: ChartKind,
) -> None:
    annotation = TextAnnotation('Dose response', 0.3, 0.7, 'DejaVu Sans', 15, '#336699')
    figure = plot_dataset(simple_dataset, PlotConfig(chart=chart, annotations=(annotation,)))

    artist = next(text for text in axes_of(figure).texts if text.get_gid() == 'graph-annotation-0')
    assert artist.get_text() == 'Dose response'
    assert artist.get_position() == (0.3, 0.7)
    assert artist.get_transform() == axes_of(figure).transAxes
    assert artist.get_fontsize() == 15
    assert artist.get_color() == '#336699'


def test_text_annotations_are_included_in_scatter_exports(
    scatter_dataset: Dataset,
    tmp_path: Path,
) -> None:
    figure = plot_dataset(
        scatter_dataset,
        PlotConfig(chart='scatter', annotations=(TextAnnotation('Exported label', 0.5, 0.5),)),
    )
    output = tmp_path / 'annotation.svg'
    figure.savefig(output, format='svg')

    assert 'graph-annotation-0' in output.read_text(encoding='utf-8')


@pytest.mark.parametrize('chart', ('box', 'violin', 'box_violin'))
def test_distribution_graph_types_apply_sample_fill_and_outline(
    simple_dataset: Dataset,
    chart: ChartKind,
) -> None:
    fill = '#336699'
    outline = '#cc3300'
    figure = plot_dataset(
        simple_dataset,
        PlotConfig(chart=chart, colors={'Control': fill}, edge_colors={'Control': outline}),
    )
    ax = axes_of(figure)

    if chart in ('box', 'box_violin'):
        assert colors.to_hex(ax.patches[0].get_facecolor()) == fill
        assert colors.to_hex(ax.patches[0].get_edgecolor()) == outline
    if chart in ('violin', 'box_violin'):
        body = ax.collections[0]
        assert colors.to_hex(body.get_facecolor()[0]) == fill
        assert colors.to_hex(body.get_edgecolor()[0]) == outline


@pytest.mark.parametrize('chart', ('bar', 'box', 'violin', 'box_violin'))
def test_sample_alpha_applies_to_sample_marks_and_points(
    simple_dataset: Dataset,
    chart: str,
) -> None:
    figure = plot_dataset(
        simple_dataset,
        PlotConfig(chart=chart, alphas={'Control': 0.35}),
    )
    ax = axes_of(figure)
    if chart in ('bar', 'box', 'box_violin'):
        expected_box_alpha = 0.65 * 0.35 if chart == 'box_violin' else 0.35
        assert ax.patches[0].get_alpha() == pytest.approx(expected_box_alpha)
    assert _replicate_lines(figure)[0].get_alpha() == pytest.approx(0.35)
    if chart in ('violin', 'box_violin'):
        expected_violin_alpha = 0.3 * 0.35 if chart == 'box_violin' else 0.35
        assert ax.collections[0].get_alpha() == pytest.approx(expected_violin_alpha)


def test_box_and_violin_are_drawn_together_for_each_sample(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset, PlotConfig(chart='box_violin'))

    assert len(axes_of(figure).patches) == len(simple_dataset.samples)
    assert len(axes_of(figure).collections) == len(simple_dataset.samples)


def test_violin_plot_displays_constant_sample_values_without_kde(simple_dataset: Dataset) -> None:
    dataset = replace(
        simple_dataset,
        samples=(Sample('Constant', 'A', (4.0, 4.0, 4.0)),),
    )
    figure = plot_dataset(dataset, PlotConfig(chart='violin', show_points=False))

    assert len(axes_of(figure).lines) == 1
    assert axes_of(figure).lines[0].get_ydata() == pytest.approx((4.0, 4.0))


def test_horizontal_box_plot_keeps_negative_data_in_view() -> None:
    dataset = Dataset(samples=(Sample('Negative', '', (-8.0, -5.0, -2.0)),), y_label='Value')
    figure = plot_dataset(dataset, PlotConfig(chart='box', orientation='horizontal'))

    low, high = axes_of(figure).get_xlim()
    assert low < -8.0
    assert high > -2.0


def test_cli_writes_a_combined_box_and_violin_graph(tmp_path: Path) -> None:
    output = tmp_path / 'combined.png'

    result = cli_main(['--input', str(INPUT_FILE), '--chart', 'box_violin', '--output', str(output)])

    assert result == 0
    assert output.is_file()
    assert output.stat().st_size > 0


def test_a_connected_series_is_drawn_in_its_own_colour(scatter_dataset: Dataset) -> None:
    """The line joining a series' points is that series' colour, not the next one along.

    The line was left to pick up the next colour off matplotlib's cycle, which is not the
    colour of the points it joins, so a traced series read as a different series from the one
    it was tracing.
    """
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', connect_points=True))
    figure.canvas.draw()
    for line in axes_of(figure).get_lines():
        assert colors.to_hex(line.get_color()) == colors.to_hex(line.get_markeredgecolor())


def test_two_connected_series_keep_different_colours(scatter_dataset: Dataset) -> None:
    """Matching the line to its points must not make every line the same colour."""
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', connect_points=True))
    figure.canvas.draw()
    drawn = [colors.to_hex(line.get_color()) for line in axes_of(figure).get_lines()]
    assert len(set(drawn)) == len(drawn)


def test_an_unconnected_series_is_left_without_a_line(scatter_dataset: Dataset) -> None:
    """The colour fix must not start drawing a line on a series that asked for none."""
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', connect_points=False))
    for line in axes_of(figure).get_lines():
        assert line.get_linestyle() == 'None'


def test_polynomial_fit_returns_a_confidence_band_and_equation() -> None:
    x_values = (0.0, 1.0, 2.0, 3.0, 4.0, 5.0)
    y_values = (0.0, 1.2, 3.9, 9.1, 15.8, 25.0)
    fit_95 = fit_polynomial(x_values, y_values, degree=2, confidence=0.95)
    fit_99 = fit_polynomial(x_values, y_values, degree=2, confidence=0.99)

    assert len(fit_95.x) == len(fit_95.y) == len(fit_95.lower) == len(fit_95.upper) == 200
    assert 'x^2' in fit_95.equation
    assert fit_95.lower[100] < fit_95.y[100] < fit_95.upper[100]
    assert fit_99.y[100] - fit_99.lower[100] > fit_95.y[100] - fit_95.lower[100]


def test_confidence_band_uses_student_t_critical_values() -> None:
    assert _student_t_critical(0.95, 10) == pytest.approx(2.22813885, rel=1e-7)


def test_scatter_curve_fits_draw_colored_bands_and_configured_equations(scatter_dataset: Dataset) -> None:
    figure = plot_dataset(
        scatter_dataset,
        PlotConfig(
            chart='scatter',
            curve_fit_enabled=True,
            curve_fit_show_confidence_bars=True,
            curve_fit_equation_position='top-left',
            curve_fit_equation_font='DejaVu Sans',
            curve_fit_equation_size=13,
        ),
    )
    ax = axes_of(figure)
    figure.canvas.draw()
    equations = [text for text in ax.texts if text.get_text().startswith('y =')]
    band_bounds = ax.collections[0].get_datalim(ax.transData)

    assert len(ax.collections) == 1
    assert ax.get_ylim()[0] <= band_bounds.y0
    assert ax.get_ylim()[1] >= band_bounds.y1
    assert len(equations) == 1
    assert equations[0].get_position() == pytest.approx((0.02, 0.98))
    assert equations[0].get_fontsize() == 13
    assert equations[0].get_fontfamily() == ['DejaVu Sans']
    assert any('S2: at least 3 points' in text.get_text() for text in ax.texts)


def test_confidence_band_can_be_limited_to_selected_series() -> None:
    dataset = Dataset(
        samples=(),
        series=(
            XYSeries(
                'S1',
                (XYPoint(0.0, 1.0), XYPoint(1.0, 2.0), XYPoint(2.0, 2.8), XYPoint(3.0, 4.1)),
            ),
            XYSeries(
                'S2',
                (XYPoint(0.0, 4.0), XYPoint(1.0, 5.2), XYPoint(2.0, 6.0), XYPoint(3.0, 7.3)),
            ),
        ),
    )
    figure = plot_dataset(
        dataset,
        PlotConfig(
            chart='scatter',
            curve_fit_enabled=True,
            curve_fit_show_confidence_bars=True,
            curve_fit_selected_only=True,
            curve_fit_selected_series=('S2',),
        ),
    )
    ax = axes_of(figure)
    fit_lines = [line for line in ax.lines if line.get_linestyle() == '--']
    equation_text = [text.get_text() for text in ax.texts if 'y =' in text.get_text()]

    assert len(ax.collections) == 1
    assert len(fit_lines) == 2
    assert tuple(ax.collections[0].get_facecolor()[0][:3]) == pytest.approx(colors.to_rgb(fit_lines[1].get_color()))
    assert len(equation_text) == 1
    assert equation_text[0].startswith('y = ')


def test_scatter_curve_fit_is_opt_in(scatter_dataset: Dataset) -> None:
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter'))

    assert len(axes_of(figure).collections) == 0
    assert not any(text.get_text().startswith('y =') for text in axes_of(figure).texts)


def test_scatter_curve_fit_hides_confidence_bars_by_default(scatter_dataset: Dataset) -> None:
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', curve_fit_enabled=True))
    ax = axes_of(figure)

    assert len(ax.collections) == 0
    assert len([line for line in ax.lines if line.get_linestyle() == '--']) == 1


def replicate_point_lines(figure: Figure, point_type: PointType = DEFAULT_POINT_TYPE) -> list[Line2D]:
    """Return the lines that draw a bar graph's replicate points.

    A bar graph also draws group band lines and the tick line along the bottom, none of which
    are points, so the ones that are are picked out by the marker the shape was drawn with.
    """
    figure.canvas.draw()
    marker = POINT_MARKERS[point_type]
    return [line for line in figure.axes[0].get_lines() if line.get_marker() == marker]


def test_the_replicate_points_are_the_colour_of_their_own_bar(simple_dataset: Dataset) -> None:
    """A replicate point draws no line, but it is still the colour of its bar."""
    figure = plot_dataset(simple_dataset, PlotConfig(show_points=True))
    figure.canvas.draw()
    points = replicate_point_lines(figure)
    bar_colors = [colors.to_hex(patch.get_facecolor()) for patch in bars_of(figure)]
    assert [colors.to_hex(line.get_color()) for line in points] == bar_colors


def test_the_default_point_is_a_round_open_one(scatter_dataset: Dataset) -> None:
    """Nothing chosen means the point is drawn as it always has been."""
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter'))
    figure.canvas.draw()
    line = axes_of(figure).get_lines()[0]
    assert line.get_marker() == POINT_MARKERS[DEFAULT_POINT_TYPE]
    assert colors.to_hex(line.get_markerfacecolor()) == POINT_FACE_HEX


@pytest.mark.parametrize('point_type', POINT_TYPES)
def test_every_point_type_is_drawn_on_a_scatter_plot(scatter_dataset: Dataset, point_type: str) -> None:
    """Each shape offered in the window reaches the points it was chosen for."""
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', point_type=point_type))
    figure.canvas.draw()
    assert axes_of(figure).get_lines()[0].get_marker() == POINT_MARKERS[point_type]


@pytest.mark.parametrize('point_type', POINT_TYPES)
def test_every_point_type_is_drawn_on_a_bar_graph(simple_dataset: Dataset, point_type: PointType) -> None:
    """A bar graph's replicate points take the shape too, not only a scatter plot's."""
    figure = plot_dataset(simple_dataset, PlotConfig(point_type=point_type))
    figure.canvas.draw()
    assert {line.get_marker() for line in replicate_point_lines(figure, point_type)} == {POINT_MARKERS[point_type]}


@pytest.mark.parametrize('point_type', sorted(SOLID_POINTS))
def test_a_shape_with_no_interior_is_filled(scatter_dataset: Dataset, point_type: str) -> None:
    """A cross or a star drawn open is two bare lines, so it is filled with the point colour."""
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', point_type=point_type))
    figure.canvas.draw()
    line = axes_of(figure).get_lines()[0]
    edge = colors.to_hex(line.get_markeredgecolor())
    assert colors.to_hex(line.get_markerfacecolor()) == edge


@pytest.mark.parametrize('point_type', sorted(set(POINT_TYPES) - set(SOLID_POINTS)))
def test_a_shape_with_an_interior_is_left_open(scatter_dataset: Dataset, point_type: str) -> None:
    """The shapes that have a centre keep the Prism look of a white middle."""
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', point_type=point_type))
    figure.canvas.draw()
    assert colors.to_hex(axes_of(figure).get_lines()[0].get_markerfacecolor()) == POINT_FACE_HEX


def test_two_series_can_be_told_apart_by_shape(scatter_dataset: Dataset) -> None:
    """A shape chosen for one series leaves every other series as it was.

    One shape for the whole plot cannot tell two series apart, which is the whole reason a
    series is allowed one of its own.
    """
    names = [series.name for series in scatter_dataset.series]
    figure = plot_dataset(
        scatter_dataset, PlotConfig(chart='scatter', point_types={names[0]: 'square'})
    )
    figure.canvas.draw()
    markers = [line.get_marker() for line in axes_of(figure).get_lines()]
    assert markers == [POINT_MARKERS['square'], POINT_MARKERS[DEFAULT_POINT_TYPE]]


def test_a_series_shape_beats_the_whole_graph_one(scatter_dataset: Dataset) -> None:
    """A series picked out of the graph keeps its shape when the graph's shape changes."""
    names = [series.name for series in scatter_dataset.series]
    figure = plot_dataset(
        scatter_dataset,
        PlotConfig(chart='scatter', point_type='triangle', point_types={names[0]: 'star'}),
    )
    figure.canvas.draw()
    markers = [line.get_marker() for line in axes_of(figure).get_lines()]
    assert markers == [POINT_MARKERS['star'], POINT_MARKERS['triangle']]


def test_a_series_with_no_shape_follows_the_graph(scatter_dataset: Dataset) -> None:
    """Setting the shape for the whole graph still reaches a series that claimed none."""
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', point_type='diamond'))
    figure.canvas.draw()
    assert {line.get_marker() for line in axes_of(figure).get_lines()} == {POINT_MARKERS['diamond']}


def test_a_series_shape_decides_whether_the_point_is_filled(scatter_dataset: Dataset) -> None:
    """The fill follows the shape that was resolved, not the shape the graph asked for.

    A graph set to an open round with one series picked out as a solid star is the case where
    a rule keyed off the global setting would fill or hollow the wrong one.
    """
    names = [series.name for series in scatter_dataset.series]
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', point_types={names[0]: 'star'}))
    figure.canvas.draw()
    star, other = axes_of(figure).get_lines()
    star_edge = colors.to_hex(star.get_markeredgecolor())
    assert colors.to_hex(star.get_markerfacecolor()) == star_edge
    assert colors.to_hex(other.get_markerfacecolor()) == POINT_FACE_HEX


def test_a_sample_can_have_a_point_shape_of_its_own(simple_dataset: Dataset) -> None:
    """A bar graph's replicate points take a shape per sample, as hatch and outline do."""
    name = simple_dataset.samples[0].name
    figure = plot_dataset(simple_dataset, PlotConfig(point_types={name: 'diamond'}))
    figure.canvas.draw()
    drawn = {line.get_marker() for line in replicate_point_lines(figure, 'diamond')}
    assert drawn == {POINT_MARKERS['diamond']}


def test_the_whole_graph_shape_reaches_a_bar_sample_with_none_of_its_own(
    simple_dataset: Dataset,
) -> None:
    """A sample that claimed no shape follows the graph's, as every other setting does."""
    figure = plot_dataset(simple_dataset, PlotConfig(point_type='triangle'))
    figure.canvas.draw()
    drawn = {line.get_marker() for line in replicate_point_lines(figure, 'triangle')}
    assert drawn == {POINT_MARKERS['triangle']}


def plot_title_of(figure: Figure) -> Text | None:
    """Return the text artist holding the plot title, or ``None`` when there is no title.

    The title is drawn in figure coordinates rather than as the axes title, so that raising
    the plot to make room for a legend cannot push the title off the top of the figure with
    it. It is therefore found among the figure's own texts rather than on the axes.
    """
    return next((text for text in figure.texts if text.get_text()), None)


def sample_label_rotations(figure: Figure, dataset: Dataset) -> set[float]:
    """Return the angles the sample names along an axis are drawn at.

    The legend carries the same names at the legend size, so its entries are set aside
    rather than being read as the labels under the bars. Legend entries also report a stale
    position before the figure is drawn, so the figure is drawn here for the caller.
    """
    figure.canvas.draw()
    legends = [axes.get_legend() for axes in figure.axes]
    in_legend = {id(text) for legend in legends if legend is not None for text in legend.get_texts()}
    wanted = {sample.name for sample in dataset.samples}
    return {
        round(text.get_rotation(), 1)
        for text in figure.findobj(Text)
        if text.get_text() in wanted and id(text) not in in_legend and text.get_window_extent().height > 5
    }


@pytest.mark.parametrize('chart', ('bar', 'box', 'violin', 'box_violin'))
def test_summary_sample_names_are_turned_45_degrees_by_default(simple_dataset: Dataset, chart: str) -> None:
    """Summary charts turn sample labels by default while explicit settings can override them."""
    assert sample_label_rotations(plot_dataset(simple_dataset, PlotConfig(chart=chart)), simple_dataset) == {45.0}


def test_summary_sample_names_can_be_upright_when_requested(simple_dataset: Dataset) -> None:
    """An explicit zero angle still leaves summary sample labels upright."""
    assert sample_label_rotations(
        plot_dataset(simple_dataset, PlotConfig(label_rotation=0.0)),
        simple_dataset,
    ) == {0.0}


def test_scatter_numeric_ticks_remain_upright_by_default(scatter_dataset: Dataset) -> None:
    """The summary-label default never turns scatter plot numeric ticks."""
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter'))
    figure.canvas.draw()
    assert {tick.get_rotation() for tick in axes_of(figure).get_xticklabels()} == {0.0}


@pytest.mark.parametrize('rotation', [45, 90, -45, 180])
def test_the_sample_names_can_be_turned(simple_dataset: Dataset, rotation: int) -> None:
    """The angle asked for is the angle the names are drawn at."""
    figure = plot_dataset(simple_dataset, PlotConfig(label_rotation=rotation))
    expected = rotation % 360
    assert sample_label_rotations(figure, simple_dataset) == {float(expected)}


def test_a_turned_name_stays_under_its_own_bar(simple_dataset: Dataset) -> None:
    """A turned label is anchored at its tick, so it leans away from its neighbour."""
    figure = plot_dataset(simple_dataset, PlotConfig(label_rotation=45))
    figure.canvas.draw()
    labels = [
        text
        for text in figure.findobj(Text)
        if text.get_text() in {sample.name for sample in simple_dataset.samples}
        and text.get_window_extent().height > 5
        and text.get_rotation() == 45.0
    ]
    assert labels
    assert {label.get_horizontalalignment() for label in labels} == {'right'}


def test_turning_the_names_gives_the_plot_more_room_at_the_bottom(simple_dataset: Dataset) -> None:
    """Turned names reach further down, so the plot has to start higher up."""
    upright_figure = plot_dataset(simple_dataset, PlotConfig(label_rotation=0))
    turned_figure = plot_dataset(simple_dataset, PlotConfig(label_rotation=90))
    upright = axes_bounds_inches(upright_figure)[1]
    turned = axes_bounds_inches(turned_figure)[1]
    assert upright == pytest.approx(BOTTOM_MARGIN * 4.8)
    assert turned > upright


def test_a_horizontal_graph_turns_its_names_too(simple_dataset: Dataset) -> None:
    """The setting means the same thing whichever way round the graph is drawn."""
    figure = plot_dataset(simple_dataset, PlotConfig(label_rotation=90, orientation='horizontal'))
    assert sample_label_rotations(figure, simple_dataset) == {90.0}


def test_a_scatter_x_label_can_be_replaced(scatter_dataset: Dataset) -> None:
    """An x axis title is drawn for a scatter plot, which is what has a real x axis."""
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', x_label_override='Amount added'))
    assert axes_of(figure).get_xlabel() == 'Amount added'


def test_a_blank_scatter_x_label_keeps_the_sheets(scatter_dataset: Dataset) -> None:
    """An emptied field means "name it after the sheet", not "draw no label at all"."""
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', x_label_override=None))
    assert axes_of(figure).get_xlabel() == scatter_dataset.x_label


def test_a_bar_graph_draws_no_x_label(simple_dataset: Dataset) -> None:
    """A bar graph names its samples along that axis instead of labelling it."""
    assert axes_of(plot_dataset(simple_dataset, PlotConfig(label_rotation=45))).get_xlabel() == ''


def sample_label_size(figure: Figure, dataset: Dataset) -> float:
    """Return the text size of the sample names a bar graph writes along the bottom.

    A bar graph draws no x ticks on its own axis, so the names go on a secondary axis that
    is not in ``figure.axes``. They are still the x axis labels as far as a reader is
    concerned, which is the text the x axis text size is meant to change. The legend is
    written with the same names at the legend size, so its entries are set aside rather
    than being mistaken for the labels along the bottom.
    """
    legends = [axes.get_legend() for axes in figure.axes]
    in_legend = {id(text) for legend in legends if legend is not None for text in legend.get_texts()}
    wanted = {sample.name for sample in dataset.samples}
    sizes = {
        text.get_fontsize()
        for text in figure.findobj(Text)
        if text.get_text() in wanted and id(text) not in in_legend
    }
    assert len(sizes) == 1, f'expected every sample name in one size, found {sizes}'
    return sizes.pop()


@pytest.fixture
def scatter_dataset() -> Dataset:
    """Return a sheet of paired x and y values, which is what a scatter plot is drawn from."""
    return Dataset(
        samples=(),
        series=(
            XYSeries('S1', (XYPoint(1.0, 10.0, 1), XYPoint(2.0, 12.0, 2), XYPoint(4.0, 15.0, 3))),
            XYSeries('S2', (XYPoint(1.0, 5.0, 1), XYPoint(2.0, 6.5, 2))),
        ),
        x_label='Dose',
        y_label='Response',
    )


@pytest.mark.parametrize(
    ('unit', 'locator_type'),
    [
        ('minutes', mdates.MinuteLocator),
        ('hours', mdates.HourLocator),
        ('days', mdates.DayLocator),
        ('weeks', mdates.DayLocator),
        ('months', mdates.MonthLocator),
        ('years', mdates.YearLocator),
    ],
)
def test_datetime_scatter_axis_applies_limits_and_unit_ticks(
    unit: TimeAxisUnit,
    locator_type: type[mdates.DateLocator],
) -> None:
    start = datetime(2024, 1, 1)
    end = datetime(2024, 2, 1)
    dataset = Dataset(
        samples=(),
        series=(XYSeries('S1', (XYPoint(start, 1.0), XYPoint(datetime(2024, 1, 15), 2.0))),),
        x_label='Time',
        y_label='Response',
    )

    figure = plot_dataset(
        dataset,
        PlotConfig(
            chart='scatter',
            x_axis_datetime=True,
            x_start=start,
            x_end=end,
            x_time_step=2,
            x_time_unit=unit,
            minor_ticks=True,
        ),
    )
    axes = axes_of(figure)
    figure.canvas.draw()

    assert axes.get_xlim() == pytest.approx((mdates.date2num(start), mdates.date2num(end)))
    assert isinstance(axes.xaxis.get_major_locator(), locator_type)


@pytest.mark.parametrize(
    ('config', 'bound'),
    [
        (PlotConfig(chart='scatter', x_axis_datetime=True, x_start=datetime(2024, 1, 5)), 'left'),
        (PlotConfig(chart='scatter', x_axis_datetime=True, x_end=datetime(2024, 1, 20)), 'right'),
    ],
)
def test_datetime_scatter_axis_accepts_one_sided_limits(
    config: PlotConfig,
    bound: str,
) -> None:
    dataset = Dataset(
        samples=(),
        series=(XYSeries('S1', (XYPoint(datetime(2024, 1, 10), 1.0), XYPoint(datetime(2024, 1, 15), 2.0))),),
        x_label='Time',
        y_label='Response',
    )

    low, high = axes_of(plot_dataset(dataset, config)).get_xlim()

    if bound == 'left':
        assert low == pytest.approx(mdates.date2num(datetime(2024, 1, 5)))
        assert high > low
    else:
        assert high == pytest.approx(mdates.date2num(datetime(2024, 1, 20)))
        assert low < high


def test_axis_lengths_stay_fixed_as_decorations_expand_the_figure(
    simple_dataset: Dataset,
    scatter_dataset: Dataset,
) -> None:
    """Titles, legends, axis labels, group bands and right-side labels use outer space."""
    cases = (
        (
            simple_dataset,
            PlotConfig(show_legend=False),
            PlotConfig(
                title='Experiment',
                show_legend=True,
                legend_position='right',
                grouped_layout=True,
                label_rotation=45,
            ),
        ),
        (
            simple_dataset,
            PlotConfig(orientation='horizontal', show_legend=False),
            PlotConfig(
                orientation='horizontal',
                title='Experiment',
                show_legend=True,
                legend_position='right',
                grouped_layout=True,
            ),
        ),
        (
            scatter_dataset,
            PlotConfig(chart='scatter', show_legend=False),
            PlotConfig(
                chart='scatter',
                title='Experiment',
                show_legend=True,
                legend_position='right',
                point_labels=True,
                label_series=('S1',),
            ),
        ),
    )
    for dataset, plain_config, decorated_config in cases:
        plain = plot_dataset(dataset, plain_config)
        decorated = plot_dataset(dataset, decorated_config)

        assert axes_size_cm(plain) == pytest.approx((9.0, 8.0))
        assert axes_size_cm(decorated) == pytest.approx((9.0, 8.0))
        assert decorated.get_size_inches() == pytest.approx(plain.get_size_inches())


def test_axis_lengths_can_be_set_independently(simple_dataset: Dataset) -> None:
    figure = plot_dataset(
        simple_dataset,
        PlotConfig(x_axis_length_cm=11.5, y_axis_length_cm=6.25),
    )
    assert axes_size_cm(figure) == pytest.approx((11.5, 6.25))


def test_changing_axis_lengths_changes_canvas_by_the_same_fixed_margins(simple_dataset: Dataset) -> None:
    standard = plot_dataset(simple_dataset)
    larger_axes = plot_dataset(simple_dataset, PlotConfig(x_axis_length_cm=12, y_axis_length_cm=10))

    assert larger_axes.get_size_inches()[0] - standard.get_size_inches()[0] == pytest.approx(3 / 2.54)
    assert larger_axes.get_size_inches()[1] - standard.get_size_inches()[1] == pytest.approx(2 / 2.54)


def test_adding_data_does_not_change_the_canvas_size(simple_dataset: Dataset) -> None:
    empty = replace(simple_dataset, samples=())
    expanded = replace(
        simple_dataset,
        samples=tuple(
            Sample(f'Sample {index}', 'A' if index < 6 else 'B', (10.0 + index, 12.0 + index))
            for index in range(12)
        ),
    )
    blank_figure = plot_dataset(empty)
    standard_figure = plot_dataset(simple_dataset)
    expanded_figure = plot_dataset(expanded, PlotConfig(title='Experiment'))

    assert blank_figure.get_size_inches() == pytest.approx(standard_figure.get_size_inches())
    assert expanded_figure.get_size_inches() == pytest.approx(standard_figure.get_size_inches())
    expanded_figure.canvas.draw()
    legend = axes_of(expanded_figure).get_legend()
    title = plot_title_of(expanded_figure)
    assert legend is not None and title is not None
    assert legend.get_window_extent().y1 <= expanded_figure.bbox.height
    assert title.get_window_extent().y1 <= expanded_figure.bbox.height
    assert title.get_window_extent().y0 >= legend.get_window_extent().y1


def test_invalid_axis_lengths_are_rejected(simple_dataset: Dataset) -> None:
    with pytest.raises(ValueError, match='X axis length'):
        plot_dataset(simple_dataset, PlotConfig(x_axis_length_cm=0.0))
    with pytest.raises(ValueError, match='Y axis length'):
        plot_dataset(simple_dataset, PlotConfig(y_axis_length_cm=float('inf')))


def test_layout_gives_every_bar_a_position(simple_dataset: Dataset) -> None:
    layout = compute_layout(simple_dataset.samples, simple_dataset.groups)
    assert len(layout.centers) == 3
    assert len(layout.groups) == 2
    assert all(a < b for a, b in zip(layout.centers, layout.centers[1:], strict=False))


def test_all_bars_share_uniform_spacing(simple_dataset: Dataset) -> None:
    """Spacing must not depend on grouping, which is what removes the empty slots."""
    layout = compute_layout(simple_dataset.samples, simple_dataset.groups)
    gaps = [b - a for a, b in zip(layout.centers, layout.centers[1:], strict=False)]
    assert gaps == pytest.approx([gaps[0]] * len(gaps))


@pytest.fixture
def nested_dataset() -> Dataset:
    """Two groups of three conditions each, the shape of a nested bar graph."""
    return Dataset(
        samples=(
            Sample('20-30', 'Women', (35.0, 40.0)),
            Sample('31-40', 'Women', (45.0, 50.0)),
            Sample('41-50', 'Women', (55.0, 60.0)),
            Sample('20-30', 'Men', (60.0, 65.0)),
            Sample('31-40', 'Men', (70.0, 75.0)),
            Sample('41-50', 'Men', (80.0, 85.0)),
        ),
        y_label='% owning a car',
    )


def _gaps(centers: tuple[float, ...]) -> list[float]:
    return [b - a for a, b in itertools.pairwise(centers)]


def test_grouping_leaves_a_wider_gap_at_the_group_boundary(nested_dataset: Dataset) -> None:
    """Prism marks the boundary between groups with more room than it leaves inside them."""
    layout = compute_layout(nested_dataset.samples, nested_dataset.groups, grouped=True)
    gaps = _gaps(layout.centers)
    assert gaps[2] > gaps[0]
    assert gaps[2] - gaps[0] == pytest.approx(INTER_GROUP_GAP)
    # The two bars inside a group keep the ordinary gap.
    assert gaps[0] == pytest.approx(gaps[1])


def test_grouping_changes_nothing_when_it_is_off(nested_dataset: Dataset) -> None:
    """The default layout must be exactly the flat spacing that was there before."""
    plain = compute_layout(nested_dataset.samples, nested_dataset.groups)
    assert _gaps(plain.centers) == pytest.approx([BAR_WIDTH + BAR_GAP] * 5)


def test_grouping_never_changes_the_order_of_the_bars(nested_dataset: Dataset) -> None:
    """Grouping is a visual separation only; it must not reorder anything."""
    layout = compute_layout(nested_dataset.samples, nested_dataset.groups, grouped=True)
    assert len(layout.centers) == len(nested_dataset.samples)
    assert list(layout.centers) == sorted(layout.centers)


def test_grouped_spans_still_cover_exactly_their_own_bars(nested_dataset: Dataset) -> None:
    """The band lines have to follow the bars once the spacing changes."""
    layout = compute_layout(nested_dataset.samples, nested_dataset.groups, grouped=True)
    first, second = layout.groups
    assert first.left == pytest.approx(layout.centers[0] - BAR_WIDTH / 2)
    assert first.right == pytest.approx(layout.centers[2] + BAR_WIDTH / 2)
    assert second.left == pytest.approx(layout.centers[3] - BAR_WIDTH / 2)
    assert second.right == pytest.approx(layout.centers[5] + BAR_WIDTH / 2)


def test_grouped_bounds_still_enclose_every_bar(nested_dataset: Dataset) -> None:
    """The x limits keep the same padding around the outermost bars as the flat layout."""
    flat = compute_layout(nested_dataset.samples, nested_dataset.groups)
    grouped = compute_layout(nested_dataset.samples, nested_dataset.groups, grouped=True)
    assert grouped.left - grouped.centers[0] == pytest.approx(flat.left - flat.centers[0])
    assert grouped.centers[-1] - grouped.right == pytest.approx(flat.centers[-1] - flat.right)


def test_the_legend_names_every_group_once(nested_dataset: Dataset) -> None:
    """A repeated condition would otherwise be listed as many times as it appears."""
    figure = plot_dataset(nested_dataset, PlotConfig(grouped_layout=True))
    labels = [text.get_text() for text in figure.axes[0].get_legend().get_texts()]
    assert labels == ['Women', 'Men']


def test_ungrouped_samples_are_not_drawn_as_a_group_or_lost_from_legend() -> None:
    dataset = Dataset(
        samples=(
            Sample('A1', 'Group A', (1.0, 2.0)),
            Sample('A2', 'Group A', (2.0, 3.0)),
            Sample('Solo 1', '', (3.0, 4.0)),
            Sample('Solo 2', '', (4.0, 5.0)),
        )
    )
    figure = plot_dataset(dataset, PlotConfig(grouped_layout=True, color_by='group'))
    labels = [text.get_text() for text in figure.axes[0].get_legend().get_texts()]
    bar_colors = [to_hex(patch.get_facecolor()) for patch in bars_of(figure)]
    layout = compute_layout(dataset.samples, dataset.groups, grouped=True)

    assert labels == ['Group A', 'Solo 1', 'Solo 2']
    assert bar_colors[0] == bar_colors[1]
    assert bar_colors[2] != bar_colors[3]
    assert len(layout.groups) == 1
    assert layout.groups[0].name == 'Group A'
    assert _gaps(layout.centers) == pytest.approx([BAR_WIDTH + BAR_GAP] * 3)


def test_the_legend_names_every_sample_when_not_grouped(nested_dataset: Dataset) -> None:
    figure = plot_dataset(nested_dataset)
    labels = [text.get_text() for text in figure.axes[0].get_legend().get_texts()]
    assert labels == ['20-30', '31-40', '41-50', '20-30', '31-40', '41-50']


def test_a_group_legend_swatch_carries_the_group_colour(nested_dataset: Dataset) -> None:
    figure = plot_dataset(nested_dataset, PlotConfig(grouped_layout=True, color_by='group'))
    swatches = figure.axes[0].get_legend().legend_handles
    bar_colors = [to_hex(patch.get_facecolor()) for patch in bars_of(figure)]
    assert [to_hex(handle.get_facecolor()) for handle in swatches] == [bar_colors[0], bar_colors[3]]


def test_the_drawn_gap_matches_the_requested_layout(nested_dataset: Dataset) -> None:
    """The bar patches themselves have to sit where the layout said they would."""
    plain = plot_dataset(nested_dataset, PlotConfig(error_kind='none'))
    grouped = plot_dataset(nested_dataset, PlotConfig(grouped_layout=True, error_kind='none'))
    plain_gaps = _gaps(tuple(patch.get_x() for patch in bars_of(plain)))
    grouped_gaps = _gaps(tuple(patch.get_x() for patch in bars_of(grouped)))
    assert grouped_gaps[2] - plain_gaps[2] == pytest.approx(INTER_GROUP_GAP)


def test_bars_never_reach_into_a_neighbouring_group() -> None:
    """A group with many conditions must not push the next group away."""
    many = (*(Sample(f'c{i}', 'A', (1.0, 2.0)) for i in range(6)), Sample('only', 'B', (3.0, 4.0)))
    dataset = Dataset(samples=many, y_label='v')
    layout = compute_layout(dataset.samples, dataset.groups)
    assert layout.centers[-1] - layout.centers[-2] == pytest.approx(layout.centers[1] - layout.centers[0])


def test_group_spans_cover_exactly_their_bars(simple_dataset: Dataset) -> None:
    layout = compute_layout(simple_dataset.samples, simple_dataset.groups)
    first, second = layout.groups
    assert first.name == 'A'
    assert not first.is_single
    assert first.left == pytest.approx(layout.centers[0] - layout.width / 2)
    assert first.right == pytest.approx(layout.centers[1] + layout.width / 2)
    # Group B holds one bar, so it gets no name and therefore no band to draw.
    assert second.name == ''
    assert second.is_single
    assert second.left == pytest.approx(layout.centers[2] - layout.width / 2)
    assert second.right == pytest.approx(layout.centers[2] + layout.width / 2)


def test_group_span_center_is_the_midpoint(simple_dataset: Dataset) -> None:
    layout = compute_layout(simple_dataset.samples, simple_dataset.groups)
    for span in layout.groups:
        assert span.center == pytest.approx((span.left + span.right) / 2)


def test_only_a_group_of_several_gets_a_line_and_a_name(simple_dataset: Dataset) -> None:
    """A group of one is not drawn, even when its bar carries a different name."""
    figure = plot_dataset(simple_dataset)
    ax = axes_of(figure)
    assert [text.get_text() for text in ax.texts] == ['A']
    assert len(band_lines(ax)) == 1


def bars_of(figure: Figure) -> list:
    """Return the drawn bar patches in plotting order."""
    return list(axes_of(figure).containers[0])


def test_each_bar_keeps_its_own_outline_colour(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset, PlotConfig(edge_colors={'42C': '#ff0000', 'Other': '#00ff00'}))
    assert [to_hex(patch.get_edgecolor()) for patch in bars_of(figure)] == [
        BAR_EDGE,
        '#ff0000',
        '#00ff00',
    ]


def test_bars_default_to_the_shared_outline_colour(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset)
    assert {to_hex(patch.get_edgecolor()) for patch in bars_of(figure)} == {BAR_EDGE}


def test_each_bar_keeps_its_own_hatch(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset, PlotConfig(hatches={'42C': '//', 'Other': 'xx'}))
    assert [patch.get_hatch() for patch in bars_of(figure)] == ['', '//', 'xx']


def test_bars_have_no_hatch_by_default(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset)
    assert {patch.get_hatch() for patch in bars_of(figure)} == {''}


def test_lines_use_the_default_thickness(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset)
    axes = axes_of(figure)
    assert {patch.get_linewidth() for patch in bars_of(figure)} == {DEFAULT_LINE_WIDTH}
    assert axes.spines['left'].get_linewidth() == pytest.approx(DEFAULT_LINE_WIDTH)
    assert axes.spines['bottom'].get_linewidth() == pytest.approx(DEFAULT_LINE_WIDTH)


def test_the_bar_thickness_reaches_every_bar_line(simple_dataset: Dataset) -> None:
    """The outlines, the error bars and the group band are all part of the bar graph."""
    figure = plot_dataset(simple_dataset, PlotConfig(bar_line_width=2.5))
    figure.canvas.draw()
    axes = axes_of(figure)
    assert {patch.get_linewidth() for patch in bars_of(figure)} == {2.5}
    assert {line.get_linewidth() for line in band_lines(axes)} == {2.5}
    error_bars = [collection for collection in axes.collections if isinstance(collection, LineCollection)]
    assert error_bars, 'the error bars are drawn as a line collection'
    for collection in error_bars:
        assert set(collection.get_linewidth()) == {2.5}


def test_the_axis_thickness_reaches_the_axis_lines(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset, PlotConfig(axis_line_width=3.0))
    figure.canvas.draw()
    axes = axes_of(figure)
    assert axes.spines['left'].get_linewidth() == pytest.approx(3.0)
    assert axes.spines['bottom'].get_linewidth() == pytest.approx(3.0)


def test_the_axis_thickness_also_thickens_the_tick_marks(simple_dataset: Dataset) -> None:
    """Prism draws the axis line and its ticks as one unit, so they move together."""
    figure = plot_dataset(simple_dataset, PlotConfig(axis_line_width=3.0))
    figure.canvas.draw()
    ticks = axes_of(figure).yaxis.get_major_ticks()
    assert ticks
    assert {tick._width for tick in ticks} == {3.0}


def test_the_two_thicknesses_are_independent(simple_dataset: Dataset) -> None:
    """Changing one must not drag the other along with it."""
    figure = plot_dataset(simple_dataset, PlotConfig(axis_line_width=3.0, bar_line_width=2.5))
    figure.canvas.draw()
    axes = axes_of(figure)
    assert axes.spines['left'].get_linewidth() == pytest.approx(3.0)
    assert {patch.get_linewidth() for patch in bars_of(figure)} == {2.5}


def test_the_axis_thickness_leaves_the_bars_alone(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset, PlotConfig(axis_line_width=4.0))
    assert {patch.get_linewidth() for patch in bars_of(figure)} == {DEFAULT_LINE_WIDTH}


@pytest.mark.parametrize(
    ('chart', 'orientation', 'dataset_fixture'),
    (
        ('bar', 'vertical', 'simple'),
        ('bar', 'horizontal', 'simple'),
        ('scatter', 'vertical', 'scatter'),
    ),
)
def test_reference_lines_are_styled_in_data_coordinates(
    request: pytest.FixtureRequest,
    chart: str,
    orientation: str,
    dataset_fixture: str,
) -> None:
    dataset = request.getfixturevalue(f'{dataset_fixture}_dataset')
    lines = (
        ReferenceLine('horizontal', 25.0, '--', '#123456', 2.5, 0.4),
        ReferenceLine('vertical', 1.25, ':', '#654321', 3.0),
    )
    figure = plot_dataset(
        dataset,
        PlotConfig(chart=chart, orientation=orientation, reference_lines=lines),
    )
    axes = axes_of(figure)
    horizontal = next(line for line in axes.lines if list(line.get_ydata()) == [25.0, 25.0])
    vertical = next(line for line in axes.lines if list(line.get_xdata()) == [1.25, 1.25])
    assert horizontal.get_linestyle() == '--'
    assert horizontal.get_linewidth() == pytest.approx(2.5)
    assert to_hex(horizontal.get_color()) == '#123456'
    assert horizontal.get_alpha() == pytest.approx(0.4)
    assert vertical.get_linestyle() == ':'
    assert vertical.get_linewidth() == pytest.approx(3.0)
    assert to_hex(vertical.get_color()) == '#654321'


@pytest.mark.parametrize('chart', ('bar', 'scatter'))
def test_reference_lines_do_not_expand_data_limits(
    request: pytest.FixtureRequest,
    chart: str,
) -> None:
    dataset = request.getfixturevalue('simple_dataset' if chart == 'bar' else 'scatter_dataset')
    baseline = axes_of(plot_dataset(dataset, PlotConfig(chart=chart)))
    figure = plot_dataset(
        dataset,
        PlotConfig(
            chart=chart,
            reference_lines=(
                ReferenceLine('horizontal', 10_000.0),
                ReferenceLine('vertical', 10_000.0),
            ),
        ),
    )
    axes = axes_of(figure)
    assert axes.get_xlim() == pytest.approx(baseline.get_xlim())
    assert axes.get_ylim() == pytest.approx(baseline.get_ylim())


def test_merging_groups_draws_one_band(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset, PlotConfig(group_overrides={'Other': 'A'}))
    ax = axes_of(figure)
    assert [text.get_text() for text in ax.texts] == ['A']
    assert len(band_lines(ax)) == 1


def test_a_merged_group_keeps_its_own_name(simple_dataset: Dataset) -> None:
    """A group named by the user is never a bar name, so it must still be printed."""
    figure = plot_dataset(simple_dataset, PlotConfig(group_overrides={'Control': 'Zed', '42C': 'Zed'}))
    # Group B is left holding a single bar, so it is no longer drawn at all.
    assert [text.get_text() for text in axes_of(figure).texts] == ['Zed']


def test_splitting_a_group_draws_the_new_group_when_it_holds_several(simple_dataset: Dataset) -> None:
    """Two samples in the new group keep it visible, and the emptied old group drops away."""
    figure = plot_dataset(simple_dataset, PlotConfig(group_overrides={'42C': 'Solo', 'Other': 'Solo'}))
    # 'Control' is left alone in group A, so A is now a group of one and is not drawn.
    assert [text.get_text() for text in axes_of(figure).texts] == ['Solo']


@pytest.mark.parametrize(
    ('chart', 'orientation'),
    (('bar', 'vertical'), ('box', 'vertical'), ('violin', 'vertical'), ('bar', 'horizontal')),
)
def test_group_names_clear_rotated_sample_labels(
    simple_dataset: Dataset,
    chart: str,
    orientation: Orientation,
) -> None:
    """The group band sits below angled sample names and remains inside the figure."""
    samples = tuple(
        replace(sample, name=f'{sample.name} condition with a long label')
        for sample in simple_dataset.samples
    )
    dataset = replace(simple_dataset, samples=samples)
    figure = plot_dataset(
        dataset,
        PlotConfig(chart=chart, orientation=orientation, grouped_layout=True, show_legend=False),
    )
    figure.canvas.draw()

    sample_names = {sample.name for sample in samples}
    sample_labels = [
        text
        for text in figure.findobj(Text)
        if text.get_text() in sample_names and text.get_rotation() == 45.0
    ]
    group_labels = axes_of(figure).texts
    assert sample_labels
    assert group_labels
    for group_label in group_labels:
        group_bounds = group_label.get_window_extent()
        assert group_bounds.y0 >= figure.bbox.y0
        assert all(not group_bounds.overlaps(label.get_window_extent()) for label in sample_labels)


def test_merging_leaves_no_stray_group_name(simple_dataset: Dataset) -> None:
    """Every bar ends up in the merged group, so that is the only name printed."""
    figure = plot_dataset(
        simple_dataset,
        PlotConfig(group_overrides={'Control': 'Zed', '42C': 'Zed', 'Other': 'Zed'}),
    )
    assert [text.get_text() for text in axes_of(figure).texts] == ['Zed']


def test_splitting_a_group_down_to_one_hides_it(simple_dataset: Dataset) -> None:
    """Once the new group holds a single bar it stops being a group worth drawing."""
    figure = plot_dataset(simple_dataset, PlotConfig(group_overrides={'Other': 'Solo'}))
    assert [text.get_text() for text in axes_of(figure).texts] == ['A']


def test_group_overrides_do_not_change_the_dataset(simple_dataset: Dataset) -> None:
    plot_dataset(simple_dataset, PlotConfig(group_overrides={'Other': 'A'}))
    assert {sample.name: sample.group for sample in simple_dataset.samples}['Other'] == 'B'


def test_y_max_sets_the_top_of_the_axis(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset, PlotConfig(y_max=250.0))
    assert axes_of(figure).get_ylim() == (0.0, 250.0)


def test_y_min_raises_the_baseline(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset, PlotConfig(y_min=10.0, y_max=100.0))
    assert axes_of(figure).get_ylim() == (10.0, 100.0)


def test_a_blank_axis_setting_keeps_the_automatic_range(simple_dataset: Dataset) -> None:
    default = axes_of(plot_dataset(simple_dataset)).get_ylim()
    assert axes_of(plot_dataset(simple_dataset, PlotConfig(y_max=None, y_min=None))).get_ylim() == default


def test_y_major_step_sets_the_tick_spacing(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset, PlotConfig(y_max=100.0, y_major_step=25.0))
    ticks = [tick for tick in axes_of(figure).get_yticks() if 0 <= tick <= 100]
    assert ticks == pytest.approx([0.0, 25.0, 50.0, 75.0, 100.0])


def test_the_y_label_can_be_replaced(simple_dataset: Dataset) -> None:
    assert axes_of(plot_dataset(simple_dataset, PlotConfig(y_label='Yield'))).get_ylabel() == 'Yield'


def test_a_blank_y_label_falls_back_to_the_sheet(simple_dataset: Dataset) -> None:
    """An emptied field means "use the sheet's title", not "draw no title at all"."""
    assert axes_of(plot_dataset(simple_dataset, PlotConfig(y_label=''))).get_ylabel() == 'Value'


def test_no_override_keeps_the_sheet_label(simple_dataset: Dataset) -> None:
    assert axes_of(plot_dataset(simple_dataset)).get_ylabel() == 'Value'


def test_font_sizes_are_applied(simple_dataset: Dataset) -> None:
    figure = plot_dataset(
        simple_dataset,
        PlotConfig(title='T', font_size=15, y_label_size=17, title_size=19, legend_size=11),
    )
    ax = axes_of(figure)
    assert ax.yaxis.get_ticklabels()[0].get_fontsize() == 15.0
    assert ax.yaxis.label.get_fontsize() == 17.0
    title = plot_title_of(figure)
    assert title is not None
    assert title.get_fontsize() == 19.0
    legend = ax.get_legend()
    assert legend is not None
    assert legend.get_texts()[0].get_fontsize() == 11.0


def test_the_title_is_drawn_inside_the_figure(simple_dataset: Dataset) -> None:
    """A title pushed past the top of the figure is drawn but never seen.

    The title used to sit at a fixed distance above the axes, which put it outside the
    canvas: the graph showed a legend and no title at all, and only a saved file grew to
    include it.
    """
    figure = plot_dataset(simple_dataset, PlotConfig(title='Growth rate'))
    figure.canvas.draw()
    title = plot_title_of(figure)
    assert title is not None
    box = title.get_window_extent()
    assert title.get_text() == 'Growth rate'
    assert box.y0 >= 0 and box.y1 <= figure.bbox.height


def test_the_title_is_centred_above_the_graph(simple_dataset: Dataset) -> None:
    """The default is a centred title, which is where a reader looks for it."""
    figure = plot_dataset(simple_dataset, PlotConfig(title='Growth rate'))
    figure.canvas.draw()
    title = plot_title_of(figure)
    assert title is not None
    box = title.get_window_extent()
    position = axes_of(figure).get_position()
    assert (box.x0 + box.x1) / 2 == pytest.approx((position.x0 + position.x1) / 2 * figure.bbox.width, abs=2)


def test_a_title_sits_just_above_the_plot_without_a_legend(
    simple_dataset: Dataset,
    scatter_dataset: Dataset,
) -> None:
    """Hiding the legend leaves the title above the plot, not at the canvas edge."""
    cases = (
        (simple_dataset, PlotConfig(title='Growth rate', show_legend=False)),
        (scatter_dataset, PlotConfig(chart='scatter', title='Dose response', show_legend=False)),
    )
    for dataset, config in cases:
        figure = plot_dataset(dataset, config)
        figure.canvas.draw()
        title = plot_title_of(figure)
        assert title is not None
        gap_inches = (title.get_window_extent().y0 - axes_of(figure).get_window_extent().y1) / figure.dpi
        assert 0 <= gap_inches <= 0.15


@pytest.mark.parametrize('shown', [True, False])
def test_the_title_fits_above_or_below_a_legend(simple_dataset: Dataset, shown: bool) -> None:
    """With or without a legend in the way, the title stays on the canvas.

    Clearing the legend is what the title has to do when there is one, and a plot that has
    given up the legend band has room to spare, so both cases have to hold.
    """
    figure = plot_dataset(simple_dataset, PlotConfig(title='Growth rate', show_legend=shown))
    figure.canvas.draw()
    title = plot_title_of(figure)
    assert title is not None
    assert title.get_window_extent().y1 <= figure.bbox.height


def test_a_title_does_not_land_on_top_of_the_legend(simple_dataset: Dataset) -> None:
    """The two share the band above the plot, so one of them has to be above the other."""
    figure = plot_dataset(simple_dataset, PlotConfig(title='Growth rate'))
    figure.canvas.draw()
    legend = axes_of(figure).get_legend()
    title = plot_title_of(figure)
    assert legend is not None and title is not None
    title_box = title.get_window_extent()
    legend_box = legend.get_window_extent()
    assert not (title_box.y0 < legend_box.y1 and title_box.x0 < legend_box.x1 and title_box.x1 > legend_box.x0)


def test_a_title_clears_a_legend_that_wraps_onto_a_second_row() -> None:
    """A legend long enough to wrap is taller, and the title has to clear that too.

    The band the plot gives up grows with the legend, and the title is placed above whatever
    the legend ends up being, so a graph with a dozen samples is no more likely to print the
    title across the legend names than one with three.
    """
    dataset = Dataset(
        samples=tuple(
            Sample(f'Condition {index}', 'A' if index < 6 else 'B', (10.0 + index, 12.0)) for index in range(12)
        ),
        y_label='Value',
    )
    figure = plot_dataset(dataset, PlotConfig(title='Growth after 24 h'))
    figure.canvas.draw()
    legend = axes_of(figure).get_legend()
    title = plot_title_of(figure)
    assert legend is not None and title is not None
    title_box = title.get_window_extent()
    legend_box = legend.get_window_extent()
    assert title_box.y0 >= legend_box.y1
    assert title_box.y1 <= figure.bbox.height


def test_a_large_title_still_clears_the_legend(simple_dataset: Dataset) -> None:
    """A title set larger than the default is taller, and the plot has to make room.

    The band the plot gives up is measured from the title's own text size rather than
    assuming the Prism one, so enlarging the title does not print it across the legend names.
    """
    figure = plot_dataset(simple_dataset, PlotConfig(title='Growth after 24 h', title_size=28))
    figure.canvas.draw()
    legend = axes_of(figure).get_legend()
    title = plot_title_of(figure)
    assert legend is not None and title is not None
    assert title.get_window_extent().y0 >= legend.get_window_extent().y1
    assert title.get_window_extent().y1 <= figure.bbox.height


def test_a_titled_graph_keeps_its_legend_inside_the_figure(simple_dataset: Dataset) -> None:
    """The band the title takes comes off the plot, not off the legend's room."""
    figure = plot_dataset(simple_dataset, PlotConfig(title='Growth rate'))
    figure.canvas.draw()
    legend = axes_of(figure).get_legend()
    assert legend is not None
    assert legend.get_window_extent().y1 <= figure.bbox.height


def test_an_untitled_graph_keeps_the_margins_it_always_had(simple_dataset: Dataset) -> None:
    """Showing or hiding the legend does not change the fixed plot or canvas size."""
    with_legend = plot_dataset(simple_dataset, PlotConfig(show_legend=True))
    without = plot_dataset(simple_dataset, PlotConfig(show_legend=False))
    assert with_legend.get_size_inches() == pytest.approx(without.get_size_inches())
    assert axes_bounds_inches(with_legend) == pytest.approx(axes_bounds_inches(without))


def test_the_legend_goes_beside_the_graph_when_asked(simple_dataset: Dataset) -> None:
    """A right legend stays outside the same-sized plot and fixed canvas."""
    above = plot_dataset(simple_dataset, PlotConfig(legend_position='above'))
    beside = plot_dataset(simple_dataset, PlotConfig(legend_position='right'))
    assert axes_size_cm(above) == pytest.approx(axes_size_cm(beside))
    assert above.get_size_inches() == pytest.approx(beside.get_size_inches())
    beside.canvas.draw()
    legend = axes_of(beside).get_legend()
    assert legend is not None
    assert legend.get_window_extent().x0 >= axes_of(beside).get_window_extent().x1


def test_the_legend_goes_inside_the_graph_when_asked(simple_dataset: Dataset) -> None:
    """An inside legend takes no room, so the plot is as wide as it always was."""
    inside = plot_dataset(simple_dataset, PlotConfig(legend_position='inside'))
    above = plot_dataset(simple_dataset, PlotConfig(legend_position='above'))
    assert axes_of(inside).get_position().x1 == axes_of(above).get_position().x1


def test_a_legend_beside_the_graph_needs_no_band_above_it(simple_dataset: Dataset) -> None:
    """Moving the legend does not change the plot's position or overall canvas."""
    beside = plot_dataset(simple_dataset, PlotConfig(title='T', legend_position='right'))
    above = plot_dataset(simple_dataset, PlotConfig(title='T', legend_position='above'))
    assert axes_bounds_inches(beside) == pytest.approx(axes_bounds_inches(above))
    assert beside.get_size_inches() == pytest.approx(above.get_size_inches())


def test_the_legend_font_type_is_applied(simple_dataset: Dataset) -> None:
    """The family chosen for the legend reaches the names, rather than the whole figure."""
    figure = plot_dataset(simple_dataset, PlotConfig(legend_font='Courier New'))
    legend = axes_of(figure).get_legend()
    assert legend is not None
    assert legend.get_texts()[0].get_fontfamily() == ['Courier New']


def test_the_title_font_type_is_applied(simple_dataset: Dataset) -> None:
    """The family chosen for the title reaches the title alone."""
    figure = plot_dataset(simple_dataset, PlotConfig(title='T', title_font='Verdana'))
    title = plot_title_of(figure)
    assert title is not None
    assert title.get_fontfamily() == ['Verdana']


def test_a_font_that_is_not_installed_falls_back_rather_than_failing(simple_dataset: Dataset) -> None:
    """An unknown family is replaced by the Prism one instead of being drawn as nothing."""
    figure = plot_dataset(simple_dataset, PlotConfig(title='T', title_font='No Such Face'))
    title = plot_title_of(figure)
    assert title is not None
    assert title.get_fontfamily() == [resolve_font()]


def test_the_title_is_kept_on_a_scatter_plot_too(scatter_dataset: Dataset) -> None:
    """Both graphs write the title the same way, so both have to keep it on the canvas."""
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', title='Dose response'))
    figure.canvas.draw()
    title = plot_title_of(figure)
    assert title is not None
    assert title.get_text() == 'Dose response'
    assert title.get_window_extent().y1 <= figure.bbox.height


def test_a_scatter_legend_can_go_beside_the_graph(scatter_dataset: Dataset) -> None:
    """A scatter plot offers the same three positions as a bar graph."""
    above = plot_dataset(scatter_dataset, PlotConfig(chart='scatter'))
    beside = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', legend_position='right'))
    assert axes_size_cm(beside) == pytest.approx(axes_size_cm(above))
    assert beside.get_size_inches() == pytest.approx(above.get_size_inches())


@pytest.mark.parametrize(
    ('chart', 'orientation'),
    [('bar', 'vertical'), ('bar', 'horizontal'), ('scatter', 'vertical')],
)
@pytest.mark.parametrize('position', ['right', 'inside'])
def test_every_chart_kind_can_place_its_legend_right_or_inside(
    simple_dataset: Dataset,
    scatter_dataset: Dataset,
    chart: ChartKind,
    orientation: Orientation,
    position: LegendPosition,
) -> None:
    """Every renderer supports both requested placements, including horizontal bars."""
    dataset = scatter_dataset if chart == 'scatter' else simple_dataset
    figure = plot_dataset(
        dataset,
        PlotConfig(chart=chart, orientation=orientation, legend_position=position),
    )
    figure.canvas.draw()
    axes = axes_of(figure).get_window_extent()
    legend = axes_of(figure).get_legend()
    assert legend is not None
    bounds = legend.get_window_extent()
    if position == 'right':
        assert bounds.x0 >= axes.x1
    else:
        assert bounds.x0 >= axes.x0
        assert bounds.x1 <= axes.x1
        assert bounds.y0 >= axes.y0
        assert bounds.y1 <= axes.y1


def test_a_blank_font_size_keeps_the_default(simple_dataset: Dataset) -> None:
    default = axes_of(plot_dataset(simple_dataset, PlotConfig(title='T')))
    blank = axes_of(plot_dataset(simple_dataset, PlotConfig(title='T', font_size=None)))
    assert default.yaxis.get_ticklabels()[0].get_fontsize() == blank.yaxis.get_ticklabels()[0].get_fontsize()


def test_the_two_axes_can_be_sized_apart(simple_dataset: Dataset) -> None:
    """Sample names along the bottom and numbers up the side are sized independently."""
    figure = plot_dataset(simple_dataset, PlotConfig(title='T', x_font_size=7, y_font_size=15))
    figure.canvas.draw()
    ax = axes_of(figure)
    assert sample_label_size(figure, simple_dataset) == 7.0
    assert ax.get_yticklabels()[0].get_fontsize() == 15.0


def test_the_sample_names_keep_their_own_default(simple_dataset: Dataset) -> None:
    """With no x size chosen the names stay as small as they have always been drawn."""
    figure = plot_dataset(simple_dataset, PlotConfig(title='T'))
    figure.canvas.draw()
    assert sample_label_size(figure, simple_dataset) == float(SAMPLE_LABEL_FONT)


def test_one_axis_size_does_not_disturb_the_other(simple_dataset: Dataset) -> None:
    """Setting the x axis must leave the y axis on the shared size rather than on nothing."""
    figure = plot_dataset(simple_dataset, PlotConfig(title='T', font_size=15, x_font_size=7))
    figure.canvas.draw()
    ax = axes_of(figure)
    assert sample_label_size(figure, simple_dataset) == 7.0
    assert ax.get_yticklabels()[0].get_fontsize() == 15.0


def test_a_scatter_plot_sizes_its_x_ticks_apart(scatter_dataset: Dataset) -> None:
    """A scatter plot carries its x values on a real axis, and that axis has its own size."""
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', x_font_size=7, y_font_size=15))
    figure.canvas.draw()
    ax = axes_of(figure)
    assert ax.get_xticklabels()[0].get_fontsize() == 7.0
    assert ax.get_yticklabels()[0].get_fontsize() == 15.0


def test_an_axis_with_no_size_of_its_own_follows_the_shared_one(scatter_dataset: Dataset) -> None:
    """A caller that only sets the shared size must get both axes sized by it.

    This is what keeps a caller written before the axes could be sized apart drawing the
    way it did, rather than one axis quietly reverting to the Prism default.
    """
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', font_size=15))
    figure.canvas.draw()
    ax = axes_of(figure)
    assert ax.get_xticklabels()[0].get_fontsize() == 15.0
    assert ax.get_yticklabels()[0].get_fontsize() == 15.0


def test_single_condition_group_is_not_repeated() -> None:
    """A group whose only bar carries the group name needs no extra line or label."""
    dataset = Dataset(samples=(Sample('Solo', 'Solo', (1.0, 2.0)),), y_label='v')
    layout = compute_layout(dataset.samples, dataset.groups)
    assert layout.groups[0].is_single
    assert layout.groups[0].name == ''
    ax = axes_of(plot_dataset(dataset))
    assert list(ax.texts) == []
    assert band_lines(ax) == []


def test_group_band_never_overlaps_its_neighbour() -> None:
    """Adjacent single-condition groups must not print colliding duplicate names."""
    dataset = Dataset(
        samples=(
            Sample('A', 'A', (1.0, 2.0)),
            Sample('B', 'B', (3.0, 4.0)),
            Sample('C', 'C', (5.0, 6.0)),
        ),
        y_label='v',
    )
    layout = compute_layout(dataset.samples, dataset.groups)
    assert all(span.name == '' for span in layout.groups)


def band_lines(ax: Axes) -> list[Line2D]:
    """Return the group lines, which are drawn outside the axes and are not clipped."""
    return [
        line
        for line in ax.lines
        if not line.get_clip_on() and len(line.get_ydata()) == 2 and line.get_ydata()[0] == line.get_ydata()[1]
    ]


def marker_lines(ax: Axes) -> list[Line2D]:
    """Return the circle marker lines, which are the drawn replicate points.

    Error bar caps are plain lines without a marker, so filtering on the marker keeps
    this independent of how matplotlib stores the error bars.
    """
    return [line for line in ax.lines if line.get_marker() == 'o']


def test_plot_draws_bars_error_bars_and_points(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset)
    ax = axes_of(figure)
    assert len(ax.containers[0]) == 3
    assert ax.get_ylabel() == 'Value'
    assert len(marker_lines(ax)) == 3
    assert ax.get_legend() is not None


@pytest.mark.parametrize(
    ('direction', 'expected'),
    (
        ('top', (11.0, 11.0 + 2**0.5)),
        ('bottom', (11.0 - 2**0.5, 11.0)),
        ('both', (11.0 - 2**0.5, 11.0 + 2**0.5)),
    ),
)
def test_bar_error_direction_selects_value_axis_ends(
    simple_dataset: Dataset,
    direction: ErrorBarDirection,
    expected: tuple[float, float],
) -> None:
    figure = plot_dataset(simple_dataset, PlotConfig(error_bar_direction=direction))
    axes = axes_of(figure)
    error_collection = next(item for item in axes.collections if isinstance(item, LineCollection))
    segments = error_collection.get_segments()

    assert (segments[0][0, 1], segments[0][1, 1]) == pytest.approx(expected)


def test_horizontal_bar_error_direction_follows_value_axis(simple_dataset: Dataset) -> None:
    figure = plot_dataset(
        simple_dataset,
        PlotConfig(orientation='horizontal', error_bar_direction='top'),
    )
    axes = axes_of(figure)
    error_collection = next(item for item in axes.collections if isinstance(item, LineCollection))
    segment = error_collection.get_segments()[0]

    assert segment[0, 0] == pytest.approx(11.0)
    assert segment[1, 0] == pytest.approx(11.0 + 2**0.5)


def test_scatter_error_direction_selects_value_axis_end() -> None:
    dataset = Dataset(
        samples=(),
        series=(
            XYSeries('Response', (XYPoint(1.0, 10.0), XYPoint(1.0, 12.0), XYPoint(2.0, 14.0))),
        ),
    )
    figure = plot_dataset(dataset, PlotConfig(chart='scatter', error_bar_direction='top'))
    axes = axes_of(figure)
    error_collection = next(item for item in axes.collections if isinstance(item, LineCollection))
    segments = error_collection.get_segments()
    vertical = [
        segment
        for segment in segments
        if segment[0, 0] == pytest.approx(1.0) and segment[1, 0] == pytest.approx(1.0)
    ]

    assert vertical
    assert min(float(value) for segment in vertical for value in segment[:, 1]) == pytest.approx(11.0)
    assert max(float(value) for segment in vertical for value in segment[:, 1]) == pytest.approx(11.0 + 2**0.5)


def test_points_can_be_hidden(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset, PlotConfig(show_points=False))
    assert marker_lines(axes_of(figure)) == []


def test_log_axis_is_applied(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset, PlotConfig(log_axis=True))
    assert axes_of(figure).get_yscale() == 'log'


def test_minor_ticks_are_off_by_default(simple_dataset: Dataset) -> None:
    axes = axes_of(plot_dataset(simple_dataset))

    assert axes.yaxis.get_minorticklocs().size == 0


def test_minor_ticks_are_shown_on_scatter_axes(scatter_dataset: Dataset) -> None:
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', minor_ticks=True))
    axes = axes_of(figure)

    assert axes.xaxis.get_minorticklocs().size > 0
    assert axes.yaxis.get_minorticklocs().size > 0


def test_minor_ticks_are_shown_on_logarithmic_axis(simple_dataset: Dataset) -> None:
    axes = axes_of(plot_dataset(simple_dataset, PlotConfig(log_axis=True, minor_ticks=True)))

    assert axes.yaxis.get_minorticklocs().size > 0


@pytest.mark.parametrize(
    ('config', 'axis_name'),
    (
        (PlotConfig(minor_ticks=True), 'y'),
        (PlotConfig(minor_ticks=True, orientation='horizontal'), 'x'),
        (PlotConfig(chart='box', minor_ticks=True), 'y'),
        (PlotConfig(chart='violin', minor_ticks=True), 'y'),
        (PlotConfig(chart='box_violin', minor_ticks=True), 'y'),
    ),
)
def test_minor_ticks_are_shown_on_summary_value_axes(
    simple_dataset: Dataset,
    config: PlotConfig,
    axis_name: str,
) -> None:
    axes = axes_of(plot_dataset(simple_dataset, config))

    assert getattr(axes, f'{axis_name}axis').get_minorticklocs().size > 0


def test_minor_ticks_are_shown_on_enabled_secondary_y_axis(simple_dataset: Dataset) -> None:
    figure = plot_dataset(
        simple_dataset,
        PlotConfig(
            minor_ticks=True,
            secondary_y_axis_enabled=True,
            secondary_y_axis_samples=('Other',),
        ),
    )
    primary, secondary = figure.axes

    assert primary.yaxis.get_minorticklocs().size > 0
    assert secondary.yaxis.get_minorticklocs().size > 0


def test_value_axis_break_omits_interval_and_draws_marks(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset, PlotConfig(y_axis_break=(15.0, 25.0), minor_ticks=True))
    figure.canvas.draw()
    axes = axes_of(figure)
    transformed = axes.yaxis.get_transform().transform((15.0, 25.0, 30.0))
    marks = [line for line in axes.lines if line.get_gid() == 'axis-break-mark']

    assert axes.get_yscale() == 'function'
    assert transformed[1] - transformed[0] == pytest.approx(1e-5)
    assert transformed[2] == pytest.approx(20.00001)
    assert all(not 15.0 < tick < 25.0 for tick in axes.get_yticks())
    assert all(not 15.0 < tick < 25.0 for tick in axes.get_yticks(minor=True))
    assert len(marks) == 4
    assert all(
        line.get_xdata()[1] > line.get_xdata()[0] and line.get_ydata()[1] > line.get_ydata()[0]
        for line in marks
    )


def test_bar_series_show_break_cuts_when_crossing_the_omitted_range(simple_dataset: Dataset) -> None:
    axes = axes_of(plot_dataset(simple_dataset, PlotConfig(y_axis_break=(15.0, 25.0))))
    marks = [line for line in axes.lines if line.get_gid() == 'axis-break-bar-mark']

    assert len(marks) == 4
    assert all(
        line.get_xdata()[1] > line.get_xdata()[0] and line.get_ydata()[1] > line.get_ydata()[0]
        for line in marks
    )


def test_axis_break_is_inactive_for_log_axes(simple_dataset: Dataset) -> None:
    axes = axes_of(plot_dataset(simple_dataset, PlotConfig(log_axis=True, y_axis_break=(15.0, 25.0))))

    assert axes.get_yscale() == 'log'
    assert not any(line.get_gid() == 'axis-break-mark' for line in axes.lines)


def test_axis_break_is_off_by_default(simple_dataset: Dataset) -> None:
    axes = axes_of(plot_dataset(simple_dataset))

    assert axes.get_yscale() == 'linear'
    assert not any(line.get_gid() == 'axis-break-mark' for line in axes.lines)


def test_axis_break_is_inactive_outside_visible_range(simple_dataset: Dataset) -> None:
    axes = axes_of(plot_dataset(simple_dataset, PlotConfig(y_axis_break=(40.0, 50.0))))

    assert axes.get_yscale() == 'linear'
    assert not any(line.get_gid() == 'axis-break-mark' for line in axes.lines)


def test_horizontal_bar_break_uses_quantitative_x_axis(simple_dataset: Dataset) -> None:
    figure = plot_dataset(
        simple_dataset,
        PlotConfig(orientation='horizontal', y_axis_break=(15.0, 25.0)),
    )
    figure.canvas.draw()
    axes = axes_of(figure)

    assert axes.get_xscale() == 'function'
    assert axes.get_yscale() == 'linear'
    assert len([line for line in axes.lines if line.get_gid() == 'axis-break-mark']) == 4


@pytest.mark.parametrize('chart', ('box', 'violin', 'box_violin'))
def test_distribution_value_axes_support_breaks(simple_dataset: Dataset, chart: ChartKind) -> None:
    figure = plot_dataset(simple_dataset, PlotConfig(chart=chart, y_axis_break=(15.0, 25.0)))
    figure.canvas.draw()
    axes = axes_of(figure)

    assert axes.get_yscale() == 'function'
    assert len([line for line in axes.lines if line.get_gid() == 'axis-break-mark']) == 4


def test_scatter_x_and_y_axes_support_breaks(scatter_dataset: Dataset) -> None:
    figure = plot_dataset(
        scatter_dataset,
        PlotConfig(chart='scatter', x_axis_break=(1.5, 3.0), y_axis_break=(8.0, 12.0)),
    )
    figure.canvas.draw()
    axes = axes_of(figure)

    assert axes.get_xscale() == 'function'
    assert axes.get_yscale() == 'function'
    assert len([line for line in axes.lines if line.get_gid() == 'axis-break-mark']) == 8


def test_secondary_y_axis_supports_independent_break(simple_dataset: Dataset) -> None:
    figure = plot_dataset(
        simple_dataset,
        PlotConfig(
            y_axis_break=(15.0, 25.0),
            secondary_y_axis_enabled=True,
            secondary_y_axis_samples=('Other',),
            secondary_y_axis_break=(15.0, 25.0),
        ),
    )
    figure.canvas.draw()
    primary, secondary = figure.axes

    assert primary.get_yscale() == 'function'
    assert secondary.get_yscale() == 'function'
    assert len([line for line in secondary.lines if line.get_gid() == 'axis-break-mark']) == 4
    assert len([line for line in secondary.lines if line.get_gid() == 'axis-break-bar-mark']) == 2


def test_scatter_secondary_y_axis_supports_independent_break(scatter_dataset: Dataset) -> None:
    figure = plot_dataset(
        scatter_dataset,
        PlotConfig(
            chart='scatter',
            secondary_y_axis_enabled=True,
            secondary_y_axis_series=('S2',),
            secondary_y_axis_break=(5.2, 6.0),
        ),
    )
    figure.canvas.draw()
    primary, secondary = figure.axes

    assert primary.get_yscale() == 'linear'
    assert secondary.get_yscale() == 'function'
    assert len([line for line in secondary.lines if line.get_gid() == 'axis-break-mark']) == 4


def test_secondary_y_axis_is_off_by_default(simple_dataset: Dataset) -> None:
    assert len(plot_dataset(simple_dataset).axes) == 1


def test_vertical_bars_route_selected_samples_to_secondary_axis(simple_dataset: Dataset) -> None:
    figure = plot_dataset(
        simple_dataset,
        PlotConfig(
            secondary_y_axis_enabled=True,
            secondary_y_axis_samples=('Other',),
            secondary_y_label='Concentration',
            secondary_y_max=50.0,
            secondary_y_major_step=10.0,
            secondary_y_font_size=11,
            secondary_y_label_size=14,
            axis_line_width=2.0,
        ),
    )
    primary, secondary = figure.axes

    assert len(primary.patches) == 2
    assert len(secondary.patches) == 1
    assert primary.get_ylabel() == 'Value'
    assert secondary.get_ylabel() == 'Concentration'
    assert primary.get_ylim() == pytest.approx((0.0, 25.3))
    assert secondary.get_ylim() == (0.0, 50.0)
    assert secondary.get_yscale() == 'linear'
    assert secondary.spines['right'].get_visible()
    assert secondary.spines['right'].get_linewidth() == 2.0
    assert secondary.get_position().bounds == primary.get_position().bounds
    assert secondary.yaxis.label.get_fontsize() == 14
    assert secondary.yaxis.get_ticklabels()[0].get_fontsize() == 11
    assert [tick for tick in secondary.get_yticks() if 0 <= tick <= 50] == pytest.approx(
        [0, 10, 20, 30, 40, 50]
    )


def test_scatter_series_can_use_an_independent_log_axis(scatter_dataset: Dataset) -> None:
    figure = plot_dataset(
        scatter_dataset,
        PlotConfig(
            chart='scatter',
            secondary_y_axis_enabled=True,
            secondary_y_axis_series=('S2',),
            secondary_y_label='Secondary response',
            secondary_y_max=20.0,
            secondary_log_axis=True,
            secondary_y_major_step=5.0,
        ),
    )
    primary, secondary = figure.axes

    assert len(primary.lines) == 1
    assert len(secondary.lines) == 1
    assert list(primary.lines[0].get_ydata()) == [10.0, 12.0, 15.0]
    assert list(secondary.lines[0].get_ydata()) == [5.0, 6.5]
    assert primary.get_ylabel() == 'Response'
    assert secondary.get_ylabel() == 'Secondary response'
    assert primary.get_yscale() == 'linear'
    assert secondary.get_yscale() == 'log'
    assert secondary.get_ylim() == pytest.approx((5.0 / LOG_HEADROOM, 20.0))
    assert secondary.spines['right'].get_visible()


def test_secondary_y_axis_is_not_used_for_horizontal_bars(simple_dataset: Dataset) -> None:
    figure = plot_dataset(
        simple_dataset,
        PlotConfig(
            orientation='horizontal',
            secondary_y_axis_enabled=True,
            secondary_y_axis_samples=('Other',),
        ),
    )

    assert len(figure.axes) == 1
    assert len(axes_of(figure).patches) == len(simple_dataset.samples)


def test_linear_axis_starts_at_zero(simple_dataset: Dataset) -> None:
    bottom, _ = axes_of(plot_dataset(simple_dataset)).get_ylim()
    assert bottom == 0.0


def test_sample_order_is_respected() -> None:
    dataset = Dataset(
        samples=(Sample('A', 'g', (1.0, 2.0)), Sample('B', 'g', (3.0, 4.0))),
        y_label='v',
    )
    figure = plot_dataset(dataset, PlotConfig(sample_order=('B', 'A')))
    assert [label.get_text() for label in axes_of(figure).get_legend().get_texts()] == ['B', 'A']


def test_color_override_is_used(simple_dataset: Dataset) -> None:
    figure = plot_dataset(simple_dataset, PlotConfig(colors={'Control': '#123456'}))
    patch = axes_of(figure).get_legend().legend_handles[0]
    assert to_hex(patch.get_facecolor()).upper() == '#123456'


def test_empty_dataset_still_returns_a_figure() -> None:
    assert plot_dataset(Dataset(samples=())).axes == []


def test_resolve_output_adds_the_suffix(tmp_path: Path) -> None:
    assert resolve_output(Path('in.xlsx'), None, 'png') == Path('output/in.png')
    assert resolve_output(Path('in.xlsx'), tmp_path / 'a.pdf', 'png') == tmp_path / 'a.pdf'
    assert resolve_output(Path('in.xlsx'), tmp_path / 'b', 'pdf') == tmp_path / 'b.pdf'


def test_cli_writes_a_png(tmp_path: Path) -> None:
    from src.cli import main

    target = tmp_path / 'figure.png'
    assert main(['--input', str(INPUT_FILE), '--output', str(target), '--title', 'T']) == 0
    assert target.exists() and target.stat().st_size > 0


def test_png_exports_keep_the_fixed_canvas_size(simple_dataset: Dataset, tmp_path: Path) -> None:
    plain = plot_dataset(simple_dataset)
    decorated = plot_dataset(simple_dataset, PlotConfig(title='Experiment', legend_position='right'))
    plain_path = tmp_path / 'plain.png'
    decorated_path = tmp_path / 'decorated.png'

    plain.savefig(plain_path, dpi=100)
    decorated.savefig(decorated_path, dpi=100)
    plain_size = struct.unpack('>II', plain_path.read_bytes()[16:24])
    decorated_size = struct.unpack('>II', decorated_path.read_bytes()[16:24])

    assert decorated_size == plain_size


def test_a_discrete_palette_is_read_from_the_front(simple_dataset: Dataset) -> None:
    """Okabe-Ito is a fixed list, so the graph must use its published order."""
    figure = plot_dataset(simple_dataset, PlotConfig(palette='okabe_ito'))
    assert [to_hex(patch.get_facecolor()) for patch in bars_of(figure)] == list(OKABE_ITO[:3])


def test_a_continuous_palette_spreads_over_its_whole_range(simple_dataset: Dataset) -> None:
    """Stepping a fixed increment would give a small graph several identical purples."""
    figure = plot_dataset(simple_dataset, PlotConfig(palette='viridis'))
    colors = [to_hex(patch.get_facecolor()) for patch in bars_of(figure)]
    assert len(set(colors)) == len(colors)
    assert colors[0] != colors[-1]


def test_a_palette_reaches_the_drawn_bars(simple_dataset: Dataset) -> None:
    default = [to_hex(patch.get_facecolor()) for patch in bars_of(plot_dataset(simple_dataset))]
    changed = [
        to_hex(patch.get_facecolor()) for patch in bars_of(plot_dataset(simple_dataset, PlotConfig(palette='viridis')))
    ]
    assert default != changed


def test_an_explicit_colour_still_wins_over_the_palette(simple_dataset: Dataset) -> None:
    """A per bar colour is the user's last word, whichever palette is selected."""
    figure = plot_dataset(simple_dataset, PlotConfig(palette='viridis', colors={'42C': '#123456'}))
    assert to_hex(bars_of(figure)[1].get_facecolor()) == '#123456'


def test_every_palette_returns_exactly_one_colour_per_bar(simple_dataset: Dataset) -> None:
    for key in PALETTES:
        assert len(palette_colors(key, len(simple_dataset.samples))) == len(simple_dataset.samples)


def test_every_palette_colour_is_a_colour_tk_can_parse(simple_dataset: Dataset) -> None:
    """The list swatches hand these straight to Tk, which raises on anything unparsable."""
    for key in PALETTES:
        for color in palette_colors(key, 9):
            assert HEX_PATTERN.match(color)


def test_a_palette_cycles_when_there_are_more_bars_than_colours() -> None:
    assert len(palette_colors('okabe_ito', len(OKABE_ITO) + 2)) == len(OKABE_ITO) + 2
    assert palette_colors('okabe_ito', len(OKABE_ITO) + 2)[: len(OKABE_ITO)] == list(OKABE_ITO)


def test_the_graphpad_palette_is_still_available() -> None:
    """The original colours are kept in the menu even though they are no longer the default."""
    assert palette_colors('prism', 3) == list(PRISM_COLORS[:3])
    assert PALETTES['prism'].label == 'GraphPad'


def test_the_default_palette_is_a_categorical_one() -> None:
    """Unrelated conditions need clearly different colours, so the default must not imply order."""
    assert DEFAULT_PALETTE in PALETTES
    assert PALETTES[DEFAULT_PALETTE].kind == 'categorical'
    assert DEFAULT_PALETTE == 'tab10'


def test_an_unknown_palette_falls_back_to_the_default() -> None:
    assert palette_colors('does-not-exist', 3) == palette_colors(DEFAULT_PALETTE, 3)
    assert palette_colors('', 3) == palette_colors(DEFAULT_PALETTE, 3)


def test_the_colorblind_note_appears_on_exactly_the_flagged_palettes() -> None:
    """The label must not claim a guarantee the palette does not carry, or hide one it does."""
    for palette in PALETTES.values():
        assert ('(colorblind)' in palette.label) == palette.colorblind


def test_the_colorblind_palettes_are_the_ones_flagged() -> None:
    flagged = {key for key, palette in PALETTES.items() if palette.colorblind}
    assert flagged == {'okabe_ito', 'viridis', 'cividis'}


def test_the_menu_is_offered_in_two_groups() -> None:
    assert PALETTE_KINDS == ('categorical', 'sequential')
    assert {palette.kind for palette in PALETTES.values()} == set(PALETTE_KINDS)


def test_categorical_palettes_come_before_sequential_ones() -> None:
    """The group a palette belongs to must match where it is listed, or the headings mislead."""
    keys = [key for key in PALETTES if key != LEGACY_PALETTE]
    kinds = [PALETTES[key].kind for key in keys]
    assert kinds == sorted(kinds, key=lambda kind: PALETTE_KINDS.index(kind))


def test_the_legacy_palette_is_listed_last() -> None:
    """It has a heading of its own, so it must not sit inside the categorical section."""
    assert list(PALETTES)[-1] == LEGACY_PALETTE


def test_a_categorical_palette_holds_its_own_colours() -> None:
    """A categorical palette is a fixed list, so it must not be sampled from a colormap."""
    for palette in PALETTES.values():
        if palette.kind == 'categorical':
            assert palette.colors and not palette.is_sequential


def test_a_sequential_palette_is_sampled_from_its_colormap() -> None:
    for palette in PALETTES.values():
        if palette.kind == 'sequential':
            assert palette.colormap and not palette.colors


def test_no_sequential_palette_starts_too_close_to_white() -> None:
    """A pale first bar vanishes against the page, which a shared sampling window caused.

    The light maps such as Blues and Reds are pale at their low end, so they are sampled from
    further along the map. Saturation is what is asserted rather than brightness, because
    Reds starts at a bright orange and Blues at a pale blue: neither is white, but an
    unsampled Blues would be almost white and carry almost no colour.
    """
    for key, palette in PALETTES.items():
        if not palette.is_sequential:
            continue
        first = colors.to_rgb(palette_colors(key, 6)[0])
        top, bottom = max(first), min(first)
        saturation = 0.0 if top == 0 else (top - bottom) / top
        assert saturation > 0.20, f'{key} starts with an almost colourless bar'


def test_a_scatter_plot_draws_one_line_per_series(scatter_dataset: Dataset) -> None:
    """Each series is a set of points sharing a colour and a name, the way a sample is."""
    ax = axes_of(plot_dataset(scatter_dataset, PlotConfig(chart='scatter')))
    assert len(ax.lines) == 2
    assert list(ax.lines[0].get_xdata()) == [1.0, 2.0, 4.0]
    assert list(ax.lines[0].get_ydata()) == [10.0, 12.0, 15.0]


def test_scatter_replicates_are_drawn_as_mean_with_standard_deviation() -> None:
    dataset = Dataset(
        samples=(),
        series=(
            XYSeries(
                'Replicates',
                (
                    XYPoint(1.0, 1.0, 1),
                    XYPoint(2.0, 10.0, 2),
                    XYPoint(1.0, 5.0, 3),
                    XYPoint(2.0, 14.0, 4),
                    XYPoint(2.0, 18.0, 5),
                ),
            ),
        ),
    )
    figure = plot_dataset(dataset, PlotConfig(chart='scatter'))
    ax = axes_of(figure)
    data_line = next(line for line in ax.lines if line.get_marker() == POINT_MARKERS[DEFAULT_POINT_TYPE])
    errorbar = next(container for container in ax.containers if hasattr(container, 'lines'))

    assert list(data_line.get_xdata()) == [1.0, 2.0]
    assert list(data_line.get_ydata()) == pytest.approx([3.0, 14.0])
    segments = errorbar.lines[2][0].get_segments()
    assert [(segment[0][0], segment[0][1], segment[1][0], segment[1][1]) for segment in segments] == pytest.approx(
        [
            (1.0, 3.0 - 2**0.5 * 2.0, 1.0, 3.0 + 2**0.5 * 2.0),
            (2.0, 14.0 - 4.0, 2.0, 14.0 + 4.0),
        ]
    )
    mapping = getattr(figure, 'sample_by_bar', {})
    assert all(mapping[id(artist)] == 'Replicates' for artist in (*errorbar.lines[1], *errorbar.lines[2]))


def test_a_scatter_point_selects_its_series(scatter_dataset: Dataset) -> None:
    """A click has to name the series, or a point is decoration nobody can use."""
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter'))
    mapping = getattr(figure, 'sample_by_bar', {})
    assert {mapping[id(line)] for line in figure.axes[0].lines} == {'S1', 'S2'}


def test_a_scatter_plot_names_both_axes(scatter_dataset: Dataset) -> None:
    """A point with unlabelled axes cannot be read, so both names come from the sheet."""
    ax = axes_of(plot_dataset(scatter_dataset, PlotConfig(chart='scatter')))
    assert ax.get_xlabel() == 'Dose'
    assert ax.get_ylabel() == 'Response'


def test_a_scatter_plot_names_every_series_in_the_legend(scatter_dataset: Dataset) -> None:
    ax = axes_of(plot_dataset(scatter_dataset, PlotConfig(chart='scatter')))
    assert ax.get_legend() is not None
    assert [text.get_text() for text in ax.get_legend().get_texts()] == ['S1', 'S2']


def test_a_scatter_plot_uses_configured_series_order(scatter_dataset: Dataset) -> None:
    figure = plot_dataset(scatter_dataset, PlotConfig(chart='scatter', series_order=('S2', 'S1')))
    ax = axes_of(figure)

    assert [text.get_text() for text in ax.get_legend().get_texts()] == ['S2', 'S1']
    assert list(ax.lines[0].get_xdata()) == [point.x for point in scatter_dataset.series[1].points]
    assert list(ax.lines[1].get_xdata()) == [point.x for point in scatter_dataset.series[0].points]


def test_a_scatter_plot_is_not_pinned_to_a_zero_baseline(scatter_dataset: Dataset) -> None:
    """A point has no length, so a zero baseline would leave most of the graph empty.

    matplotlib frames the points itself, so the check is that the axis is not forced to the
    bottom of the range rather than that it happens to be below zero.
    """
    scatter = plot_dataset(scatter_dataset, PlotConfig(chart='scatter'))
    bars = plot_dataset(replace(scatter_dataset, series=(), samples=BAR_SAMPLES), PlotConfig())
    lowest_point = min(point.y for one in scatter_dataset.series for point in one.points)
    assert scatter.axes[0].get_ylim()[0] < lowest_point < scatter.axes[0].get_ylim()[1]
    assert bars.axes[0].get_ylim()[0] == 0


def test_a_scatter_plot_of_nothing_is_empty(scatter_dataset: Dataset) -> None:
    """A sheet with no points must not raise, or one bad file breaks the window."""
    figure = plot_dataset(replace(scatter_dataset, series=()), PlotConfig(chart='scatter'))
    assert not figure.axes or not figure.axes[0].lines


def test_points_can_be_joined_by_a_line(scatter_dataset: Dataset) -> None:
    """Scatter points are joined by default, with an explicit option to draw them separately."""
    joined = axes_of(plot_dataset(scatter_dataset, PlotConfig(chart='scatter')))
    plain = axes_of(plot_dataset(scatter_dataset, PlotConfig(chart='scatter', connect_points=False)))
    assert joined.lines[0].get_linestyle() == '-'
    assert plain.lines[0].get_linestyle() == 'None'


def test_scatter_series_alpha_applies_to_its_data_line(scatter_dataset: Dataset) -> None:
    figure = plot_dataset(
        scatter_dataset,
        PlotConfig(chart='scatter', alphas={'S1': 0.25}),
    )
    series_lines = [line for line in axes_of(figure).lines if line.get_picker()]
    assert series_lines
    assert series_lines[0].get_alpha() == pytest.approx(0.25)


@pytest.mark.parametrize('orientation', ORIENTATIONS)
def test_every_orientation_draws_the_same_bars(simple_dataset: Dataset, orientation: Orientation) -> None:
    """Turning the graph must not change how many bars there are or which they are."""
    turned = plot_dataset(simple_dataset, PlotConfig(orientation=orientation))
    upright = plot_dataset(simple_dataset, PlotConfig())
    assert [to_hex(patch.get_facecolor()) for patch in bars_of(turned)] == [
        to_hex(patch.get_facecolor()) for patch in bars_of(upright)
    ]


def test_a_horizontal_graph_moves_the_value_label_onto_the_x_axis(simple_dataset: Dataset) -> None:
    """The value axis is the one the values run down, whichever way round the graph is."""
    ax = axes_of(plot_dataset(simple_dataset, PlotConfig(orientation='horizontal')))
    assert ax.get_xlabel() == simple_dataset.y_label
    assert ax.get_ylabel() == ''


def _replicate_lines(figure: Figure) -> list[Line2D]:
    """Return only the replicate point lines, leaving out the group bands.

    The bands are drawn with a blended transform and are not pickable, which is the same
    property the window uses to tell the two apart, so the picker is what selects them.
    """
    return [line for line in figure.axes[0].lines if line.get_picker()]


def test_replicate_points_sit_on_their_own_bar(simple_dataset: Dataset) -> None:
    """A point belongs to the bar it was drawn for, not somewhere along the value axis.

    Swapping the two coordinates of a point puts the raw measurement on the bar axis, which
    silently stretches the graph to fit it and squeezes every bar into a corner.
    """
    figure = plot_dataset(simple_dataset, PlotConfig())
    layout = compute_layout(simple_dataset.samples, simple_dataset.groups)
    for sample, center, line in zip(simple_dataset.samples, layout.centers, _replicate_lines(figure), strict=True):
        for x_value, y_value in zip(line.get_xdata(), line.get_ydata(), strict=True):
            assert center - layout.width / 2 <= x_value <= center + layout.width / 2
            assert y_value in sample.values


@pytest.mark.parametrize('orientation', ORIENTATIONS)
def test_the_bar_axis_covers_exactly_the_bars(
    simple_dataset: Dataset, orientation: Orientation
) -> None:
    """The bar axis is pinned to the bars, so nothing else can stretch it."""
    ax = axes_of(plot_dataset(simple_dataset, PlotConfig(orientation=orientation)))
    layout = compute_layout(simple_dataset.samples, simple_dataset.groups)
    limits = ax.get_ylim() if orientation != 'vertical' else ax.get_xlim()
    assert limits == pytest.approx((layout.left, layout.right))


@pytest.mark.parametrize('orientation', ORIENTATIONS)
def test_replicate_points_stay_with_their_bar_in_every_orientation(
    simple_dataset: Dataset, orientation: Orientation
) -> None:
    """The same rule holds whichever way round the graph is drawn."""
    figure = plot_dataset(simple_dataset, PlotConfig(orientation=orientation))
    horizontal = orientation != 'vertical'
    layout = compute_layout(simple_dataset.samples, simple_dataset.groups)
    for sample, center, line in zip(simple_dataset.samples, layout.centers, _replicate_lines(figure), strict=True):
        along = line.get_ydata() if horizontal else line.get_xdata()
        across = line.get_xdata() if horizontal else line.get_ydata()
        for position, value in zip(along, across, strict=True):
            assert center - layout.width / 2 <= position <= center + layout.width / 2
            assert value in sample.values


def test_a_vertical_graph_keeps_the_value_label_on_the_y_axis(simple_dataset: Dataset) -> None:
    ax = axes_of(plot_dataset(simple_dataset, PlotConfig(orientation='vertical')))
    assert ax.get_ylabel() == simple_dataset.y_label
    assert ax.get_xlabel() == ''


def _scatter_figure(dataset: Dataset, config: PlotConfig) -> Figure:
    """Draw a scatter dataset with the given settings."""
    return plot_dataset(dataset, config)


def test_one_series_can_be_connected_without_the_others(scatter_dataset: Dataset) -> None:
    """Connecting all of them at once is still a single click, so both must be possible."""
    ax = axes_of(
        _scatter_figure(scatter_dataset, PlotConfig(chart='scatter', connect_points=False, connect_series=('S2',)))
    )
    styles = [line.get_linestyle() for line in ax.lines]
    assert styles.count('-') == 1


def test_the_all_series_setting_still_connects_everything(scatter_dataset: Dataset) -> None:
    """The switch that joined every series is what it always was and must not narrow."""
    ax = axes_of(_scatter_figure(scatter_dataset, PlotConfig(chart='scatter', connect_points=True)))
    assert all(line.get_linestyle() == '-' for line in ax.lines)


def test_scatter_series_are_connected_by_default(scatter_dataset: Dataset) -> None:
    ax = axes_of(_scatter_figure(scatter_dataset, PlotConfig(chart='scatter')))
    assert len(ax.lines) == len(scatter_dataset.series)
    assert all(line.get_linestyle() == '-' for line in ax.lines)


def test_a_name_is_chosen_for_the_rightmost_point(scatter_dataset: Dataset) -> None:
    """The label belongs at the end of the line, whichever row that happens to be."""
    ax = axes_of(_scatter_figure(scatter_dataset, PlotConfig(chart='scatter', point_labels=True, label_series=('S1',))))
    _low, high = ax.get_xlim()
    rightmost = max(point.x for point in scatter_dataset.series[0].points)
    # The name sits beyond the right hand edge, while the point it names is inside it.
    assert ax.texts[0].get_position()[0] > high
    assert rightmost <= high


def test_only_the_named_series_are_labelled(scatter_dataset: Dataset) -> None:
    """Labels collide when two series finish together, so the user picks which to name."""
    ax = axes_of(_scatter_figure(scatter_dataset, PlotConfig(chart='scatter', point_labels=True, label_series=('S1',))))
    assert [text.get_text() for text in ax.texts] == ['S1']


def test_the_labels_line_up_in_a_column(scatter_dataset: Dataset) -> None:
    """They all start at the same x, which is what makes them read as a list."""
    ax = axes_of(
        _scatter_figure(scatter_dataset, PlotConfig(chart='scatter', point_labels=True, label_series=('S1', 'S2')))
    )
    assert len({round(text.get_position()[0], 9) for text in ax.texts}) == 1


def test_the_labels_are_left_aligned(scatter_dataset: Dataset) -> None:
    """Right aligning them would push the long names back over the plot."""
    ax = axes_of(_scatter_figure(scatter_dataset, PlotConfig(chart='scatter', point_labels=True, label_series=('S1',))))
    assert ax.texts[0].get_horizontalalignment() == 'left'


def test_the_legend_and_the_labels_are_separate_choices(scatter_dataset: Dataset) -> None:
    """Either, both or neither may be shown, so neither switches off the other."""
    both = axes_of(
        _scatter_figure(
            scatter_dataset, PlotConfig(chart='scatter', point_labels=True, show_legend=True, label_series=('S1',))
        )
    )
    assert both.get_legend() is not None
    assert both.texts
    labels_only = axes_of(
        _scatter_figure(
            scatter_dataset, PlotConfig(chart='scatter', point_labels=True, show_legend=False, label_series=('S1',))
        )
    )
    assert labels_only.get_legend() is None
    assert labels_only.texts


def test_no_labels_means_no_labels(scatter_dataset: Dataset) -> None:
    """The setting is off by default, so a graph nobody asked about is unchanged."""
    assert not axes_of(_scatter_figure(scatter_dataset, PlotConfig(chart='scatter'))).texts


def test_the_plot_gives_up_the_legend_band_only_without_a_legend(scatter_dataset: Dataset) -> None:
    """The fixed canvas provides room for the legend without reducing the plot."""
    labelled = PlotConfig(chart='scatter', point_labels=True, label_series=('S1',))
    with_legend = axes_of(_scatter_figure(scatter_dataset, replace(labelled, show_legend=True)))
    without = axes_of(_scatter_figure(scatter_dataset, replace(labelled, show_legend=False)))
    assert with_legend.get_position().y1 == pytest.approx(without.get_position().y1)
    assert axes_size_cm(with_legend.figure) == pytest.approx(axes_size_cm(without.figure))


def test_room_is_reserved_for_the_labels(scatter_dataset: Dataset) -> None:
    """The fixed outer canvas has room for labels without shrinking the plot."""
    plain_figure = _scatter_figure(scatter_dataset, PlotConfig(chart='scatter'))
    labelled_figure = _scatter_figure(
        scatter_dataset,
        PlotConfig(chart='scatter', point_labels=True, label_series=('S1',)),
    )
    labelled_figure.canvas.draw()
    labelled = axes_of(labelled_figure)
    label = labelled.texts[0]
    assert axes_size_cm(labelled_figure) == pytest.approx(axes_size_cm(plain_figure))
    assert labelled_figure.get_size_inches() == pytest.approx(plain_figure.get_size_inches())
    assert label.get_window_extent().x1 <= labelled_figure.bbox.width
