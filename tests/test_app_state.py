"""Tests for the adjustable state that drives the interactive window."""

from __future__ import annotations

import matplotlib
import pytest
from src.app_state import DEFAULT_LINE_WIDTH, AppState, normalize_hex
from src.graphpad_style import DEFAULT_PALETTE, palette_colors
from src.models import (
    DEFAULT_REFERENCE_LINE_STYLE,
    LOG_HEADROOM,
    Y_MAX_HEADROOM,
    Dataset,
    PlotConfig,
    ReferenceLine,
    Sample,
    TextAnnotation,
    XYPoint,
    XYSeries,
)


@pytest.fixture
def state() -> AppState:
    dataset = Dataset(
        samples=(
            Sample('Control', 'A', (10.0, 12.0)),
            Sample('42C', 'A', (20.0, 24.0)),
            Sample('Other', 'B', (30.0, 36.0)),
            Sample('Third', 'C', (40.0, 44.0)),
        ),
        y_label='Value',
    )
    return AppState(dataset)


def test_initial_order_matches_the_sheet(state: AppState) -> None:
    assert state.visible_order == ('Control', '42C', 'Other', 'Third')
    assert state.index_of('Other') == 2


def test_sample_opacity_defaults_to_opaque_and_can_be_set(state: AppState) -> None:
    assert state.alpha_of('Control') == 1.0
    assert state.set_alpha('Control', 0.35)
    assert state.alpha_of('Control') == 0.35
    assert not state.set_alpha('Control', -0.1)
    assert not state.set_alpha('Control', 1.1)
    assert not state.set_alpha('Control', float('nan'))
    assert not state.set_alpha('missing', 0.5)


def test_undo_and_redo_restore_config_and_preview_state(state: AppState) -> None:
    initial_dataset = state.dataset
    state.config.title = 'First'
    state.config.colors['Control'] = '#123456'
    state.columns = (1, 2)
    state.set_preview_assignment({'Conditions': (0,), 'Y values': (1, 2)})
    assert state.record_edit()

    state.config.title = 'Second'
    state.columns = (2,)
    state.dataset = Dataset(samples=(Sample('Only', 'A', (1.0,)),))
    state.set_preview_assignment({'Conditions': (1,), 'Y values': (2,)})
    assert state.record_edit()

    assert state.undo()
    assert state.config.title == 'First'
    assert state.config.colors == {'Control': '#123456'}
    assert state.columns == (1, 2)
    assert state.dataset is initial_dataset
    assert state.preview_assignment == (('Conditions', (0,)), ('Y values', (1, 2)))

    assert state.redo()
    assert state.config.title == 'Second'
    assert state.columns == (2,)
    assert state.dataset.samples == (Sample('Only', 'A', (1.0,)),)
    assert state.preview_assignment == (('Conditions', (1,)), ('Y values', (2,)))


def test_recording_a_new_edit_clears_redo(state: AppState) -> None:
    state.config.title = 'First'
    state.record_edit()
    assert state.undo()
    state.config.title = 'Replacement'

    assert state.record_edit()
    assert not state.can_redo
    assert not state.redo()
    assert state.config.title == 'Replacement'


def test_consecutive_text_updates_coalesce_into_one_edit(state: AppState) -> None:
    state.config.title = 'A'
    assert state.record_edit(coalesce=True)
    state.config.title = 'A longer title'
    assert state.record_edit(coalesce=True)

    assert state.undo()
    assert state.config.title is None
    assert not state.can_undo


def test_undo_history_is_limited_to_twenty_edits(state: AppState) -> None:
    for number in range(21):
        state.config.title = str(number)
        assert state.record_edit()

    for _ in range(20):
        assert state.undo()

    assert state.config.title == '0'
    assert not state.can_undo


def test_outline_colour_is_stored_and_normalized(state: AppState) -> None:
    assert state.set_edge_color('Other', '#abc')
    assert state.edge_of('Other') == '#aabbcc'


def test_outline_defaults_to_black(state: AppState) -> None:
    assert state.edge_of('Other') == '#000000'


@pytest.mark.parametrize('color', ['', 'red', '#zzz', '#ff00'])
def test_unusable_outline_colour_is_refused(state: AppState, color: str) -> None:
    assert not state.set_edge_color('Other', color)
    assert state.edge_of('Other') == '#000000'


def test_outline_for_an_unknown_sample_is_refused(state: AppState) -> None:
    assert not state.set_edge_color('nope', '#123456')


def test_hatch_is_stored_and_read_back(state: AppState) -> None:
    assert state.set_hatch('Other', '//')
    assert state.hatch_of('Other') == '//'


def test_hatch_defaults_to_none(state: AppState) -> None:
    assert state.hatch_of('Other') == ''


