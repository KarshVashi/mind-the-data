"""Postgres helpers for the tools that keep a small database of their own.

`cluster` finds the Postgres programs and runs a private cluster on a Unix
socket, for tests and local use. `migrate` applies a tool's hand-written SQL
migrations. `testing` starts a throwaway cluster for a test session. The
collector never imports any of it, and it is not part of the Lambda package.
"""
