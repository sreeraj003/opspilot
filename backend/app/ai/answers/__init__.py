"""AI answer generation and business insights (Module 13).

Turns the validated, normalised result of one successful execution (Module 12)
into a structured, data-grounded ``BusinessAnswer``. The model only explains
facts the backend computed; it never supplies numbers that are trusted.

Sub-packages:

* ``schemas``     ``BusinessAnswer`` and its parts, the model's output contract, API models
* ``services``    ``AnswerGenerationService`` (orchestration, persistence, audit), the
                  result context and the deterministic calculation engine
* ``insights``    the deterministic insight engine (trends, rankings, distributions, comparisons)
                  and the fact registry the model may cite
* ``validators``  result sufficiency, number matching and factual claim validation
* ``prompts``     the versioned system prompt, context payload and validation feedback
* ``formatters``  deterministic, locale-aware value formatting
"""