def test_unknown_hatch_is_refused(state: AppState) -> None:
    assert not state.set_hatch('Other', '///not-a-hatch///')
    assert state.hatch_of('Other') == ''


def test_clearing_the_hatch_returns_the_bar_to_plain(state: AppState) -> None:
    state.set_hatch('Other', 'xx')
    assert state.set_hatch('Other', '')
    assert state.hatch_of('Other') == ''


def test_multi_groups_skips_groups_of_one(state: AppState) -> None:
    """A group of one is not a grouping, so the window does not offer it."""
    assert state.multi_groups() == ('A',)


def test_ungrouped_samples_are_not_listed_as_groups() -> None:
    dataset = Dataset(
        samples=(
            Sample('A1', 'Group A', (1.0, 2.0)),
            Sample('A2', 'Group A', (2.0, 3.0)),
            Sample('Solo 1', '', (3.0, 4.0)),
            Sample('Solo 2', '', (4.0, 5.0)),
        )
    )
    state = AppState(dataset)

    assert state.groups() == ('Group A',)
    assert state.multi_groups() == ('Group A',)


def test_multi_groups_grows_when_a_sample_joins(state: AppState) -> None:
    state.set_group('Other', 'C')
    assert state.multi_groups() == ('A', 'C')


def test_multi_groups_shrinks_when_a_sample_leaves(state: AppState) -> None:
    state.set_group('42C', 'B')
    assert state.multi_groups() == ('B',)


def test_multi_groups_keeps_the_drawing_order(state: AppState) -> None:
    state.set_group('Third', 'A')
    assert state.multi_groups() == ('A',)


def test_multi_groups_ignores_names_that_are_not_groups(state: AppState) -> None:
    state.merge_groups(('A', 'B'), 'A+B')
    assert state.multi_groups() == ('A+B',)


def test_a_line_thickness_is_stored_for_each_target(state: AppState) -> None:
    assert state.set_line_width('axis', 3.0)
    assert state.set_line_width('bar', 2.5)
    assert state.config.axis_line_width == 3.0
    assert state.config.bar_line_width == 2.5


def test_the_thicknesses_default_to_the_prism_value(state: AppState) -> None:
    assert state.line_width_of('axis') == DEFAULT_LINE_WIDTH
    assert state.line_width_of('bar') == DEFAULT_LINE_WIDTH
    assert state.config.axis_line_width is None


def test_clearing_a_thickness_restores_the_default(state: AppState) -> None:
    state.set_line_width('bar', 2.5)
    assert state.set_line_width('bar', None)
    assert state.config.bar_line_width is None
    assert state.line_width_of('bar') == DEFAULT_LINE_WIDTH


def test_an_unusable_thickness_is_refused(state: AppState) -> None:
    """A zero or negative width is ignored by the backend, so it must never be stored."""
    for value in (0.0, -1.0, 500.0):
        assert not state.set_line_width('axis', value)
    assert state.config.axis_line_width is None


def test_a_refused_thickness_leaves_the_previous_one_alone(state: AppState) -> None:
    state.set_line_width('axis', 3.0)
    assert not state.set_line_width('axis', -2.0)
    assert state.config.axis_line_width == 3.0


def test_a_reset_clears_both_thicknesses(state: AppState) -> None:
    state.set_line_width('axis', 3.0)
    state.set_line_width('bar', 2.5)
    state.reset()
    assert state.config.axis_line_width is None
    assert state.config.bar_line_width is None


def test_reference_lines_default_to_dashed_black_at_the_prism_width(state: AppState) -> None:
    assert state.add_reference_line('horizontal', 12.0)
    line = state.config.reference_lines[0]
    assert line.orientation == 'horizontal'
    assert line.position == 12.0
    assert line.linestyle == DEFAULT_REFERENCE_LINE_STYLE
    assert line.color == '#000000'
    assert line.linewidth == DEFAULT_LINE_WIDTH
    assert line.alpha == 1.0


def test_reference_lines_can_be_updated_and_removed(state: AppState) -> None:
    state.add_reference_line('vertical', 2.0)
    assert state.update_reference_line(0, ReferenceLine('vertical', 3.5, ':', '#ABC', 2.5, 0.4))
    assert state.config.reference_lines[0] == ReferenceLine('vertical', 3.5, ':', '#aabbcc', 2.5, 0.4)
    assert state.remove_reference_line(0)
    assert state.config.reference_lines == ()
    assert not state.remove_reference_line(0)


