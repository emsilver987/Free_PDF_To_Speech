"""Raised inside a conversion when the user cancels its job"""


class JobCancelled(Exception):
    """The job was cancelled; the conversion stops at the next safe point"""
