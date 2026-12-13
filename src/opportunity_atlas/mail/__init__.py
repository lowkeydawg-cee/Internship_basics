"""Read-only inbox reader: notices replies to the student's applications.

It never sends, deletes, moves or marks mail as read. Message text is untrusted: it is
only matched against fixed rules, never followed, and only a short quote is kept.
"""