@pytest.mark.parametrize(
    'line',
    (
        ReferenceLine('horizontal', float('nan')),
        ReferenceLine('vertical', float('inf')),
        ReferenceLine('vertical', 1.0, linestyle='unknown'),  # type: ignore[arg-type]
        ReferenceLine('vertical', 1.0, color='not-a-color'),
        ReferenceLine('vertical', 1.0, linewidth=0.0),
        ReferenceLine('vertical', 1.0, linewidth=11.0),
        ReferenceLine('vertical', 1.0, alpha=-0.1),
        ReferenceLine('vertical', 1.0, alpha=1.1),
        ReferenceLine('vertical', 1.0, alpha=float('nan')),
    ),
)
def test_invalid_reference_line_edits_are_refused(state: AppState, line: ReferenceLine) -> None:
    state.add_reference_line('horizontal', 4.0)
    assert not state.update_reference_line(0, line)
    assert state.config.reference_lines[0].position == 4.0


def test_reset_clears_reference_lines(state: AppState) -> None:
    state.add_reference_line('horizontal', 4.0)
    state.add_reference_line('vertical', 3.0)
    state.reset()
    assert state.config.reference_lines == ()


def test_text_annotations_can_be_added_updated_removed_and_undone(state: AppState) -> None:
    annotation = TextAnnotation('Initial', 0.25, 0.75, 'Verdana', 14, '#ABC')
    assert state.add_text_annotation(annotation)
    assert state.config.annotations == (TextAnnotation('Initial', 0.25, 0.75, 'Verdana', 14, '#aabbcc'),)
    assert state.record_edit()

    assert state.update_text_annotation(0, TextAnnotation('Updated', 0.5, 0.4))
    assert state.record_edit()
    assert state.config.annotations[0].text == 'Updated'
    assert state.undo()
    assert state.config.annotations[0].text == 'Initial'
    assert state.redo()
    assert state.config.annotations[0].text == 'Updated'

    assert state.remove_text_annotation(0)
    assert state.config.annotations == ()
    assert not state.remove_text_annotation(0)


@pytest.mark.parametrize(
    'annotation',
    (
        TextAnnotation(' ', 0.5, 0.5),
        TextAnnotation('Text', -0.1, 0.5),
        TextAnnotation('Text', 0.5, 1.1),
        TextAnnotation('Text', float('nan'), 0.5),
        TextAnnotation('Text', 0.5, 0.5, size=0),
        TextAnnotation('Text', 0.5, 0.5, color='not-a-color'),
    ),
)
def test_invalid_text_annotations_are_refused(state: AppState, annotation: TextAnnotation) -> None:
    assert not state.add_text_annotation(annotation)
    assert state.config.annotations == ()


def test_reset_clears_text_annotations(state: AppState) -> None:
    assert state.add_text_annotation(TextAnnotation('Text', 0.5, 0.5))
    state.reset()
    assert state.config.annotations == ()


def test_the_grouped_layout_is_off_until_it_is_asked_for(state: AppState) -> None:
    assert state.config.grouped_layout is False


def test_a_reset_turns_the_grouped_layout_off(state: AppState) -> None:
    state.config.grouped_layout = True
    state.reset()
    assert state.config.grouped_layout is False


def test_the_palette_starts_on_the_default(state: AppState) -> None:
    assert state.config.palette == DEFAULT_PALETTE
    assert state.color_of('Control') == palette_colors(DEFAULT_PALETTE, 4)[0]


def test_a_palette_change_recolours_every_sample(state: AppState) -> None:
    state.config.palette = 'viridis'
    viridis = palette_colors('viridis', 4)
    assert state.color_of('Control') == viridis[0]
    assert state.color_of('42C') == viridis[1]


def test_the_list_and_the_graph_agree_on_the_palette_colour(state: AppState) -> None:
    """Both read the same palette, so a swatch can never disagree with its bar."""
    from src.plotting import plot_dataset

    state.config.palette = 'okabe_ito'
    figure = plot_dataset(state.dataset, state.config)
    drawn = [patch.get_facecolor() for patch in figure.axes[0].containers[0]]
    listed = [matplotlib.colors.to_hex(state.color_of(sample.name)) for sample in state.samples]
    assert [matplotlib.colors.to_hex(color) for color in drawn] == listed


def test_the_list_and_the_graph_agree_when_colours_follow_groups(state: AppState) -> None:
    """The swatch has to follow the same rule the renderer does, in group mode too.

    Reporting a per sample palette entry while the renderer draws a per group one left the
    hex field and the swatch showing a colour the bar was not drawn in, so every colour
    control looked as though it had done nothing.
    """
    from src.plotting import plot_dataset

    state.config.color_by = 'group'
    state.config.palette = 'okabe_ito'
    figure = plot_dataset(state.dataset, state.config)
    drawn = [matplotlib.colors.to_hex(patch.get_facecolor()) for patch in figure.axes[0].containers[0]]
    listed = [matplotlib.colors.to_hex(state.color_of(sample.name)) for sample in state.samples]
    assert drawn == listed


