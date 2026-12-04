"""How the grades are read, shared by the portals: the School Head's dashboards and the teacher's home page.

- insights: levels, recommendations and the damped trend, decided by rules a person can check.
- forecasts: the forecast charts, from the grade forecaster (ml_engine.forecast) or the trend.
- poro: Poro AI, which writes its own wording of each recommendation and checks it before it shows.
- learners: each learner's table row and record, with a recommendation in every subject.
- remedial: what to do for a learner in one subject, in the words of that subject.

No models and no migrations: this package only reads the data apps. The portals import it; it imports no portal.
"""
