"""The late-trip checker (ADR-022, D81).

It answers one question: how long a trip between two stations on one line
took from a given time, how long it usually takes at that time, and what TfL
said meanwhile. A daily load copies one line's station passes, status and
collection gaps from the prod tables into a small Postgres; a read-only web
service answers from there. The collector and the weekly publish never
depend on it.
"""