@pytest.mark.parametrize('color_by', ['sample', 'group'])
def test_a_scatter_plot_is_coloured_by_series_whatever_the_mode(
    state: AppState, color_by: str
) -> None:
    """A scatter series is its own thing, so grouping never applies to it.

    The renderer ignores ``color_by`` for a scatter plot, and the reported colour has to do
    the same or the swatch would disagree with the points.
    """
    from src.models import XYPoint, XYSeries
    from src.plotting import plot_dataset

    state.dataset = Dataset(
        samples=(),
        series=(
            XYSeries('S1', (XYPoint(1.0, 10.0, 1), XYPoint(2.0, 12.0, 2))),
            XYSeries('S2', (XYPoint(1.0, 5.0, 1), XYPoint(2.0, 7.0, 2))),
        ),
        y_label='Response',
    )
    state.config.chart = 'scatter'
    state.config.color_by = color_by
    figure = plot_dataset(state.dataset, state.config)
    listed = [matplotlib.colors.to_hex(state.color_of(name)) for name in state.series_names]
    assert len(set(listed)) == 2, 'each series keeps its own colour'
    # A scatter point is an open circle, so the series colour is its edge rather than a fill.
    drawn = [matplotlib.colors.to_hex(line.get_markeredgecolor()) for line in figure.axes[0].get_lines()]
    assert drawn == listed


def test_samples_sharing_a_group_share_a_colour_in_group_mode(state: AppState) -> None:
    """Colouring by group means two samples in one group are drawn the same."""
    state.config.color_by = 'group'
    assert state.color_of('Control') == state.color_of('42C')
    assert state.color_of('Other') != state.color_of('Control')


def test_an_explicit_colour_still_wins_in_group_mode(state: AppState) -> None:
    """Colouring by group assigns palette colours; it does not forbid a chosen one."""
    state.config.color_by = 'group'
    state.set_color('42C', '#ff00ff')
    assert state.color_of('42C') == '#ff00ff'
    assert state.color_of('Control') != '#ff00ff'


def test_an_unknown_sample_still_reports_a_colour_in_group_mode(state: AppState) -> None:
    """A name that is not in the graph must not raise deep inside a widget."""
    state.config.color_by = 'group'
    assert normalize_hex(state.color_of('missing')) is not None


def test_an_explicit_colour_survives_a_palette_change(state: AppState) -> None:
    """Selecting a palette clears overrides, but one set afterwards is kept."""
    state.set_color('Control', '#123456')
    state.config.palette = 'viridis'
    assert state.color_of('Control') == '#123456'
    assert state.color_of('42C') == palette_colors('viridis', 4)[1]


def test_a_reset_returns_to_the_default_palette(state: AppState) -> None:
    state.config.palette = 'viridis'
    state.reset()
    assert state.config.palette == DEFAULT_PALETTE
    assert state.color_of('Control') == palette_colors(DEFAULT_PALETTE, 4)[0]


def test_an_unknown_palette_never_reaches_a_widget(state: AppState) -> None:
    """A hand-edited config must not leave the swatch with something Tk cannot parse."""
    state.config.palette = 'not-a-palette'
    assert normalize_hex(state.color_of('Control')) is not None


def test_automatic_y_max_leaves_headroom_above_the_tallest_mean(state: AppState) -> None:
    tallest = max(sample.mean for sample in state.samples)
    assert state.automatic_y_max() == pytest.approx(tallest * Y_MAX_HEADROOM)


def test_distribution_axis_max_uses_all_observations(state: AppState) -> None:
    state.config.chart = 'box_violin'

    assert state.automatic_y_max() > max(value for sample in state.samples for value in sample.values)


def test_automatic_y_max_uses_only_samples_staying_on_the_primary_axis(state: AppState) -> None:
    state.config.secondary_y_axis_enabled = True
    state.config.secondary_y_axis_samples = ('Third',)

    assert state.automatic_y_max() == pytest.approx(33.0 * Y_MAX_HEADROOM)
    assert state.automatic_secondary_y_max() == pytest.approx(42.0 * Y_MAX_HEADROOM)


def test_automatic_y_max_splits_scatter_series_between_axes(state: AppState) -> None:
    state.dataset = Dataset(
        samples=(),
        series=(
            XYSeries('Primary', (XYPoint(1.0, 2.0), XYPoint(2.0, 3.0))),
            XYSeries('Secondary', (XYPoint(1.0, 20.0), XYPoint(2.0, 30.0))),
        ),
        y_label='Response',
    )
    state.config.chart = 'scatter'
    state.config.secondary_y_axis_enabled = True
    state.config.secondary_y_axis_series = ('Secondary',)

    assert state.automatic_y_max() == pytest.approx(3.0 * Y_MAX_HEADROOM)
    assert state.automatic_secondary_y_max() == pytest.approx(30.0 * Y_MAX_HEADROOM)


