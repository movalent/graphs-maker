"""Render a :class:`~src.models.Dataset` as a GraphPad Prism style figure."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from statistics import fmean, stdev
from typing import Literal, cast

import numpy as np
from matplotlib import dates as mdates
from matplotlib import font_manager, rcParams
from matplotlib.artist import Artist
from matplotlib.axes import Axes
from matplotlib.axes._secondary_axes import SecondaryAxis
from matplotlib.collections import PolyCollection
from matplotlib.container import BarContainer
from matplotlib.figure import Figure
from matplotlib.patches import Patch, Rectangle
from matplotlib.patheffects import withStroke
from matplotlib.ticker import AutoMinorLocator, FixedLocator, LogLocator, MultipleLocator
from matplotlib.transforms import blended_transform_factory

from src.curve_fitting import CurveFit, fit_polynomial
from src.graphpad_style import (
    DEFAULT_LINE_WIDTH,
    apply_graphpad_style,
    default_color,
    new_figure,
    resolve_font,
)
from src.models import (
    DEFAULT_FONT_TYPE,
    LOG_HEADROOM,
    POINT_MARKERS,
    SOLID_POINTS,
    Y_MAX_HEADROOM,
    AxisBreak,
    Dataset,
    ErrorBarDirection,
    LegendPosition,
    PlotConfig,
    ReferenceLine,
    Sample,
    TextAnnotation,
    TimeAxisUnit,
    XYPoint,
    XYSeries,
)

BAR_EDGE = '#000000'
ERROR_COLOR = '#000000'
POINT_FACE = '#ffffff'
BAR_WIDTH = 0.8
BAR_GAP = 0.25
# The extra room left between two groups when the Prism grouped layout is on. Prism marks
# the boundary between groups with roughly three times the space it leaves between bars
# inside a group, which is what the eye reads as "these bars belong together".
INTER_GROUP_GAP = 0.55
BAND_LINE_Y = -0.10
BAND_TEXT_Y = -0.17
# At a quarter turn the sample names reach below their ticks. The group marker gets its
# own band underneath them, with its offset following the projected label height.
GROUP_BAND_ROTATION_CLEARANCE = 0.28
BOTTOM_MARGIN = 0.34
TOP_MARGIN = 0.86
# The top of the plot when no legend sits above it, which is the room a legend would have
# taken. Reclaiming it gives the points the height they were losing to an empty band.
NO_LEGEND_TOP_MARGIN = 0.98
# The least the plot may be left with above it, however much the legend and title ask for.
# Anything less leaves a strip of bars too short to read, which is a worse failure than a
# legend that has run out of room.
MIN_TOP_MARGIN = 0.30
# The band one further row of an above-graph legend needs, as a share of the figure
# height. It is measured from the legend's own drawn text at the Prism legend size, where
# one row of eight point names occupies about four hundredths of the figure. The first row
# is already covered by ``TOP_MARGIN``, so this is only what a wrapped row adds.
LEGEND_BAND = 0.041
# The gap left above the plot title, in points, so the text does not touch the top edge of
# the figure. The title hangs down from the top of the figure by this gap and its own height.
TITLE_TOP_GAP = 4.0
# The gap between the legend and the title above it, as a share of the figure height, so the
# two do not read as one block of text.
TITLE_LEGEND_GAP = 0.015
# A line of text is taller than its point size, because of the leading above and below it.
# This converts a text size in points into the share of the figure height it occupies.
TITLE_HEIGHT_FACTOR = 1.4
# The height of a Prism figure in inches. Every margin in this module is a share of it, so a
# measurement given in points has to be converted through it.
FIGURE_HEIGHT = 4.8
FIGURE_WIDTH = 6.4
# The right hand margin a legend beside the plot leaves for itself, as a share of the
# figure width. The names are measured and the rest of the width is the plot's.
LEGEND_RIGHT_MARGIN = 0.80
# The extra room a fully turned set of sample names needs, as a share of the figure. An
# upright label occupies one line of text below the axis; a quarter turn makes it reach
# sideways as well as down, and a right angle needs the height of the name itself.
ROTATION_MARGIN = 0.12
# The legend anchors matplotlib understands, narrowed to the ones this module chooses
# between. The captions in the window say the same thing in words; these are the same
# choices in the form the renderer has to hand over.
LegendLoc = Literal['lower left', 'center left', 'upper right']
# The axes a tick label can sit on, and the anchors a turned label is given so that it stays
# attached to its own tick rather than drifting over its neighbour.
TickAxis = Literal['x', 'y']
HorizontalAlign = Literal['left', 'center', 'right']
# Where each legend position anchors the legend and how many columns of names it lays out.
# ``above`` and ``right`` are anchored outside the plot so they cannot cover a bar, while
# ``inside`` is anchored to the plot itself, which is compact but can cover a tall bar.
LEGEND_PLACEMENTS: dict[LegendPosition, tuple[LegendLoc, tuple[float, float] | None, int]] = {
    'above': ('lower left', (0.0, 1.02), 4),
    'right': ('center left', (1.02, 0.5), 1),
    'inside': ('upper right', None, 4),
}
# The size a bar graph writes its sample names in, unless the x axis text size says
# otherwise. These are the long labels along the bottom, so the default is small enough for
# a handful of them to stay apart under a narrow graph.
SAMPLE_LABEL_FONT = 8
# How far past the right hand edge of the plot a series name starts, as a share of the
# x range. A small gap keeps the name off the last point without wasting the margin.
LABEL_GAP = 0.02
# The most of the figure width the labels may take. Past this the plot is too narrow to
# read, which is a worse failure than a long name running to the edge of the window.
LABEL_MARGIN_CAP = 0.35
# Text size the label width is estimated at, in points. The real size is used when the
# text is drawn; this only decides how much room to leave for it.
DEFAULT_LABEL_SIZE = 9.0
# A horizontal graph puts the group bands and the sample names on the left instead, so the
# room they need is reserved there rather than along the bottom.
LEFT_MARGIN = 0.30
RIGHT_MARGIN = 0.98
# The surrounding canvas reserves enough physical room for the largest supported margins:
# rotated labels and groups on one side, an outside legend or series labels on the other,
# and the renderer's maximum top and bottom bands. These are capacities, not per-graph
# measurements, so moving a legend or adding a title never changes the overall figure size.
CANVAS_LEFT_IN = (LEFT_MARGIN + 2.25 * ROTATION_MARGIN) * FIGURE_WIDTH
CANVAS_RIGHT_IN = max(LABEL_MARGIN_CAP, 1.0 - LEGEND_RIGHT_MARGIN) * FIGURE_WIDTH
CANVAS_BOTTOM_IN = (BOTTOM_MARGIN + 2.25 * ROTATION_MARGIN) * FIGURE_HEIGHT
CANVAS_TOP_IN = (1.0 - MIN_TOP_MARGIN) * FIGURE_HEIGHT
# A scatter point is drawn larger than a replicate point, because it is the data itself
# rather than a detail sitting on top of a bar.
DEFAULT_POINT_SIZE = 6.0


@dataclass(frozen=True, slots=True)
class GroupSpan:
    """The horizontal extent covered by one group of conditions.

    Prism marks a group with a line drawn under its conditions rather than by leaving a
    gap, so a group is described by the span of bars it contains.

    Attributes:
        name: Group name shown below the line, empty when the line adds nothing.
        left: Left edge of the first bar in the group.
        right: Right edge of the last bar in the group.
        center: Horizontal midpoint of the span.
        is_single: Whether the group holds exactly one condition.

    """

    name: str
    left: float
    right: float
    center: float
    is_single: bool


def _span_label(group: str, members: tuple[str, ...]) -> str:
    """Return the name to print under a group, or an empty string when it is redundant.

    A group holding a single condition gets no band and no name, because it is not a
    grouping at all: one bar carries one name already, so a second label underneath it
    would either repeat that name or print a different one that appears to claim the bar.
    Prism only draws a group when it holds more than one condition, and this matches it.
    """
    return group if len(members) > 1 else ''


@dataclass(frozen=True, slots=True)
class BarLayout:
    """Horizontal positions of the bars, grouped the way Prism groups them.

    Bars keep a constant width and a constant gap no matter how the samples are grouped,
    so a group holding a single condition takes up exactly as much room as it needs.

    Attributes:
        centers: Bar centre per sample, in plotting order.
        groups: Span of every group, in plotting order.
        width: Width of a single bar.
        left: Left edge of the first bar.
        right: Right edge of the last bar.

    """

    centers: tuple[float, ...]
    groups: tuple[GroupSpan, ...]
    width: float
    left: float
    right: float


def _bar_centers(samples: tuple[Sample, ...], grouped: bool) -> tuple[float, ...]:
    """Return the centre of every bar, leaving extra room between groups when asked.

    Without grouping this is a flat arithmetic sequence. With it, each bar is laid down after
    the previous one and an extra :data:`INTER_GROUP_GAP` is added between adjacent named
    groups, so their boundary is visible without needing a separator line.

    The samples must be in plotting order and already carry their effective group, so a group
    that reappears later is treated as a new run. Grouping is only ever a visual separation:
    the order of the samples themselves is never changed.

    Args:
        samples: Samples in plotting order, each carrying its effective group.
        grouped: Whether to leave the wider gap between groups.

    Returns:
        One centre per sample, in the same order.

    """
    centers: list[float] = []
    position = 0.0
    for index, sample in enumerate(samples):
        previous_group = samples[index - 1].group if index else ''
        if grouped and sample.group and previous_group and sample.group != previous_group:
            position += INTER_GROUP_GAP
        position += BAR_WIDTH / 2
        centers.append(position)
        position += BAR_WIDTH / 2 + BAR_GAP
    return tuple(centers)


def compute_layout(samples: tuple[Sample, ...], groups: tuple[str, ...], grouped: bool = False) -> BarLayout:
    """Spread the samples evenly over the x axis and record the extent of each group.

    Every bar gets the same width and the same gap, which is what removes the large
    empty slots that a fixed per-group width would leave for groups with few conditions.
    Grouping is expressed by :class:`GroupSpan` instead.

    The group of each sample must already reflect any user override, so a merged group is
    drawn as one span rather than as the separate groups it came from.

    Args:
        samples: Samples in plotting order, already carrying their effective group.
        groups: Group names in plotting order.
        grouped: Whether to leave the wider Prism gap between groups.

    Returns:
        The computed bar positions and group spans.

    """
    centers = _bar_centers(samples, grouped)
    spans = tuple(
        GroupSpan(
            name=_span_label(group, tuple(samples[position].name for position in indexes)),
            left=centers[indexes[0]] - BAR_WIDTH / 2,
            right=centers[indexes[-1]] + BAR_WIDTH / 2,
            center=(centers[indexes[0]] + centers[indexes[-1]]) / 2,
            is_single=len(indexes) == 1,
        )
        for group in groups
        if group and (indexes := [position for position, sample in enumerate(samples) if sample.group == group])
    )

    return BarLayout(
        centers=centers,
        groups=spans,
        width=BAR_WIDTH,
        left=-BAR_WIDTH / 2,
        right=centers[-1] + BAR_WIDTH / 2 if centers else BAR_WIDTH / 2,
    )


def _entry_colors(
    names: Sequence[str],
    positions: Sequence[int],
    total: int,
    config: PlotConfig,
) -> list[str]:
    """Return one colour per entry, honouring explicit overrides and the palette.

    An entry the user coloured by hand keeps that colour. Everything else takes the palette
    colour for its own position, spread across ``total`` entries so a continuous palette runs
    from one end to the other rather than repeating its first few colours.

    Args:
        names: Entry names in drawing order.
        positions: Which palette colour each entry takes.
        total: How many entries share the palette.
        config: User settings holding optional colour overrides.

    Returns:
        A colour per entry, in the same order as ``names``.

    """
    return [
        config.colors[name] if name in config.colors else default_color(position, config.palette, total)
        for name, position in zip(names, positions, strict=True)
    ]


def _colors(samples: tuple[Sample, ...], groups: tuple[str, ...], config: PlotConfig) -> list[str]:
    """Return one colour per sample, honouring explicit overrides and the palette.

    Args:
        samples: Samples in plotting order.
        groups: Group names in plotting order.
        config: User settings holding optional colour overrides.

    Returns:
        A colour per sample, in the same order as ``samples``.

    """
    names = [sample.name for sample in samples]
    if config.color_by == 'group':
        index_of = {name: position for position, name in enumerate(groups)}
        ungrouped: dict[int, int] = {}
        for index, sample in enumerate(samples):
            if not sample.group:
                ungrouped[index] = len(groups) + len(ungrouped)
        positions: list[int] = []
        for index, sample in enumerate(samples):
            positions.append(index_of[sample.group] if sample.group else ungrouped[index])
        return _entry_colors(names, positions, len(groups) + len(ungrouped), config)
    return _entry_colors(names, range(len(samples)), len(samples), config)


def _apply_value_axis(
    ax: Axes,
    samples: tuple[Sample, ...],
    dataset: Dataset,
    config: PlotConfig,
    horizontal: bool = False,
) -> None:
    """Set the value axis range, scale, ticks, label and font sizes.

    A horizontal graph runs its values along the x axis, so the limits, the log scale and the
    tick spacing are all set on that axis instead of the usual one.
    """
    values: list[float] = [value for sample in samples for value in sample.values]
    if config.log_axis:
        positive = [value for value in values if value > 0]
        if positive:
            low = config.y_min if config.y_min is not None else min(positive) / LOG_HEADROOM
            high = config.y_max if config.y_max is not None else max(positive) * LOG_HEADROOM
            if horizontal:
                ax.set_xscale('log')
                ax.set_xlim(low, high)
            else:
                ax.set_yscale('log')
                ax.set_ylim(low, high)
        return _finish_value_axis(ax, dataset, config, horizontal)
    if config.y_min is not None or config.y_max is not None:
        low = config.y_min if config.y_min is not None else 0
        if horizontal:
            ax.set_xlim(low, config.y_max)
        else:
            ax.set_ylim(low, config.y_max)
    else:
        # A bar graph starts at zero, because a bar that begins part way up its axis
        # misstates the value it stands for. The top leaves the Prism headroom above the
        # tallest mean rather than clipping the error bars that sit on it.
        high = max((sample.mean for sample in samples), default=1) * Y_MAX_HEADROOM
        if horizontal:
            ax.set_xlim(0, high)
        else:
            ax.set_ylim(0, high)
    if config.y_major_step:
        if horizontal:
            ax.xaxis.set_major_locator(MultipleLocator(config.y_major_step))
        else:
            ax.yaxis.set_major_locator(MultipleLocator(config.y_major_step))
    return _finish_value_axis(ax, dataset, config, horizontal)


def _finish_value_axis(ax: Axes, dataset: Dataset, config: PlotConfig, horizontal: bool) -> None:
    """Name the value axis and apply the shared line and font settings.

    A blank override falls back to the worksheet label, which is what an emptied field means
    rather than a request to draw the axis with no name at all.
    """
    label = config.y_label or dataset.y_label
    if horizontal:
        ax.set_xlabel(label, fontsize=config.y_label_size)
        ax.set_ylabel('')
    else:
        ax.set_xlabel('')
        ax.set_ylabel(label, fontsize=config.y_label_size)
    ax.grid(False)
    _apply_font_sizes(ax, config)
    _apply_axis_line_width(ax, config)


def _apply_minor_ticks(ax: Axes, config: PlotConfig, *, x_axis: bool = True, y_axis: bool = True) -> None:
    """Show minor tick marks on the requested linear or logarithmic axes."""
    if not config.minor_ticks:
        return
    axis_names: tuple[Literal['x', 'y'], ...] = ('x', 'y')
    for name, enabled in zip(axis_names, (x_axis, y_axis), strict=True):
        if not enabled:
            continue
        axis = ax.xaxis if name == 'x' else ax.yaxis
        if len(axis.get_majorticklocs()) < 2:
            continue
        if axis.get_scale() == 'linear':
            axis.set_minor_locator(AutoMinorLocator())
        elif axis.get_scale() == 'log':
            axis.set_minor_locator(LogLocator(subs='auto'))
        else:
            continue
        ax.tick_params(axis=name, which='minor', length=2.0)


def _apply_axis_break(ax: Axes, interval: AxisBreak | None, axis_name: Literal['x', 'y']) -> None:
    """Omit one visible linear-axis interval and mark the break on its spines."""
    if interval is None:
        return
    axis = ax.xaxis if axis_name == 'x' else ax.yaxis
    if axis.get_scale() != 'linear':
        return
    lower_break, upper_break = interval
    view = axis.get_view_interval()
    view_low, view_high = min(view), max(view)
    if not view_low < lower_break < upper_break < view_high:
        return

    width = upper_break - lower_break
    compressed_width = width * 1e-6
    major_ticks = axis.get_majorticklocs()
    minor_ticks = axis.get_minorticklocs()
    major_formatter = axis.get_major_formatter()
    minor_formatter = axis.get_minor_formatter()

    def forward(values: np.ndarray) -> np.ndarray:
        values = np.asarray(values, dtype=float)
        return np.asarray(
            np.where(
                values <= lower_break,
                values,
                np.where(
                    values >= upper_break,
                    values - width + compressed_width,
                    lower_break + (values - lower_break) * compressed_width / width,
                ),
            )
        )

    def inverse(values: np.ndarray) -> np.ndarray:
        values = np.asarray(values, dtype=float)
        return np.asarray(
            np.where(
                values <= lower_break,
                values,
                np.where(
                    values >= lower_break + compressed_width,
                    values + width - compressed_width,
                    lower_break + (values - lower_break) * width / compressed_width,
                ),
            )
        )

    if axis_name == 'x':
        ax.set_xscale('function', functions=(forward, inverse))
    else:
        ax.set_yscale('function', functions=(forward, inverse))

    axis = ax.xaxis if axis_name == 'x' else ax.yaxis
    axis.set_major_formatter(major_formatter)
    axis.set_minor_formatter(minor_formatter)
    axis.set_major_locator(FixedLocator([tick for tick in major_ticks if not lower_break < tick < upper_break]))
    axis.set_minor_locator(FixedLocator([tick for tick in minor_ticks if not lower_break < tick < upper_break]))

    transformed_view = forward(np.asarray((view[0], view[1]), dtype=float))
    transformed_break = forward(np.asarray((lower_break, upper_break), dtype=float))
    location = (float(np.mean(transformed_break)) - transformed_view[0]) / (
        transformed_view[1] - transformed_view[0]
    )
    marker_half_width = 0.006
    marker_gap = 0.012
    if axis_name == 'x':
        edges = (-0.006, 0.0), (1.0, 1.006)
        marks = [
            ((location + offset - marker_half_width, edge[0]), (location + offset + marker_half_width, edge[1]))
            for edge in edges
            for offset in (-marker_gap / 2, marker_gap / 2)
        ]
    else:
        edges = (-0.006, 0.0), (1.0, 1.006)
        marks = [
            ((edge[0], location + offset - marker_half_width), (edge[1], location + offset + marker_half_width))
            for edge in edges
            for offset in (-marker_gap / 2, marker_gap / 2)
        ]
    for start, end in marks:
        (mark,) = ax.plot(
            (start[0], end[0]),
            (start[1], end[1]),
            transform=ax.transAxes,
            color='#000000',
            linewidth=1.2,
            clip_on=False,
            zorder=10,
        )
        mark.set_gid('axis-break-mark')


def _add_bar_break_marks(
    ax: Axes,
    bars: Iterable[Rectangle],
    interval: AxisBreak | None,
    horizontal: bool,
) -> None:
    """Draw a high-contrast pair of diagonal break cuts on bars crossing the interval."""
    if interval is None:
        return
    lower_break, upper_break = interval
    axis = ax.xaxis if horizontal else ax.yaxis
    if axis.get_scale() != 'function':
        return
    marker_value = (lower_break + upper_break) / 2
    marks: list[tuple[tuple[float, float], tuple[float, float]]] = []
    axes_transform = ax.transAxes.inverted()
    for bar in bars:
        bounds = bar.get_bbox()
        value_low, value_high = (bounds.x0, bounds.x1) if horizontal else (bounds.y0, bounds.y1)
        if max(value_low, value_high) <= lower_break or min(value_low, value_high) >= upper_break:
            continue
        if horizontal:
            category_edges = (
                (marker_value, bounds.y0),
                (marker_value, bounds.y1),
            )
        else:
            category_edges = (
                (bounds.x0, marker_value),
                (bounds.x1, marker_value),
            )
        display_edges = ax.transData.transform(category_edges)
        axes_edges = axes_transform.transform(display_edges)
        span = float(axes_edges[1, 1] - axes_edges[0, 1]) if horizontal else float(
            axes_edges[1, 0] - axes_edges[0, 0]
        )
        half_span = min(max(abs(span) * 0.13, 0.004), 0.012)
        if horizontal:
            cross_position = float(np.mean(axes_edges[:, 0]))
            centers = (float(axes_edges[0, 1]) + span * 0.32, float(axes_edges[0, 1]) + span * 0.68)
            marks.extend(
                ((cross_position - half_span, center - 0.008), (cross_position + half_span, center + 0.008))
                for center in centers
            )
        else:
            cross_position = float(np.mean(axes_edges[:, 1]))
            centers = (float(axes_edges[0, 0]) + span * 0.32, float(axes_edges[0, 0]) + span * 0.68)
            marks.extend(
                ((center - 0.008, cross_position - half_span), (center + 0.008, cross_position + half_span))
                for center in centers
            )

    for start, end in marks:
        mark, = ax.plot(
            (start[0], end[0]),
            (start[1], end[1]),
            transform=ax.transAxes,
            color='#000000',
            linewidth=1.2,
            clip_on=False,
            zorder=8,
            path_effects=[withStroke(linewidth=3.2, foreground='white')],
        )
        mark.set_gid('axis-break-bar-mark')


def _directional_errors(
    errors: Sequence[float],
    direction: ErrorBarDirection,
) -> list[float] | list[list[float]]:
    """Return symmetric or one-sided error magnitudes for matplotlib."""
    if direction == 'both':
        return list(errors)
    zeros = [0.0] * len(errors)
    magnitudes = list(errors)
    return [zeros, magnitudes] if direction == 'top' else [magnitudes, zeros]


def _secondary_axis_config(config: PlotConfig) -> PlotConfig:
    """Return the primary-axis view of the independently stored secondary settings."""
    return replace(
        config,
        log_axis=config.secondary_log_axis,
        y_label=config.secondary_y_label,
        y_max=config.secondary_y_max,
        y_min=config.secondary_y_min,
        y_major_step=config.secondary_y_major_step,
        y_axis_break=config.secondary_y_axis_break,
        y_label_size=config.secondary_y_label_size,
        y_font_size=config.secondary_y_font_size,
    )


def _secondary_y_axis(ax: Axes, config: PlotConfig) -> Axes | None:
    """Create and style a right-side value axis when it is enabled for this layout."""
    if (
        not config.secondary_y_axis_enabled
        or config.chart in ('box', 'violin', 'box_violin')
        or (config.chart == 'bar' and config.orientation != 'vertical')
    ):
        return None
    secondary = ax.twinx()
    secondary.patch.set_visible(False)
    secondary.spines['left'].set_visible(False)
    secondary.spines['right'].set_visible(True)
    secondary.yaxis.set_label_position('right')
    secondary.yaxis.tick_right()
    return secondary


def _apply_scatter_value_axis(ax: Axes, series: Sequence[XYSeries], dataset: Dataset, config: PlotConfig) -> None:
    """Apply the scatter values, scale, ticks and label to one value axis."""
    points = [point.y for one in series for point in one.points]
    if config.log_axis:
        positive = [value for value in points if value > 0]
        if positive:
            ax.set_yscale('log')
            ax.set_ylim(
                config.y_min if config.y_min is not None else min(positive) / LOG_HEADROOM,
                config.y_max if config.y_max is not None else max(positive) * LOG_HEADROOM,
            )
    elif config.y_max is not None and points:
        ax.set_ylim(config.y_min if config.y_min is not None else min(points), config.y_max)
    if config.y_major_step:
        ax.yaxis.set_major_locator(MultipleLocator(config.y_major_step))
    _finish_value_axis(ax, dataset, config, horizontal=False)


def _summarize_scatter_series(series: XYSeries) -> tuple[XYSeries, tuple[float, ...]]:
    """Return one mean point and sample SD per x value in a scatter series."""
    replicates: dict[float | datetime, list[float]] = {}
    rows: dict[float | datetime, int] = {}
    for point in series.points:
        replicates.setdefault(point.x, []).append(point.y)
        rows.setdefault(point.x, point.row)
    x_values = tuple(replicates)
    means = tuple(fmean(replicates[x_value]) for x_value in x_values)
    deviations = tuple(stdev(replicates[x_value]) if len(replicates[x_value]) > 1 else 0.0 for x_value in x_values)
    summary = XYSeries(
        name=series.name,
        points=tuple(XYPoint(x_value, mean, rows[x_value]) for x_value, mean in zip(x_values, means, strict=True)),
    )
    return summary, deviations


def _apply_axis_line_width(ax: Axes, config: PlotConfig) -> None:
    """Draw the axis lines and the value axis tick marks at the requested thickness.

    Prism draws the axis line and its tick marks as one visual unit, so both are set
    together. Changing the line while leaving the ticks thin looks like a mistake rather
    than a choice.

    Visible spines are given the shared line width, including the right spine on a secondary
    value axis. Hidden spines, such as the primary right spine, remain hidden.

    Args:
        ax: The axes to restyle.
        config: Settings holding the optional thickness.

    """
    width = config.axis_line_width
    if width is None:
        return
    spines = (ax.spines['left'], ax.spines['bottom'], ax.spines['right'])
    for spine in spines:
        if spine.get_visible():
            spine.set_linewidth(width)
    ax.tick_params(axis='y', which='major', width=width)


def _draw_reference_lines(ax: Axes, lines: Sequence[ReferenceLine]) -> None:
    """Draw guide lines without allowing them to change the limits chosen for the data.

    Args:
        ax: The axes carrying the graph.
        lines: Reference lines to draw in data coordinates.

    """
    if not lines:
        return
    x_limits, y_limits = ax.get_xlim(), ax.get_ylim()
    autoscale_x, autoscale_y = ax.get_autoscalex_on(), ax.get_autoscaley_on()
    for line in lines:
        draw = ax.axhline if line.orientation == 'horizontal' else ax.axvline
        draw(
            line.position,
            color=line.color,
            linewidth=line.linewidth,
            linestyle=line.linestyle,
            alpha=line.alpha,
            zorder=3.5,
        )
    ax.set_xlim(x_limits)
    ax.set_ylim(y_limits)
    ax.set_autoscalex_on(autoscale_x)
    ax.set_autoscaley_on(autoscale_y)


def _apply_font_sizes(ax: Axes, config: PlotConfig) -> None:
    """Apply the requested font sizes to the axis tick labels and the title.

    Each axis is sized by its own setting where it has one, and by the shared
    ``font_size`` otherwise. That fallback is what keeps a file written before the axes
    could be sized apart, and a caller that only sets the shared size, drawn exactly as it
    was rather than as one axis silently reverting to the default.

    Args:
        ax: The axes to restyle.
        config: Settings holding the optional sizes.

    """
    # Both axes carry tick labels, and on a scatter plot the x axis carries the independent
    # variable, so an axis with no size of its own still follows the shared one.
    y_size = config.y_font_size or config.font_size
    x_size = config.x_font_size or config.font_size
    if y_size:
        ax.tick_params(axis='y', labelsize=y_size)
    if x_size:
        ax.tick_params(axis='x', labelsize=x_size)
    if config.title_size:
        ax.title.set_fontsize(config.title_size)


def legend_above(config: PlotConfig) -> bool:
    """Return whether the legend is drawn in a band above the plotting area.

    Only that placement takes room away from the top of the plot, so it is what decides
    both how far down the axes start and how much clearance the title needs.

    Args:
        config: Settings deciding whether and where the legend is drawn.

    Returns:
        ``True`` when the legend sits above the plot.

    """
    return config.show_legend and config.legend_position == 'above'


def legend_entries(samples: tuple[Sample, ...], config: PlotConfig) -> int:
    """Return how many names a bar graph's legend lists.

    A grouped graph names each named group once rather than repeating it for every bar in it.
    Ungrouped samples keep their own legend entries.

    Args:
        samples: Samples in plotting order.
        config: Settings holding the grouped layout choice.

    Returns:
        The number of entries the legend will carry.

    """
    if not config.grouped_layout:
        return len(samples)
    return len({sample.group for sample in samples if sample.group}) + sum(not sample.group for sample in samples)


def legend_rows(entries: int, config: PlotConfig) -> int:
    """Return how many rows a legend of this many entries is drawn in.

    A legend above the plot is laid out in as many columns as it has room for and wraps onto
    a further row when the names do not all fit. The title has to clear the whole of it, so
    the number of rows is what sizes the band the plot gives up.

    Args:
        entries: How many names the legend lists.
        config: Settings deciding whether the legend is drawn and where.

    Returns:
        The row count, or ``0`` when there is no legend above the plot to make room for.

    """
    if not legend_above(config) or entries <= 0:
        return 0
    columns = LEGEND_PLACEMENTS[config.legend_position][2]
    return -(-entries // max(columns, 1))


def _top_margin(config: PlotConfig, rows: int = 1) -> float:
    """Return where the top of the plotting area sits, as a share of the figure height.

    The plot gives up the band a legend above it needs, one band per row, and the band a
    title needs on top of that. A graph with neither keeps the margins it has always had, so
    an untitled graph without a legend is drawn exactly as it was.

    The result is clamped so the plot is never left with no height at all. A sheet with a
    great many samples would otherwise ask for more band than the figure has, and
    ``subplots_adjust`` rejects a bottom at or above the top outright rather than drawing
    something squeezed. Losing height to the legend is the lesser failure.

    Args:
        config: Settings holding the title, the legend and where the legend sits.
        rows: How many rows the legend above the plot is drawn in.

    Returns:
        The top margin for :meth:`~matplotlib.figure.Figure.subplots_adjust`.

    """
    # ``TOP_MARGIN`` already reserves the room one legend row takes, so only the rows beyond
    # the first are taken off it. That keeps a one row legend drawn exactly as it always was.
    # A titled graph gives up the title's own height as well, so the title has room to sit in
    # rather than having to be pushed against the top edge.
    extra = LEGEND_BAND * (max(rows, 1) - 1) if legend_above(config) else 0.0
    top = (TOP_MARGIN - extra) if legend_above(config) else NO_LEGEND_TOP_MARGIN
    if config.title:
        # The title hangs above the legend and is as tall as the text size asks for, so the
        # plot gives up that much as well. Measuring it here rather than assuming the default
        # is what lets a large title still fit above a legend that already fills the band.
        top -= _title_height(config) + TITLE_LEGEND_GAP + TITLE_TOP_GAP / 72.0 / FIGURE_HEIGHT
    # Enough is always left for the axes and the room the group bands need below them.
    return max(top, MIN_TOP_MARGIN)


def _right_margin(config: PlotConfig) -> float:
    """Return where the right edge of the plotting area sits, as a share of the width.

    A legend beside the plot is drawn outside it, so the plot gives up the width the names
    need. Every other placement, including a horizontal graph, keeps the full width it has
    always had.

    Args:
        config: Settings deciding whether and where the legend is drawn.

    Returns:
        The right margin for :meth:`~matplotlib.figure.Figure.subplots_adjust`.

    """
    if config.show_legend and config.legend_position == 'right':
        return LEGEND_RIGHT_MARGIN
    return RIGHT_MARGIN


def _bottom_margin(config: PlotConfig, has_group_bands: bool = False) -> float:
    """Return where the bottom of the plotting area sits, as a share of the height.

    Turning the sample names makes them taller, because the text now reaches up and to the
    side rather than straight down, so the room below the plot has to grow with the turn.
    A grouped graph reserves another band below those names for its group markers.

    Args:
        config: Settings holding the label rotation.
        has_group_bands: Whether a named group band is drawn below the sample labels.

    Returns:
        The bottom margin for :meth:`~matplotlib.figure.Figure.subplots_adjust`.

    """
    sample_labels = ROTATION_MARGIN * abs(config.label_rotation) / 90.0
    group_band = _group_band_margin(config) if has_group_bands else 0.0
    return BOTTOM_MARGIN + sample_labels + group_band


def _left_margin(config: PlotConfig, has_group_bands: bool = False) -> float:
    """Return where the left edge of the plotting area sits, as a share of the width.

    A horizontal graph lays the sample names down the side, and turning them widens that
    column, so the margin grows with the turn for the same reason the bottom one does.

    Args:
        config: Settings holding the label rotation.
        has_group_bands: Whether a named group band is drawn beside the sample labels.

    Returns:
        The left margin for :meth:`~matplotlib.figure.Figure.subplots_adjust`.

    """
    sample_labels = ROTATION_MARGIN * abs(config.label_rotation) / 90.0
    group_band = _group_band_margin(config) if has_group_bands else 0.0
    return LEFT_MARGIN + sample_labels + group_band


def _group_band_margin(config: PlotConfig) -> float:
    """Return the extra outer margin needed when rotated sample labels have a group band."""
    return ROTATION_MARGIN * abs(math.sin(math.radians(config.label_rotation)))


def _apply_title(fig: Figure, ax: Axes, config: PlotConfig) -> None:
    """Write the plot title above the graph, inside the figure.

    The title is placed in figure coordinates rather than as the axes title. With a legend
    above the graph it is hung above the legend; without one it sits just above the axes.

    Where it hangs is measured from the legend itself rather than worked out from the margins.
    A legend's height depends on how many rows its names wrap onto and on the font they are
    written in, neither of which the margins know: estimating it left the title printed across
    the legend names as soon as there were more than a handful of samples. Measuring the drawn
    legend is what makes the two keep apart however long the names are.

    Args:
        fig: The figure the title belongs to.
        ax: The axes whose width the title is centred over.
        config: Settings holding the title text, its position and its font.

    """
    if not config.title:
        return
    legend = ax.get_legend() if legend_above(config) else None
    height = _title_height(config)
    figure_height = float(fig.get_size_inches()[1])
    title_height_in = height * FIGURE_HEIGHT
    ceiling = 1.0 - (TITLE_TOP_GAP / 72.0 + title_height_in) / figure_height
    if legend is None:
        # The plot takes back the legend band when there is no legend, so the title follows
        # the plot instead of staying behind at the top edge of the figure.
        axes_top = ax.get_position().y1
        bottom = axes_top + TITLE_LEGEND_GAP * FIGURE_HEIGHT / figure_height
        bottom = min(bottom, ceiling)
    else:
        # The legend is drawn in the band above the plot, so its own top edge is where the
        # title has to start. The figure is drawn first, because the legend's extent is only
        # known once it has been laid out.
        fig.canvas.draw()
        legend_top = legend.get_window_extent().y1 / fig.bbox.height
        bottom = min(legend_top + TITLE_LEGEND_GAP * FIGURE_HEIGHT / figure_height, ceiling)
    text = fig.text(
        (ax.get_position().x0 + ax.get_position().x1) / 2,
        bottom,
        config.title,
        ha='center',
        va='bottom',
        fontsize=rcParams['axes.titlesize'],
    )
    if config.title_size:
        text.set_fontsize(config.title_size)
    if config.title_font:
        text.set_fontfamily(_usable_font(config.title_font))
    # The axes title is cleared so a title is never drawn twice, once here and once there.
    ax.set_title('')


def _fix_axes_dimensions(fig: Figure, ax: Axes, config: PlotConfig) -> None:
    """Grow the figure around the requested physical plotting-area dimensions.

    The axes position already accounts for the margins reserved by the renderer. Scaling the
    whole figure from that final position keeps the axes at their chosen physical size while
    leaving those margins and their artists outside the plot.

    Args:
        fig: Figure whose overall size is to be adjusted.
        ax: Axes whose physical width and height are fixed.
        config: Settings holding the requested lengths in centimeters.

    Raises:
        ValueError: If either requested length is not a finite positive number.

    """
    position = ax.get_position()
    width, height = position.width, position.height
    if width <= 0 or height <= 0:
        raise ValueError('The plot margins leave no room for the axes.')
    figure_width, figure_height = _canvas_size(config)
    left_in = position.x0 * FIGURE_WIDTH
    bottom_in = position.y0 * FIGURE_HEIGHT
    axis_width_in = config.x_axis_length_cm / 2.54
    axis_height_in = config.y_axis_length_cm / 2.54
    if left_in + axis_width_in > figure_width or bottom_in + axis_height_in > figure_height:
        raise ValueError('The reserved plot margins exceed the available figure canvas.')
    fig.set_size_inches(figure_width, figure_height)
    ax.set_position(
        (
            left_in / figure_width,
            bottom_in / figure_height,
            axis_width_in / figure_width,
            axis_height_in / figure_height,
        )
    )


def _canvas_size(config: PlotConfig) -> tuple[float, float]:
    """Return the fixed overall figure size for the configured axes and margin capacities.

    Args:
        config: Settings holding the requested physical axis lengths.

    Returns:
        Figure width and height in inches.

    Raises:
        ValueError: If either requested length is not a finite positive number.

    """
    width_cm = config.x_axis_length_cm
    height_cm = config.y_axis_length_cm
    if not math.isfinite(width_cm) or width_cm <= 0:
        raise ValueError('The X axis length must be a finite positive number of centimeters.')
    if not math.isfinite(height_cm) or height_cm <= 0:
        raise ValueError('The Y axis length must be a finite positive number of centimeters.')
    return (
        CANVAS_LEFT_IN + width_cm / 2.54 + CANVAS_RIGHT_IN,
        CANVAS_BOTTOM_IN + height_cm / 2.54 + CANVAS_TOP_IN,
    )


def _empty_figure(config: PlotConfig) -> Figure:
    """Create a blank figure using the same fixed canvas as a graph with these settings."""
    return new_figure(*_canvas_size(config))


def _title_height(config: PlotConfig) -> float:
    """Return the height the plot title occupies, as a share of the figure height.

    The title is hung from the top of the figure, so only its own height is needed here:
    where it sits relative to the legend is settled by the band the plot gave up for that.

    Args:
        config: Settings holding the title, its size and its font.

    Returns:
        The height of one line of title text, in figure coordinates.

    """
    size = config.title_size or rcParams['axes.titlesize']
    # A point size is a height on the page, and a figure fraction is a share of the page, so
    # the text height is converted through the figure's own height in inches. Dividing by the
    # number of points to an inch alone would be correct only for a one inch tall figure.
    return float(size) * TITLE_HEIGHT_FACTOR / 72.0 / FIGURE_HEIGHT


def _usable_font(family: str) -> str:
    """Return a font family matplotlib can actually draw with.

    A family that is not installed is silently replaced by the default one, which would
    leave the field showing a choice the graph ignored. Falling back to the family Prism
    prefers keeps the rest of the figure consistent, and the choice stays visible in the
    window as the one that was asked for.

    Args:
        family: The font family chosen in the window.

    Returns:
        The family to draw with, which is the one chosen when it is available.

    """
    available = {font.name for font in font_manager.fontManager.ttflist}
    return family if family in available else resolve_font()


def _point_marks(config: PlotConfig, name: str, color: str) -> tuple[str, str]:
    """Return the marker a point is drawn with and the colour inside it.

    The shape is the one chosen for that series or sample where one was, and the whole
    graph's shape otherwise, so a graph can be set at once and a single series pulled out of
    it afterwards without the rest having to be chosen again.

    Prism draws a point as an open symbol, so the shape is a choice about the outline and the
    centre is left the colour of the page. A cross and a star are strokes with no interior to
    leave white, and drawn open they are two bare lines that vanish against the page, so those
    are filled with the colour of the point itself.

    Args:
        config: Settings holding the chosen shapes.
        name: Name of the sample or scatter series the point belongs to.
        color: The colour the point is drawn in.

    Returns:
        The marker and the colour to fill it with.

    """
    point_type = config.point_types.get(name, config.point_type)
    marker = POINT_MARKERS[point_type]
    fill = color if point_type in SOLID_POINTS else POINT_FACE
    return marker, fill


def _legend_handles(
    names: Sequence[str],
    group_names: Sequence[str],
    colors: list[str],
    grouped: bool,
) -> list[Patch]:
    """Return the legend swatches, one per sample or one per group.

    In the Prism grouped layout a condition such as an age band repeats inside every group,
    so listing one entry per bar would print the same label several times. The legend then
    names each named group once and gives each ungrouped sample its own entry.

    A scatter series is named the way a sample is, so one function serves both graphs.

    Args:
        names: Name of each sample or scatter series in plotting order.
        group_names: Group of each entry, which is its own name for a scatter series.
        colors: Fill colour per entry, positionally matching ``names``.
        grouped: Whether the legend should name groups rather than individual entries.

    Returns:
        The swatches to hand to the legend.

    """
    if not grouped:
        return [
            Patch(facecolor=color, edgecolor=BAR_EDGE, label=name) for name, color in zip(names, colors, strict=True)
        ]

    handles: list[Patch] = []
    seen: set[str] = set()
    for index, (group, color) in enumerate(zip(group_names, colors, strict=True)):
        if not group:
            handles.append(Patch(facecolor=color, edgecolor=BAR_EDGE, label=names[index]))
            continue
        if group in seen:
            continue
        seen.add(group)
        handles.append(Patch(facecolor=color, edgecolor=BAR_EDGE, label=group))
    return handles


def _add_legend(
    ax: Axes,
    names: Sequence[str],
    group_names: Sequence[str],
    colors: list[str],
    legend_size: int | None = None,
    grouped: bool = False,
    position: LegendPosition = 'above',
    legend_font: str | None = None,
) -> None:
    """Add a frameless legend naming either every entry or every group.

    Where it sits is the user's choice. Above the plot and beside it both keep the names
    clear of the bars, the first by giving the plot a band at the top and the second by
    narrowing it; the third sits on the plot, which is compact but can cover a tall bar.

    Args:
        ax: The axes to add the legend to.
        names: Name of each sample or scatter series in plotting order.
        group_names: Group of each entry, which is its own name for a scatter series.
        colors: Fill colour per entry.
        legend_size: Optional text size, or ``None`` for the Prism default.
        grouped: Whether the legend names groups rather than individual entries.
        position: Where the legend sits relative to the plot.
        legend_font: Optional font family for the names, or ``None`` for the figure family.

    """
    handles = _legend_handles(names, group_names, colors, grouped)
    loc, anchor, columns = LEGEND_PLACEMENTS[position]
    legend = ax.legend(
        handles=handles,
        loc=loc,
        bbox_to_anchor=anchor,
        ncol=min(len(handles), columns),
        borderaxespad=0.0,
        columnspacing=1.4,
        handlelength=1.6,
        fontsize=legend_size,
    )
    if legend_font:
        family = _usable_font(legend_font)
        for text in legend.get_texts():
            text.set_fontfamily(family)


def tag_bars(figure: Figure, bars: BarContainer, names: Sequence[str]) -> None:
    """Record which sample each bar belongs to, so a click can select it.

    The mapping is stored on the figure because the bars are rebuilt on every redraw and a
    Tk click event carries no reference to the artist it hit.

    Each patch is also made pickable. Without that, matplotlib never emits a ``pick_event``
    for it and the window has nothing to react to, so the mapping would sit on the figure
    unread. A rectangle is picked by point containment, so no pick radius is needed and the
    clickable area is exactly the bar.

    Args:
        figure: The figure the bars were drawn on.
        bars: The container returned by ``Axes.bar``.
        names: Sample names in the same order as the bars.

    """
    tag_artists(figure, bars.patches, names)


def tag_artists(figure: Figure, artists: Iterable[Artist], names: Sequence[str]) -> None:
    """Map each artist to its sample name and make it clickable.

    The replicate points are drawn on top of their bar, so they are tagged as well: a click
    that lands on a point would otherwise miss the bar underneath it, since the point is the
    artist actually under the cursor.

    Existing entries are kept rather than replaced, so the bars and the points can be
    tagged independently on the same figure.

    Args:
        figure: The figure the artists were drawn on.
        artists: Artists to make clickable, such as a bar's patches or a points line.
        names: Sample names, positionally matching ``artists``.

    """
    mapping: dict[int, str] = dict(getattr(figure, 'sample_by_bar', {}))
    for artist, name in zip(artists, names, strict=False):
        artist.set_picker(True)
        mapping[id(artist)] = name
    figure.sample_by_bar = mapping  # type: ignore[attr-defined]


def _add_group_bands(
    ax: Axes,
    layout: BarLayout,
    line_width: float = DEFAULT_LINE_WIDTH,
    horizontal: bool = False,
    rotation: float = 0.0,
) -> None:
    """Draw the Prism group markers beside the sample names.

    Each group gets a plain line spanning its conditions and its name centred on it. Lines
    that would carry no information, meaning a group whose only bar is already labelled with
    the group name, are skipped.

    The line follows the data on whichever axis the bars are laid out along and uses axes
    fractions on the other, which places it outside the plotting area while keeping it
    aligned with the bars it describes.

    Args:
        ax: The axes to add the bands to.
        layout: Bar positions and group spans.
        line_width: Thickness of the band lines in points.
        horizontal: Whether the bars run along the x axis instead of the y axis.
        rotation: Sample-label angle, used to place the group band below rotated names.

    """
    band_offset = GROUP_BAND_ROTATION_CLEARANCE * abs(math.sin(math.radians(rotation)))
    line_position = BAND_LINE_Y - band_offset
    text_position = BAND_TEXT_Y - band_offset
    transform = (
        blended_transform_factory(ax.transAxes, ax.transData)
        if horizontal
        else blended_transform_factory(ax.transData, ax.transAxes)
    )
    for span in layout.groups:
        if not span.name:
            continue
        if horizontal:
            ax.plot(
                [line_position, line_position],
                [span.left, span.right],
                transform=transform,
                clip_on=False,
                color=BAR_EDGE,
                linewidth=line_width,
                zorder=2,
            )
            ax.text(
                text_position,
                span.center,
                span.name,
                transform=transform,
                clip_on=False,
                ha='right',
                va='center',
                rotation=90,
                fontsize=10,
            )
            continue
        ax.plot(
            [span.left, span.right],
            [line_position, line_position],
            transform=transform,
            clip_on=False,
            color=BAR_EDGE,
            linewidth=line_width,
            zorder=2,
        )
        ax.text(
            span.center,
            text_position,
            span.name,
            transform=transform,
            clip_on=False,
            ha='center',
            va='top',
            fontsize=10,
        )


def _add_sample_labels(
    ax: Axes,
    layout: BarLayout,
    samples: tuple[Sample, ...],
    horizontal: bool = False,
    label_size: int | None = None,
    rotation: float = 0.0,
) -> None:
    """Label each bar with its condition name on a tickless secondary axis.

    The group names are not repeated here; they are drawn by :func:`_add_group_bands`.
    A sample that is named after its group keeps its name, because that name is the only
    description the bar gets.

    A horizontal graph labels down the left hand side instead of along the bottom, so the
    names have room to be read rather than being squeezed under a narrow plot.

    The names are the x axis labels of a bar graph, so they are sized by the x axis text
    size. They are the long labels that start to overlap once there are more than a few
    samples, which is why that size is worth having on its own, and why they may be turned
    to make room for one another.

    The labels live on a secondary axis, which is created here and then discarded. The
    rotation therefore has to be applied while it is still in hand: it cannot be reached
    through the primary axes afterwards, because a later call to ``secondary_xaxis`` builds
    a new axis rather than returning this one.
    """
    size = label_size or SAMPLE_LABEL_FONT
    names = [sample.name for sample in samples]
    if horizontal:
        ax.set_yticks([])
        ax.tick_params(axis='y', length=0)
        secondary = ax.secondary_yaxis('left')
        secondary.set_yticks(list(layout.centers), labels=names)
        secondary.tick_params(axis='y', length=0, pad=2, labelsize=size)
        secondary.spines['left'].set_visible(False)
        _rotate_labels(secondary, 'y', rotation)
        return
    ax.set_xticks([])
    ax.tick_params(axis='x', length=0)
    secondary = ax.secondary_xaxis('bottom')
    secondary.set_xticks(list(layout.centers), labels=names)
    secondary.tick_params(axis='x', length=0, pad=2, labelsize=size)
    secondary.spines['bottom'].set_visible(False)
    _rotate_labels(secondary, 'x', rotation)


def _rotate_labels(axes: SecondaryAxis, axis: TickAxis, rotation: float) -> None:
    """Turn a set of tick labels, anchoring them so they stay under their own bar.

    Matplotlib rotates a label about its centre, which at forty five degrees leaves the top
    of the text leaning over the neighbouring bar. Pulling the anchor back to the tick mark
    keeps each name attached to the bar it belongs to, which is the whole point of the
    setting.

    Args:
        axes: The secondary axes carrying the labels.
        axis: Which of their axes the labels sit on.
        rotation: How far to turn them, in degrees. ``0.0`` leaves them as they are.

    """
    if not rotation:
        return
    axes.tick_params(axis=axis, labelrotation=rotation)
    align: HorizontalAlign = 'right' if rotation > 0 else 'left'
    labels = axes.get_xticklabels() if axis == 'x' else axes.get_yticklabels()
    for label in labels:
        label.set_horizontalalignment(align)


def _grouped_samples(samples: tuple[Sample, ...], config: PlotConfig) -> tuple[Sample, ...]:
    """Return the samples with any user group override applied.

    Overriding a group never changes the data read from the worksheet, so the original
    grouping is recovered by simply dropping the override.

    Args:
        samples: Samples in plotting order.
        config: Settings holding the per-sample group overrides.

    Returns:
        The same samples, with ``group`` replaced wherever an override exists.

    """
    return tuple(
        sample
        if sample.name not in config.group_overrides
        else replace(sample, group=config.group_overrides[sample.name])
        for sample in samples
    )


def plot_dataset(dataset: Dataset, config: PlotConfig | None = None) -> Figure:
    """Draw the graph described by ``config``.

    A bar graph summarises a column of replicates: bars are grouped by ``Sample.group`` and
    sub spaced by condition, each bar carries a mean with error bars, and every replicate is
    drawn on top as an open circle. A scatter plot instead draws the paired x and y values
    read from the sheet, one point per row. Box and violin graphs show the distribution of
    each sample's replicates, and the combined graph overlays a box on its violin.

    Args:
        dataset: The parsed experiment.
        config: Optional presentation settings; defaults are used when omitted.

    Returns:
        A styled matplotlib figure.

    """
    settings = config or PlotConfig()
    if settings.chart == 'scatter':
        figure = plot_scatter(dataset, settings)
    elif settings.chart == 'bar':
        figure = plot_bars(dataset, settings)
    else:
        figure = plot_distributions(dataset, settings)
    _draw_text_annotations(figure, settings.annotations)
    return figure


def _draw_text_annotations(figure: Figure, annotations: Sequence[TextAnnotation]) -> None:
    """Draw annotations in normalized coordinates within the primary plot axes."""
    if not figure.axes:
        return
    ax = figure.axes[0]
    for index, annotation in enumerate(annotations):
        artist = ax.text(
            annotation.x,
            annotation.y,
            annotation.text,
            transform=ax.transAxes,
            horizontalalignment='center',
            verticalalignment='center',
            fontsize=annotation.size,
            fontfamily=_usable_font(annotation.font),
            color=annotation.color,
            zorder=10,
            picker=True,
        )
        artist.set_gid(f'graph-annotation-{index}')


def plot_bars(dataset: Dataset, config: PlotConfig | None = None) -> Figure:
    """Draw a grouped bar graph with individual replicate points, Prism style.

    In a vertical graph, samples assigned to an enabled secondary axis use the right-hand
    value scale while retaining their category positions.

    Args:
        dataset: The parsed experiment.
        config: Optional presentation settings; defaults are used when omitted.

    Returns:
        A styled matplotlib figure, or an empty one when the sheet held no samples.

    """
    settings = config or PlotConfig()
    samples = dataset.ordered(settings.sample_order)
    if not samples:
        return _empty_figure(settings)

    apply_graphpad_style()
    fig = new_figure()
    ax: Axes = fig.add_subplot()
    grouped = _grouped_samples(samples, settings)
    groups = tuple(dict.fromkeys(sample.group for sample in grouped if sample.group))
    layout = compute_layout(grouped, groups, settings.grouped_layout)
    colors = _colors(grouped, groups, settings)
    horizontal = settings.orientation in ('horizontal', 'inverted')
    secondary_ax = _secondary_y_axis(ax, settings)
    secondary_names = set(settings.secondary_y_axis_samples) if secondary_ax is not None else set()
    primary_indices = [index for index, sample in enumerate(samples) if sample.name not in secondary_names]
    secondary_indices = [index for index, sample in enumerate(samples) if sample.name in secondary_names]

    means = [sample.mean for sample in samples]
    bar_width = settings.bar_line_width or DEFAULT_LINE_WIDTH
    edges = [settings.edge_colors.get(sample.name, BAR_EDGE) for sample in samples]
    alphas = [settings.alphas.get(sample.name, 1.0) for sample in samples]
    hatches = [settings.hatches.get(sample.name, '') for sample in samples]
    errors = [sample.error(settings.error_kind) for sample in samples]
    axis_broken_bars: dict[Axes, list[Rectangle]] = {}
    primary_samples = tuple(samples[index] for index in primary_indices)
    secondary_samples = tuple(samples[index] for index in secondary_indices)
    for target_ax, indices in ((ax, primary_indices), (secondary_ax, secondary_indices)):
        if target_ax is None or not indices:
            continue
        target_means = [means[index] for index in indices]
        target_centers = [layout.centers[index] for index in indices]
        target_errors = [errors[index] for index in indices]
        target_samples = [samples[index] for index in indices]
        target_colors = [colors[index] for index in indices]
        target_edges = [edges[index] for index in indices]
        target_alphas = [alphas[index] for index in indices]
        target_hatches = [hatches[index] for index in indices]
        if horizontal:
            bars = target_ax.barh(
                target_centers,
                target_means,
                height=layout.width,
                color=target_colors,
                edgecolor=target_edges,
                hatch=target_hatches,
                linewidth=bar_width,
                align='center',
                zorder=2,
            )
        else:
            bars = target_ax.bar(
                target_centers,
                target_means,
                width=layout.width,
                color=target_colors,
                edgecolor=target_edges,
                hatch=target_hatches,
                linewidth=bar_width,
                align='center',
                zorder=2,
            )
        for patch, alpha in zip(bars.patches, target_alphas, strict=True):
            patch.set_alpha(alpha)
        tag_bars(fig, bars, [sample.name for sample in target_samples])
        axis_broken_bars[target_ax] = list(bars.patches)

        # Error bars follow each subset onto the axis its values are measured against.
        directional_errors = _directional_errors(target_errors, settings.error_bar_direction)
        if horizontal:
            target_ax.errorbar(
                target_means,
                target_centers,
                xerr=directional_errors,
                fmt='none',
                ecolor=ERROR_COLOR,
                elinewidth=bar_width,
                capsize=3.0,
                capthick=bar_width,
                zorder=4,
            )
        else:
            target_ax.errorbar(
                target_centers,
                target_means,
                yerr=directional_errors,
                fmt='none',
                ecolor=ERROR_COLOR,
                elinewidth=bar_width,
                capsize=3.0,
                capthick=bar_width,
                zorder=4,
            )

        if not settings.show_points:
            continue
        for center, sample, color, alpha in zip(
            target_centers, target_samples, target_colors, target_alphas, strict=True
        ):
            offsets = [
                center + _jitter_offset(index, sample.n, settings.jitter) * layout.width for index in range(sample.n)
            ]
            # The points sit on their own bar, so the axis the bars are measured along carries
            # the centre and the other axis carries the value being measured. Swapping these
            # two would plot the values along the bar axis and stretch the graph to fit them.
            along, across = (list(sample.values), offsets) if horizontal else (offsets, list(sample.values))
            marker, fill = _point_marks(settings, sample.name, color)
            points = target_ax.plot(
                along,
                across,
                linestyle='none',
                # The colour is given explicitly rather than left to the cycle, so a replicate
                # point is the colour of its own bar even though it draws no line.
                color=color,
                marker=marker,
                markersize=4.0,
                markerfacecolor=fill,
                markeredgecolor=color,
                markeredgewidth=1.0,
                alpha=alpha,
                zorder=5,
            )
            # The points sit on top of their own bar, so they carry the sample name too and
            # a click on a point selects the same sample as a click on the bar beneath it.
            tag_artists(fig, points, [sample.name])

    _apply_value_axis(ax, primary_samples, dataset, settings, horizontal)
    if secondary_ax is not None:
        _apply_value_axis(
            secondary_ax,
            secondary_samples,
            dataset,
            _secondary_axis_config(settings),
        )
    # The sample names are the x axis labels of a bar graph, so they follow the x axis text
    # size. A horizontal graph lays them down the side, which is still the x axis turned on
    # its side, so the same size applies either way round.
    _add_sample_labels(ax, layout, samples, horizontal, settings.x_font_size, settings.label_rotation)
    has_group_bands = any(span.name for span in layout.groups)
    _add_group_bands(ax, layout, bar_width, horizontal, settings.label_rotation)
    # The axis the bars are laid out along is pinned to their span rather than left to
    # autoscale. Matplotlib sizes a bar chart correctly on its own, but any artist that
    # reaches further out, such as a replicate point drawn at the wrong coordinate, would
    # otherwise stretch the graph and squeeze every bar into a corner.
    if horizontal:
        ax.set_ylim(layout.left, layout.right)
    else:
        ax.set_xlim(layout.left, layout.right)
    _apply_minor_ticks(ax, settings)
    if secondary_ax is not None:
        _apply_minor_ticks(secondary_ax, settings, x_axis=False)
    _draw_reference_lines(ax, settings.reference_lines)
    if settings.show_legend:
        _add_legend(
            ax,
            [sample.name for sample in samples],
            [sample.group for sample in grouped],
            colors,
            settings.legend_size,
            settings.grouped_layout,
            settings.legend_position,
            settings.legend_font,
        )
    # The group bands are drawn outside the axes, so tight_layout cannot account for them
    # and the room for them is reserved explicitly, on whichever side they are drawn.
    rows = legend_rows(legend_entries(grouped, settings), settings)
    if horizontal:
        fig.subplots_adjust(
            left=_left_margin(settings, has_group_bands),
            right=_right_margin(settings),
            top=_top_margin(settings, rows),
        )
    else:
        fig.subplots_adjust(
            bottom=_bottom_margin(settings, has_group_bands),
            right=_right_margin(settings),
            top=_top_margin(settings, rows),
        )
    # The title is written last, because it is placed from the margins just set rather than
    # from the axes, and those are only final here.
    _fix_axes_dimensions(fig, ax, settings)
    _apply_axis_break(ax, settings.y_axis_break, 'x' if horizontal else 'y')
    _add_bar_break_marks(ax, axis_broken_bars.get(ax, ()), settings.y_axis_break, horizontal)
    if secondary_ax is not None:
        _apply_axis_break(secondary_ax, settings.secondary_y_axis_break, 'y')
        _add_bar_break_marks(
            secondary_ax,
            axis_broken_bars.get(secondary_ax, ()),
            settings.secondary_y_axis_break,
            False,
        )
    _apply_title(fig, ax, settings)
    return fig


def _jitter_offset(index: int, total: int, jitter: float) -> float:
    """Return a symmetric horizontal offset in bar widths for replicate ``index``."""
    if not jitter or total < 2:
        return 0.0
    return (index - (total - 1) / 2) * jitter


def plot_distributions(dataset: Dataset, config: PlotConfig | None = None) -> Figure:
    """Draw box, violin, or overlaid box-and-violin summaries for each sample.

    The sample positions and group spacing follow the bar graph layout. A violin cannot
    estimate a density from fewer than two distinct values, so such samples are represented
    by their individual points and a short line at the observed value instead.

    Args:
        dataset: The parsed experiment.
        config: Optional presentation settings; defaults are used when omitted.

    Returns:
        A styled matplotlib figure, or an empty one when the sheet held no samples.

    """
    settings = config or PlotConfig(chart='box')
    samples = dataset.ordered(settings.sample_order)
    if not samples:
        return _empty_figure(settings)

    apply_graphpad_style()
    fig = new_figure()
    ax: Axes = fig.add_subplot()
    grouped = _grouped_samples(samples, settings)
    groups = tuple(dict.fromkeys(sample.group for sample in grouped if sample.group))
    layout = compute_layout(grouped, groups, settings.grouped_layout)
    colors = _colors(grouped, groups, settings)
    horizontal = settings.orientation in ('horizontal', 'inverted')
    line_width = settings.bar_line_width or DEFAULT_LINE_WIDTH
    box_width = layout.width * (0.32 if settings.chart == 'box_violin' else 0.68)
    violin_width = layout.width * 0.82
    combined = settings.chart == 'box_violin'
    draw_box = settings.chart in ('box', 'box_violin')
    draw_violin = settings.chart in ('violin', 'box_violin')

    for sample, center, color in zip(samples, layout.centers, colors, strict=True):
        if not sample.values:
            continue
        alpha = settings.alphas.get(sample.name, 1.0)
        edge = settings.edge_colors.get(sample.name, BAR_EDGE)
        values = list(sample.values)

        if draw_violin:
            if len(values) > 1 and min(values) < max(values):
                violin = ax.violinplot(
                    [values],
                    positions=[center],
                    widths=violin_width,
                    orientation='horizontal' if horizontal else 'vertical',
                    showmeans=False,
                    showmedians=False,
                    showextrema=False,
                )
                body = cast(list[PolyCollection], violin['bodies'])[0]
                body.set_facecolor(color)
                body.set_edgecolor(edge)
                body.set_linewidth(line_width)
                body.set_alpha((0.3 if combined else 1.0) * alpha)
                body.set_hatch(settings.hatches.get(sample.name, ''))
                body.set_zorder(1)
                tag_artists(fig, [body], [sample.name])
            else:
                observed = values[0]
                half_width = violin_width * 0.1
                coordinates = (
                    ([center - half_width, center + half_width], [observed, observed])
                    if not horizontal
                    else ([observed, observed], [center - half_width, center + half_width])
                )
                (mark,) = ax.plot(
                    *coordinates,
                    color=edge,
                    linewidth=line_width,
                    alpha=alpha,
                    solid_capstyle='round',
                    zorder=3,
                )
                tag_artists(fig, [mark], [sample.name])

        if draw_box:
            boxplot = ax.boxplot(
                [values],
                positions=[center],
                widths=box_width,
                orientation='horizontal' if horizontal else 'vertical',
                patch_artist=True,
                manage_ticks=False,
                flierprops={'markeredgecolor': edge, 'markerfacecolor': color},
            )
            box = boxplot['boxes'][0]
            box.set_facecolor(color)
            box.set_edgecolor(edge)
            box.set_linewidth(line_width)
            box.set_hatch(settings.hatches.get(sample.name, ''))
            box.set_alpha((0.65 if combined else 1.0) * alpha)
            for element in ('whiskers', 'caps', 'medians', 'fliers'):
                for artist in boxplot[element]:
                    artist.set_color(edge)
                    artist.set_alpha(alpha)
                    if element == 'fliers':
                        artist.set_markerfacecolor(color)
                    artist.set_linewidth(line_width)
            artists = [
                *boxplot['boxes'],
                *boxplot['whiskers'],
                *boxplot['caps'],
                *boxplot['medians'],
                *boxplot['fliers'],
            ]
            tag_artists(fig, artists, [sample.name] * len(artists))

        if settings.show_points:
            offsets = [
                center + _jitter_offset(point_index, sample.n, settings.jitter) * layout.width
                for point_index in range(sample.n)
            ]
            along, across = (values, offsets) if horizontal else (offsets, values)
            marker, fill = _point_marks(settings, sample.name, color)
            points = ax.plot(
                along,
                across,
                linestyle='none',
                color=color,
                marker=marker,
                markersize=4.0,
                markerfacecolor=fill,
                markeredgecolor=color,
                markeredgewidth=1.0,
                alpha=alpha,
                zorder=5,
            )
            tag_artists(fig, points, [sample.name])

    _apply_distribution_value_axis(ax, samples, dataset, settings, horizontal)
    _add_sample_labels(ax, layout, samples, horizontal, settings.x_font_size, settings.label_rotation)
    has_group_bands = any(span.name for span in layout.groups)
    _add_group_bands(ax, layout, line_width, horizontal, settings.label_rotation)
    if horizontal:
        ax.set_ylim(layout.left, layout.right)
    else:
        ax.set_xlim(layout.left, layout.right)
    _apply_minor_ticks(ax, settings)
    _draw_reference_lines(ax, settings.reference_lines)
    if settings.show_legend:
        _add_legend(
            ax,
            [sample.name for sample in samples],
            [sample.group for sample in grouped],
            colors,
            settings.legend_size,
            settings.grouped_layout,
            settings.legend_position,
            settings.legend_font,
        )
    rows = legend_rows(legend_entries(grouped, settings), settings)
    if horizontal:
        fig.subplots_adjust(
            left=_left_margin(settings, has_group_bands),
            right=_right_margin(settings),
            top=_top_margin(settings, rows),
        )
    else:
        fig.subplots_adjust(
            bottom=_bottom_margin(settings, has_group_bands),
            right=_right_margin(settings),
            top=_top_margin(settings, rows),
        )
    _fix_axes_dimensions(fig, ax, settings)
    _apply_axis_break(ax, settings.y_axis_break, 'x' if horizontal else 'y')
    _apply_title(fig, ax, settings)
    return fig


def _apply_distribution_value_axis(
    ax: Axes,
    samples: tuple[Sample, ...],
    dataset: Dataset,
    config: PlotConfig,
    horizontal: bool,
) -> None:
    """Fit the value axis to the full observed distributions instead of a zero baseline."""
    values = [value for sample in samples for value in sample.values]
    if config.log_axis:
        positive = [value for value in values if value > 0]
        if positive:
            low = config.y_min if config.y_min is not None else min(positive) / LOG_HEADROOM
            high = config.y_max if config.y_max is not None else max(positive) * LOG_HEADROOM
            if horizontal:
                ax.set_xscale('log')
                ax.set_xlim(low, high)
            else:
                ax.set_yscale('log')
                ax.set_ylim(low, high)
    elif values:
        minimum = min(values)
        maximum = max(values)
        padding = (maximum - minimum) * 0.05 or max(abs(maximum) * 0.05, 0.05)
        low = config.y_min if config.y_min is not None else minimum - padding
        high = config.y_max if config.y_max is not None else maximum + padding
        if horizontal:
            ax.set_xlim(low, high)
        else:
            ax.set_ylim(low, high)
    if config.y_major_step:
        if horizontal:
            ax.xaxis.set_major_locator(MultipleLocator(config.y_major_step))
        else:
            ax.yaxis.set_major_locator(MultipleLocator(config.y_major_step))
    _finish_value_axis(ax, dataset, config, horizontal)


def _datetime_locator(unit: TimeAxisUnit, step: int) -> mdates.DateLocator:
    """Build the date locator that matches a user's tick interval."""
    if step <= 0:
        raise ValueError('A date/time tick interval must be a positive whole number.')
    if unit == 'minutes':
        return mdates.MinuteLocator(interval=step)  # type: ignore[no-untyped-call]
    if unit == 'hours':
        return mdates.HourLocator(interval=step)  # type: ignore[no-untyped-call]
    if unit == 'days':
        return mdates.DayLocator(interval=step)  # type: ignore[no-untyped-call]
    if unit == 'weeks':
        return mdates.DayLocator(interval=step * 7)  # type: ignore[no-untyped-call]
    if unit == 'months':
        return mdates.MonthLocator(interval=step)  # type: ignore[no-untyped-call]
    return mdates.YearLocator(base=step)  # type: ignore[no-untyped-call]


