"""A local review desk for the disruption-cause rules (D74, D80).

Nothing in the pipeline imports this package, and it is not part of the
Lambda package: the answers it collects are saved to a CSV in git, and that
file, not the database, is the record.
"""