def test_automatic_y_max_grows_with_the_data(state: AppState) -> None:
    before = state.automatic_y_max()
    state.dataset = Dataset(
        samples=(*state.dataset.samples, Sample('Huge', 'A', (100.0, 120.0))),
        y_label='Value',
    )
    assert state.automatic_y_max() > before


def test_automatic_y_max_uses_the_log_rule_on_a_log_axis(state: AppState) -> None:
    state.config.log_axis = True
    largest = max(value for sample in state.samples for value in sample.values)
    assert state.automatic_y_max() == pytest.approx(largest * LOG_HEADROOM)


def test_automatic_y_max_copes_with_an_empty_dataset() -> None:
    """With no data the axis still needs a finite top, so the fallback mean is used."""
    empty = AppState(Dataset(samples=(), y_label='Value'))
    assert empty.automatic_y_max() == pytest.approx(1.0 * Y_MAX_HEADROOM)


def test_group_reports_the_worksheet_value_by_default(state: AppState) -> None:
    assert state.group_of('Other') == 'B'
    assert state.groups() == ('A', 'B', 'C')


def test_moving_a_sample_onto_another_group(state: AppState) -> None:
    assert state.set_group('Other', 'A')
    assert state.group_of('Other') == 'A'
    assert state.groups() == ('A', 'C')


def test_moving_to_an_empty_group_restores_the_worksheet_value(state: AppState) -> None:
    state.set_group('Other', 'A')
    state.set_group('Other', '  ')
    assert state.group_of('Other') == 'B'
    assert 'Other' not in state.config.group_overrides


def test_group_override_leaves_the_worksheet_group_untouched(state: AppState) -> None:
    """The data read from the file must not be edited, only the way it is drawn."""
    state.set_group('Other', 'A')
    sheet_groups = {sample.name: sample.group for sample in state.dataset.samples}
    assert sheet_groups['Other'] == 'B'


def test_merging_groups_moves_every_member(state: AppState) -> None:
    assert state.merge_groups(('A', 'B'), 'A+B')
    assert state.group_of('Control') == 'A+B'
    assert state.group_of('Other') == 'A+B'
    assert state.groups() == ('A+B', 'C')


def test_merging_uses_current_group_overrides(state: AppState) -> None:
    state.set_group('Other', 'Renamed')
    assert state.merge_groups(('A', 'Renamed'), 'Together')
    assert state.group_of('Control') == 'Together'
    assert state.group_of('Other') == 'Together'


def test_merging_ignores_unknown_group_names(state: AppState) -> None:
    assert state.merge_groups(('B', 'missing'), 'Together')
    assert state.group_of('Other') == 'Together'


def test_merging_needs_a_name(state: AppState) -> None:
    assert not state.merge_groups(('A', 'B'), '   ')
    assert state.group_of('Control') == 'A'


def test_merging_an_unknown_group_alone_moves_nothing(state: AppState) -> None:
    assert not state.merge_groups(('missing',), 'X')
    assert state.groups() == ('A', 'B', 'C')


def test_splitting_leaves_a_sample_ungrouped(state: AppState) -> None:
    state.merge_groups(('A', 'B'), 'A+B')
    assert state.split_sample('Other')
    assert state.group_of('Other') == ''
    assert state.groups() == ('A+B', 'C')


def test_group_override_survives_reordering(state: AppState) -> None:
    state.set_group('Other', 'A')
    state.move_sample(0, 3)
    assert state.group_of('Other') == 'A'
    # Control moved to the end but is still in group A, which now starts at the first bar.
    assert state.groups() == ('A', 'C')


def test_reset_clears_every_new_setting(state: AppState) -> None:
    state.set_color('Other', '#ff0000')
    state.set_edge_color('Other', '#0000ff')
    state.set_hatch('Other', '//')
    state.set_group('Other', 'A')
    state.config.y_max = 500.0
    state.config.y_min = 10.0
    state.config.y_major_step = 25.0
    state.config.y_axis_break = (10.0, 20.0)
    state.config.x_axis_break = (1.0, 2.0)
    state.config.font_size = 14
    state.config.y_label_size = 16
    state.config.title_size = 18
    state.config.legend_size = 9
    state.config.title_font = 'Verdana'
    state.config.legend_font = 'Courier New'
    state.config.legend_position = 'right'
    state.config.title_position = 'center'
    state.config.connect_points = False
    state.config.secondary_y_axis_enabled = True
    state.config.secondary_y_axis_samples = ('Other',)
    state.config.secondary_y_axis_series = ('Dose',)
    state.config.secondary_y_label = 'Other units'
    state.config.secondary_y_max = 50.0
    state.config.secondary_y_min = 1.0
    state.config.secondary_y_major_step = 5.0
    state.config.secondary_y_axis_break = (10.0, 20.0)
    state.config.secondary_log_axis = True
    state.config.secondary_y_label_size = 13
    state.config.secondary_y_font_size = 11

    state.reset()

    assert state.config.colors == {}
    assert state.config.edge_colors == {}
    assert state.config.hatches == {}
    assert state.config.group_overrides == {}
    assert state.config.y_max is None
    assert state.config.y_min is None
    assert state.config.y_major_step is None
    assert state.config.y_axis_break is None
    assert state.config.x_axis_break is None
    assert state.config.font_size is None
    assert state.config.y_label_size is None
    assert state.config.title_size is None
    assert state.config.legend_size is None
    assert state.config.connect_points is True
    assert state.config.y_label is None
    assert state.config.secondary_y_axis_enabled is False
    assert state.config.secondary_y_axis_samples == ()
    assert state.config.secondary_y_axis_series == ()
    assert state.config.secondary_y_label is None
    assert state.config.secondary_y_max is None
    assert state.config.secondary_y_min is None
    assert state.config.secondary_y_major_step is None
    assert state.config.secondary_y_axis_break is None
    assert state.config.secondary_log_axis is False
    assert state.config.secondary_y_label_size is None
    assert state.config.secondary_y_font_size is None
    assert state.group_of('Other') == 'B'


