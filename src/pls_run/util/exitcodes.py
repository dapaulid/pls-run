"""Exit codes with a fixed meaning in shells, used by several modules."""

TIMED_OUT = 124  # stopped at a time limit, as `timeout` on Linux says it
NOT_FOUND = 127  # the program does not exist
INTERRUPTED = 130  # stopped with Ctrl+C