def _matplotlib_x_value(value: float | datetime) -> float:
    """Return a numeric x coordinate, converting datetimes to matplotlib date numbers."""
    if isinstance(value, datetime):
        return float(mdates.date2num(value))  # type: ignore[no-untyped-call]
    return value


def plot_scatter(dataset: Dataset, config: PlotConfig | None = None) -> Figure:
    """Draw one mean Y and standard deviation per X as Prism style points.

    Replicate Y values sharing an X are summarized to a mean with sample-standard-deviation
    error bars. One series is drawn per Group/Condition, each in its own palette colour and
    named in the legend. A click on its mean or error bars selects that series. Chosen series
    may use the optional right-side value axis.

    A scatter plot has no bars or zero baseline, so the axis is framed around the summarized
    means and their error bars.

    Args:
        dataset: The parsed experiment, whose ``series`` hold the points.
        config: Optional presentation settings; defaults are used when omitted.

    Returns:
        A styled matplotlib figure, or an empty one when the sheet held no points.

    """
    settings = config or PlotConfig()
    raw_series = dataset.ordered_series(settings.series_order)
    all_x_values = [point.x for one in raw_series for point in one.points]
    has_datetime_x = any(isinstance(value, datetime) for value in all_x_values)
    if has_datetime_x and any(not isinstance(value, datetime) for value in all_x_values):
        raise ValueError('Scatter X values cannot mix numbers and date/time values.')
    if settings.x_axis_datetime and not has_datetime_x:
        raise ValueError('The date/time X axis requires date/time values in every scatter series.')
    summaries = tuple(_summarize_scatter_series(one) for one in raw_series)
    series = tuple(summary for summary, _deviations in summaries)
    deviations = tuple(deviations for _summary, deviations in summaries)
    if not series or not dataset.points:
        return _empty_figure(settings)

    apply_graphpad_style()
    fig = new_figure()
    ax: Axes = fig.add_subplot()
    secondary_ax = _secondary_y_axis(ax, settings)
    secondary_names = set(settings.secondary_y_axis_series) if secondary_ax is not None else set()
    primary_series = tuple(one for one in series if one.name not in secondary_names)
    secondary_series = tuple(one for one in series if one.name in secondary_names)
    names = [one.name for one in series]
    colors = _series_colors(names, settings)
    alphas = [settings.alphas.get(name, 1.0) for name in names]
    size = settings.point_size or DEFAULT_POINT_SIZE
    width = settings.bar_line_width or DEFAULT_LINE_WIDTH
    fitted: list[tuple[str, str, CurveFit]] = []
    skipped_fits: list[str] = []
    fit_axis_bounds: dict[Axes, list[float]] = {}

    connected = _connected_series(names, settings)
    for one, errors, color, alpha in zip(series, deviations, colors, alphas, strict=True):
        target_ax = secondary_ax if one.name in secondary_names and secondary_ax is not None else ax
        marker, fill = _point_marks(settings, one.name, color)
        x_values = [_matplotlib_x_value(point.x) for point in one.points]
        y_values = [point.y for point in one.points]
        if any(errors):
            drawn = target_ax.errorbar(
                x_values,
                y_values,
                yerr=_directional_errors(errors, settings.error_bar_direction),
                fmt=marker,
                linestyle='-' if one.name in connected else 'none',
                color=color,
                ecolor=ERROR_COLOR,
                markersize=size,
                markerfacecolor=fill,
                markeredgecolor=color,
                markeredgewidth=width,
                elinewidth=width,
                capsize=3,
                capthick=width,
                alpha=alpha,
                zorder=3,
            )
            data_line, cap_lines, bar_lines = drawn.lines
            artists = ([data_line] if data_line is not None else []) + list(cap_lines) + list(bar_lines)
            tag_artists(fig, artists, [one.name] * len(artists))
        else:
            line = target_ax.plot(
                x_values,
                y_values,
                linestyle='-' if one.name in connected else 'none',
                # The line is given the series colour explicitly. Left to itself matplotlib picks
                # the next colour off its cycle, which is not the colour of the points it joins.
                color=color,
                marker=marker,
                markersize=size,
                markerfacecolor=fill,
                markeredgecolor=color,
                markeredgewidth=width,
                alpha=alpha,
                zorder=3,
            )
            tag_artists(fig, line, [one.name])

    _apply_scatter_value_axis(ax, primary_series, dataset, settings)
    if secondary_ax is not None:
        _apply_scatter_value_axis(
            secondary_ax,
            secondary_series,
            dataset,
            _secondary_axis_config(settings),
        )
    if has_datetime_x:
        current_low, current_high = ax.get_xlim()
        x_low = _matplotlib_x_value(settings.x_start) if settings.x_start is not None else current_low
        x_high = _matplotlib_x_value(settings.x_end) if settings.x_end is not None else current_high
        if x_low >= x_high:
            automatic_span = max(current_high - current_low, 1 / 1440)
            if settings.x_start is not None and settings.x_end is None:
                x_high = x_low + automatic_span
            elif settings.x_end is not None and settings.x_start is None:
                x_low = x_high - automatic_span
        ax.set_xlim(x_low, x_high)
        locator = (
            _datetime_locator(settings.x_time_unit, settings.x_time_step)
            if settings.x_axis_datetime
            else mdates.AutoDateLocator()  # type: ignore[no-untyped-call]
        )
        ax.xaxis.set_major_locator(locator)
        ax.xaxis.set_major_formatter(
            mdates.ConciseDateFormatter(locator)  # type: ignore[no-untyped-call]
        )
    else:
        # The numeric x axis keeps its automatic lower end and the user's optional upper
        # limit and tick spacing.
        if settings.x_max is not None:
            ax.set_xlim(left=ax.get_xlim()[0], right=settings.x_max)
        if settings.x_major_step:
            ax.xaxis.set_major_locator(MultipleLocator(settings.x_major_step))
    # The x label is written after the shared axis finishing, because that helper clears the
    # x label for a bar graph, where the samples are named along that axis instead.
    ax.set_xlabel(settings.x_label_override or dataset.x_label)
    _apply_minor_ticks(ax, settings, x_axis=not has_datetime_x)
    if secondary_ax is not None:
        _apply_minor_ticks(secondary_ax, settings, x_axis=False)
    if settings.curve_fit_enabled:
        degree = 1 if settings.curve_fit_model == 'linear' else settings.curve_fit_degree
        for one, color, alpha in zip(series, colors, alphas, strict=True):
            target_ax = secondary_ax if one.name in secondary_names and secondary_ax is not None else ax
            if settings.log_axis or (target_ax is secondary_ax and settings.secondary_log_axis):
                skipped_fits.append(f'{one.name}: fitting is unavailable on a logarithmic Y axis')
                continue
            try:
                fit = fit_polynomial(
                    [_matplotlib_x_value(point.x) for point in one.points],
                    [point.y for point in one.points],
                    degree,
                    settings.curve_fit_confidence / 100.0,
                )
            except (ValueError, ArithmeticError) as error:
                skipped_fits.append(f'{one.name}: {error}')
                continue
            if settings.curve_fit_show_confidence_bars and (
                not settings.curve_fit_selected_only or one.name in settings.curve_fit_selected_series
            ):
                target_ax.fill_between(
                    fit.x,
                    fit.lower,
                    fit.upper,
                    color=color,
                    alpha=0.16 * alpha,
                    linewidth=0,
                    zorder=1,
                )
            target_ax.plot(fit.x, fit.y, color=color, alpha=alpha, linestyle='--', linewidth=1.2, zorder=2)
            fitted.append((one.name, color, fit))
            if settings.curve_fit_show_confidence_bars and (
                not settings.curve_fit_selected_only or one.name in settings.curve_fit_selected_series
            ):
                fit_axis_bounds.setdefault(target_ax, []).extend((*fit.lower, *fit.upper))
        for target_ax, band_values in fit_axis_bounds.items():
            current_min, current_max = target_ax.get_ylim()
            if target_ax is ax:
                y_min, y_max = settings.y_min, settings.y_max
            else:
                y_min, y_max = settings.secondary_y_min, settings.secondary_y_max
            target_ax.set_ylim(
                min(current_min, min(band_values)) if y_min is None else current_min,
                max(current_max, max(band_values)) if y_max is None else current_max,
            )
    if settings.curve_fit_show_equation and fitted:
        equations = (
            tuple(item for item in fitted if item[0] in settings.curve_fit_selected_series)
            if settings.curve_fit_selected_only
            else fitted
        )
        _add_fit_equations(ax, equations, settings)
    if skipped_fits:
        ax.text(
            0.5,
            0.99,
            f'Curve fit skipped: {"; ".join(skipped_fits)}',
            transform=ax.transAxes,
            ha='center',
            va='top',
            color='#b00020',
            fontsize=8,
            bbox={'facecolor': 'white', 'edgecolor': 'none', 'alpha': 0.85, 'pad': 2},
            zorder=6,
        )
    _draw_reference_lines(ax, settings.reference_lines)
    if settings.show_legend:
        _add_legend(
            ax,
            names,
            names,
            colors,
            settings.legend_size,
            grouped=False,
            position=settings.legend_position,
            legend_font=settings.legend_font,
        )
    labelled = _add_series_labels(ax, primary_series, colors, settings) if settings.point_labels else []
    if settings.point_labels and secondary_ax is not None:
        labelled.extend(_add_series_labels(secondary_ax, secondary_series, colors, settings))
    rows = legend_rows(len(names), settings)
    fig.subplots_adjust(
        bottom=BOTTOM_MARGIN,
        right=_right_margin(settings),
        top=_top_margin(settings, rows),
    )
    if labelled:
        margins = _label_margins(fig, ax, labelled)
        if not legend_above(settings):
            # The legend sits in a band above the plot only in that one position, so only
            # without one may the plot take that band back. Otherwise the plot keeps out of
            # the legend's way.
            margins['top'] = _top_margin(settings, rows)
        if settings.show_legend and settings.legend_position == 'right':
            # A legend beside the plot already claims the right hand margin, so the labels
            # are not allowed to shrink the plot a second time for the same space.
            margins.pop('right', None)
        fig.subplots_adjust(**margins)
    _fix_axes_dimensions(fig, ax, settings)
    if not has_datetime_x:
        _apply_axis_break(ax, settings.x_axis_break, 'x')
    _apply_axis_break(ax, settings.y_axis_break, 'y')
    if secondary_ax is not None:
        _apply_axis_break(secondary_ax, settings.secondary_y_axis_break, 'y')
    # The title is written last, because it is placed from the margins just set rather than
    # from the axes, and those are only final here.
    _apply_title(fig, ax, settings)
    return fig