def test_a_point_shape_is_stored_and_read_back(state: AppState) -> None:
    """A shape chosen for one sample is that sample's own."""
    assert state.set_point_type('42C', 'square')
    assert state.point_type_of('42C') == 'square'


def test_a_sample_with_no_shape_follows_the_whole_graph(state: AppState) -> None:
    """A sample that claimed none reads back the graph's shape, as the renderer would."""
    state.config.point_type = 'triangle'
    assert state.point_type_of('42C') == 'triangle'


def test_clearing_a_shape_returns_a_sample_to_the_graph(state: AppState) -> None:
    """Clearing drops the choice rather than pinning the sample to the shape it had."""
    state.set_point_type('42C', 'star')
    assert state.clear_point_type('42C')
    assert state.point_type_of('42C') == 'round'


def test_a_point_shape_for_an_unknown_sample_is_refused(state: AppState) -> None:
    """A name that is not in the graph cannot be drawn, so it is not stored."""
    assert not state.set_point_type('nope', 'star')
    assert state.config.point_types == {}


def test_clearing_a_shape_that_was_never_set_is_harmless(state: AppState) -> None:
    """A sample already following the graph has nothing to clear, which is not a failure."""
    assert state.clear_point_type('42C')
    assert state.config.point_types == {}


def test_a_reset_puts_the_points_back_to_the_default_shape(state: AppState) -> None:
    """A reset undoes the point shape, which is a choice like any other."""
    state.config.point_type = 'diamond'
    state.config.point_types['Control'] = 'star'
    state.reset()
    assert state.config.point_type == 'round'
    assert state.config.point_types == {}


def test_a_reset_puts_the_title_and_legend_back_to_their_defaults(state: AppState) -> None:
    """A reset undoes the fonts and the position, which are choices like any other."""
    state.config.title = 'Report'
    state.config.title_font = 'Verdana'
    state.config.legend_font = 'Courier New'
    state.config.legend_position = 'right'

    state.reset()

    assert state.config.title is None
    assert state.config.title_font is None
    assert state.config.legend_font is None
    assert state.config.legend_position == 'above'
    assert state.config.title_position == 'center'


def test_unknown_name_reports_minus_one(state: AppState) -> None:
    assert state.index_of('nope') == -1


def test_move_sample_reorders(state: AppState) -> None:
    assert state.move_sample(0, 2) == ('42C', 'Other', 'Control', 'Third')
    assert state.visible_order == ('42C', 'Other', 'Control', 'Third')


def test_move_sample_clamps_below_the_start(state: AppState) -> None:
    assert state.move_sample(2, -5) == ('Other', 'Control', '42C', 'Third')


def test_move_sample_clamps_past_the_end(state: AppState) -> None:
    assert state.move_sample(0, 99) == ('42C', 'Other', 'Third', 'Control')


def test_move_sample_ignores_a_bad_index(state: AppState) -> None:
    before = state.visible_order
    assert state.move_sample(9, 0) == before
    assert state.move_sample(-1, 0) == before
    assert state.visible_order == before


def test_move_samples_shifts_each_selected_sample_down(state: AppState) -> None:
    assert state.move_samples((0, 2), 1) == ('42C', 'Control', 'Third', 'Other')


def test_move_samples_shifts_each_selected_sample_up(state: AppState) -> None:
    assert state.move_samples((1, 3), -1) == ('42C', 'Control', 'Third', 'Other')


def test_move_samples_keeps_adjacent_selection_in_relative_order(state: AppState) -> None:
    assert state.move_samples((1, 2), -1) == ('42C', 'Other', 'Control', 'Third')


