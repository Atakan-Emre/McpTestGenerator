"""Errors whose message is meant for the person or model calling a tool.

mcp 2.x hides the text of any exception it does not recognise: the caller sees
only "Error executing tool <name>". The server passes the message of a
``QAError`` on, so raise one for a failure the caller can act on. Anything else
is treated as a bug and stays in the server log.
"""

from __future__ import annotations


class QAError(Exception):
    """An anticipated failure. The message must not contain a credential."""


class InvalidInputError(QAError, ValueError):
    """The caller's arguments cannot be used as given."""