def _add_fit_equations(ax: Axes, fitted: Sequence[tuple[str, str, CurveFit]], settings: PlotConfig) -> None:
    """Write each fitted series equation in the selected corner of the plotting area."""
    top = settings.curve_fit_equation_position == 'top-left'
    for index, (name, color, fit) in enumerate(fitted):
        equation = f'{name}: {fit.equation}' if len(fitted) > 1 else fit.equation
        ax.text(
            0.02 if top else 0.98,
            0.98 - index * 0.075 if top else 0.02 + index * 0.075,
            equation,
            transform=ax.transAxes,
            ha='left' if top else 'right',
            va='top' if top else 'bottom',
            color=color,
            fontsize=settings.curve_fit_equation_size or 9,
            fontfamily=_usable_font(settings.curve_fit_equation_font or DEFAULT_FONT_TYPE),
            zorder=5,
        )


def _add_series_labels(
    ax: Axes,
    series: Sequence[XYSeries],
    colors: Sequence[str],
    settings: PlotConfig,
) -> list[str]:
    """Name each chosen series beside its rightmost point, clear of the plot.

    Every label starts at the same x, just beyond the edge of the plotting area, so the
    names line up as a column rather than trailing off at whatever the last point of each
    series happened to be. That is also why the label is anchored to the right of the axes
    rather than to its own point: a series that ends early would otherwise print its name
    in the middle of the graph.

    Labels can overlap when two series finish at a similar height, which is why the user
    chooses which series are named rather than being given all of them.

    Args:
        ax: The axes to write into.
        series: The series in drawing order.
        colors: Fill colour per series, positionally matching ``series``.
        settings: User settings naming the series to label and the text size.

    Returns:
        The labels actually drawn, for reserving the margin they need.

    """
    chosen = [one for one in series if one.name in set(settings.label_series)]
    if not chosen:
        return []
    low, high = ax.get_xlim()
    size = settings.legend_size or rcParams['font.size']
    drawn: list[str] = []
    chosen_names = [one.name for one in chosen]
    for one, color in zip(chosen, _series_colors(chosen_names, settings), strict=True):
        last = max(one.points, key=lambda point: point.x)
        ax.text(
            high + (high - low) * LABEL_GAP,
            last.y,
            one.name,
            ha='left',
            va='center',
            color=color,
            fontsize=size,
            clip_on=False,
            zorder=4,
        )
        drawn.append(one.name)
    return drawn