def test_move_samples_leaves_boundary_rows_in_place(state: AppState) -> None:
    assert state.move_samples((0, 2), -1) == ('Control', 'Other', '42C', 'Third')


def test_move_entries_uses_independent_scatter_order() -> None:
    dataset = Dataset(
        samples=(Sample('A', 'Group', (1.0,)), Sample('B', 'Group', (2.0,))),
        series=(
            XYSeries('S1', (XYPoint(1.0, 3.0),)),
            XYSeries('S2', (XYPoint(1.0, 4.0),)),
        ),
    )
    state = AppState(dataset)
    state.config.chart = 'scatter'

    assert state.move_entries((0,), 1) == ('S2', 'S1')
    assert state.config.sample_order == ('A', 'B')
    assert state.series_names == ('S2', 'S1')

    state.config.chart = 'bar'
    assert state.move_entries((0,), 1) == ('B', 'A')
    assert state.config.series_order == ('S2', 'S1')

    state.config.chart = 'scatter'
    assert state.entry_order == ('S2', 'S1')


def test_replacing_scatter_dataset_keeps_present_order_and_appends_new_series() -> None:
    original = Dataset(
        samples=(),
        series=(XYSeries('S1'), XYSeries('S2')),
    )
    state = AppState(original, PlotConfig(series_order=('S2', 'S1')))
    replacement = Dataset(
        samples=(),
        series=(XYSeries('S1'), XYSeries('S2'), XYSeries('S3')),
    )

    state.replace_dataset(replacement)

    assert state.series_names == ('S2', 'S1', 'S3')


def test_readding_a_removed_sample_returns_it_to_its_sheet_position() -> None:
    """A column taken off the graph and clicked back on keeps its column order.

    Removed names stay as placeholders in the order, so re-adding the column puts the
    sample back where its worksheet column sits rather than appending it at the end.
    """
    dataset = Dataset(
        samples=(
            Sample('Control', '', (1.0,)),
            Sample('42C', '', (2.0,)),
            Sample('Low Mg', '', (3.0,)),
            Sample('Low pDNA', '', (4.0)),
        ),
        y_label='Value',
    )
    state = AppState(dataset)
    assert state.visible_order == ('Control', '42C', 'Low Mg', 'Low pDNA')

    reduced = Dataset(
        samples=tuple(sample for sample in dataset.samples if sample.name != 'Low Mg'),
        y_label='Value',
    )
    state.replace_dataset(reduced)
    assert state.visible_order == ('Control', '42C', 'Low pDNA')

    state.replace_dataset(dataset)
    assert state.visible_order == ('Control', '42C', 'Low Mg', 'Low pDNA')


def test_readding_a_removed_scatter_series_returns_it_to_its_sheet_position() -> None:
    """A scatter series taken off and clicked back on keeps its column order."""
    dataset = Dataset(
        samples=(),
        series=(
            XYSeries('S1', (XYPoint(1.0, 2.0),)),
            XYSeries('S2', (XYPoint(1.0, 3.0),)),
            XYSeries('S3', (XYPoint(1.0, 4.0),)),
        ),
        y_label='Value',
    )
    state = AppState(dataset)
    state.config.chart = 'scatter'
    assert state.series_names == ('S1', 'S2', 'S3')

    reduced = Dataset(
        samples=(),
        series=tuple(series for series in dataset.series if series.name != 'S2'),
        y_label='Value',
    )
    state.replace_dataset(reduced)
    assert state.series_names == ('S1', 'S3')

    state.replace_dataset(dataset)
    assert state.series_names == ('S1', 'S2', 'S3')


def test_move_entries_walks_an_entry_to_a_target_position() -> None:
    """Repeated single-step moves place one entry at an arbitrary position, shifting the rest.

    This is what a column reorder drag does: walk the dragged entry to the target position,
    one adjacent swap at a time.
    """
    dataset = Dataset(
        samples=(
            Sample('A', '', (1.0,)),
            Sample('B', '', (2.0,)),
            Sample('C', '', (3.0,)),
            Sample('D', '', (4.0,)),
        ),
        y_label='Value',
    )
    state = AppState(dataset)
    assert state.visible_order == ('A', 'B', 'C', 'D')

    # Walk A from index 0 to index 3, one swap at a time.
    state.move_entries((0,), 1)
    assert state.visible_order == ('B', 'A', 'C', 'D')
    state.move_entries((1,), 1)
    assert state.visible_order == ('B', 'C', 'A', 'D')
    state.move_entries((2,), 1)
    assert state.visible_order == ('B', 'C', 'D', 'A')

    # Walk D back from index 3 to index 0.
    state.move_entries((3,), -1)
    assert state.visible_order == ('B', 'C', 'A', 'D')
    state.move_entries((2,), -1)
    assert state.visible_order == ('B', 'A', 'C', 'D')
    state.move_entries((1,), -1)
    assert state.visible_order == ('A', 'B', 'C', 'D')


