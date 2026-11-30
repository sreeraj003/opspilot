"""Result and rendering limits for visualizations (Module 15).

Limits keep the browser responsive and the charts honest: a result with more
points or categories than a chart can show is recommended as a paged table,
never cut down silently. Every value comes from settings (``AI_VIZ_*``).
"""

from dataclasses import dataclass


# A scatter plot needs at least this many complete (x, y) pairs to show any relationship.
MIN_SCATTER_POINTS = 5
# Line and area charts need at least this many ordered points.
MIN_TREND_POINTS = 2
# Bar charts switch to a horizontal layout above this many categories or this label length.
HORIZONTAL_BAR_CATEGORIES = 8
HORIZONTAL_BAR_LABEL_LENGTH = 14
# KPI cards per visualization.
MAX_KPIS = 12
# Columns a table visualization may list.
MAX_TABLE_COLUMNS = 100
# Values one local category filter may hold.
MAX_FILTER_VALUES = 200


@dataclass(frozen=True, slots=True)
class VisualizationLimits:
    max_chart_points: int = 500
    max_categories: int = 50
    max_pie_categories: int = 8
    max_series: int = 6
    table_page_size: int = 50
    max_label_length: int = 60
    max_config_bytes: int = 32_768
    max_saved_per_execution: int = 20

    @classmethod
    def from_settings(cls, settings: object) -> "VisualizationLimits":
        return cls(
            max_chart_points=int(getattr(settings, "ai_viz_max_chart_points", cls.max_chart_points)),
            max_categories=int(getattr(settings, "ai_viz_max_categories", cls.max_categories)),
            max_pie_categories=int(getattr(settings, "ai_viz_max_pie_categories", cls.max_pie_categories)),
            max_series=int(getattr(settings, "ai_viz_max_series", cls.max_series)),
            table_page_size=int(getattr(settings, "ai_viz_table_page_size", cls.table_page_size)),
            max_label_length=int(getattr(settings, "ai_viz_max_label_length", cls.max_label_length)),
            max_config_bytes=int(getattr(settings, "ai_viz_max_config_bytes", cls.max_config_bytes)),
            max_saved_per_execution=int(getattr(settings, "ai_viz_max_saved_per_execution",
                                                cls.max_saved_per_execution)),
        )