def _label_margins(fig: Figure, ax: Axes, labels: Sequence[str]) -> dict[str, float]:
    """Return the ``right`` margin a set of right hand labels needs.

    The width is measured from the text itself rather than guessed from the character
    count, because the font is the reader's own and a name may be anything. The cap keeps
    one very long name from squeezing the plot into a sliver, since a graph that has
    nowhere to draw is worse than one whose labels reach the edge of the window.

    Args:
        fig: The figure the labels will be drawn on.
        ax: The axes holding the plot, used for its current width.
        labels: The labels being drawn.

    Returns:
        Keyword arguments for ``subplots_adjust``.

    """
    # A character is about 0.6 of the text size wide, so the longest name gives a width in
    # points, which is turned into a share of the figure and taken off the right margin the
    # plot already has. Measuring against the margin in use rather than a fixed constant is
    # what keeps the labels inside the figure for a scatter plot, which has no reserved room.
    longest = max(labels, key=len)
    needed_in = len(longest) * DEFAULT_LABEL_SIZE * 0.6 / 72.0
    share = min(needed_in / float(fig.get_size_inches()[0]), LABEL_MARGIN_CAP)
    current = ax.get_position().x1
    return {'right': max(current - share, 1.0 - LABEL_MARGIN_CAP)}


def _connected_series(names: Sequence[str], settings: PlotConfig) -> frozenset[str]:
    """Return the names of the series whose points are joined by a line.

    The all-series setting takes precedence, so the default joins every series. When it is
    off, ``connect_series`` selects the series to trace while the rest stay as separate
    marks. A name that is no longer plotted is ignored rather than failing, which is what
    lets a removed column leave its setting behind harmlessly.

    Args:
        names: Every series name in drawing order.
        settings: User settings naming the series to join.

    Returns:
        The names of the series to draw with a line.

    """
    known = set(names)
    chosen = set(settings.connect_series) & known
    if settings.connect_points:
        return frozenset(known)
    return frozenset(chosen)


def _series_colors(names: list[str], config: PlotConfig) -> list[str]:
    """Return one colour per scatter series, honouring overrides and the palette.

    A scatter series is its own thing rather than a member of a group, so ``color_by`` does
    not apply here and every series is coloured by its own position.

    Args:
        names: Series names in drawing order.
        config: User settings holding optional colour overrides.

    Returns:
        A colour per series, in the same order as ``names``.

    """
    return _entry_colors(names, range(len(names)), len(names), config)