def test_move_entries_reorders_scatter_series_to_a_target_position() -> None:
    """Scatter series reorder works the same way as bar samples."""
    dataset = Dataset(
        samples=(),
        series=(
            XYSeries('S1', (XYPoint(1.0, 2.0),)),
            XYSeries('S2', (XYPoint(1.0, 3.0),)),
            XYSeries('S3', (XYPoint(1.0, 4.0),)),
        ),
        y_label='Value',
    )
    state = AppState(dataset)
    state.config.chart = 'scatter'
    assert state.series_names == ('S1', 'S2', 'S3')

    # Walk S2 from index 1 to index 0.
    state.move_entries((1,), -1)
    assert state.series_names == ('S2', 'S1', 'S3')


def test_reset_restores_the_scatter_sheet_order() -> None:
    dataset = Dataset(
        samples=(),
        series=(XYSeries('S1'), XYSeries('S2')),
    )
    state = AppState(dataset)
    state.config.chart = 'scatter'
    state.move_entries((0,), 1)

    state.reset()

    assert state.config.series_order == ('S1', 'S2')
    assert state.series_names == ('S1', 'S2')


def test_moving_onto_itself_changes_nothing(state: AppState) -> None:
    assert state.move_sample(1, 1) == state.visible_order


def test_set_color_stores_an_override(state: AppState) -> None:
    assert state.set_color('42C', '#123456')
    assert state.color_of('42C') == '#123456'


def test_set_color_ignores_an_unknown_sample(state: AppState) -> None:
    assert not state.set_color('nope', '#123456')
    assert 'nope' not in state.config.colors


def test_color_falls_back_to_the_palette(state: AppState) -> None:
    """A sample with no colour of its own takes the next colour of the chosen palette."""
    expected = palette_colors(DEFAULT_PALETTE, len(state.visible_order))
    assert state.color_of('Control') == expected[0]
    assert state.color_of('42C') == expected[1]


def test_set_color_normalises_the_value(state: AppState) -> None:
    assert state.set_color('42C', '#00FF00')
    assert state.color_of('42C') == '#00ff00'


@pytest.mark.parametrize('bad', ['', 'not-a-colour', '#zzz', 'rgb(1,2,3)', '#12345'])
def test_set_color_refuses_unusable_text(state: AppState, bad: str) -> None:
    """A value Tk cannot parse would raise a bare error window deep inside a widget."""
    before = state.color_of('42C')
    assert not state.set_color('42C', bad)
    assert state.color_of('42C') == before


def test_color_of_never_returns_an_unusable_value(state: AppState) -> None:
    """Even a hand-edited config must not leak a bad colour into a widget."""
    state.config.colors['42C'] = 'garbage'
    assert normalize_hex(state.color_of('42C')) is not None


def test_color_of_unknown_sample_is_still_a_colour(state: AppState) -> None:
    assert normalize_hex(state.color_of('missing')) is not None


def test_reset_restores_the_defaults() -> None:
    config = PlotConfig(
        colors={'Control': '#123456'},
        log_axis=True,
        title='Changed',
        error_kind='sem',
        color_by='group',
        jitter=0.4,
        show_points=False,
    )
    dataset = Dataset(samples=(Sample('Control', 'A', (1.0, 2.0)), Sample('B', 'A', (3.0, 4.0))), y_label='v')
    state = AppState(dataset, config)
    state.move_sample(0, 1)
    state.reset()

    assert state.config.colors == {}
    assert state.config.log_axis is False
    assert state.config.title is None
    assert state.config.error_kind == 'sd'
    assert state.config.color_by == 'sample'
    assert state.config.jitter == 0.0
    assert state.config.show_points is True
    assert state.visible_order == ('Control', 'B')


def test_supplied_config_is_used(state: AppState) -> None:
    config = PlotConfig(title='Hello', log_axis=True)
    dataset = Dataset(samples=(Sample('A', 'g', (1.0, 2.0)),), y_label='v')
    assert AppState(dataset, config).config is config
    assert config.title == 'Hello'


def test_order_survives_an_incomplete_request() -> None:
    """Samples missing from sample_order must still be plotted, at the end."""
    dataset = Dataset(
        samples=(Sample('A', 'g', (1.0, 2.0)), Sample('B', 'g', (3.0, 4.0)), Sample('C', 'g', (5.0, 6.0))),
        y_label='v',
    )
    state = AppState(dataset, PlotConfig(sample_order=('C',)))
    assert state.visible_order == ('C', 'A', 'B')
    state.move_sample(0, 2)
    assert state.visible_order == ('A', 'B', 'C')
