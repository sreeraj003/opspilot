"""Analytics visualization (Module 15).

Turns the actual, delivered and re-authorized result of one successful execution
(Module 12) into validated chart configurations. Configurations reference result
columns; they never carry the result rows, and the browser plots the rows the
server delivers for the same execution. No model decides a chart.

Sub-packages:

* ``schemas``     ``VisualizationConfig`` and one strict model per chart type; API models
* ``services``    the result context, the deterministic recommendation engine,
                  ``VisualizationService`` (generation, artifacts, audit) and drill-down
* ``generators``  recommendation -> structured configuration
* ``validators``  label safety and validation of a configuration against the actual result
* ``formatters``  per-column display formats from the company's conventions
* ``policies``    result and rendering limits
"""
