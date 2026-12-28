"""An exception that is no ordinary failure."""


class Signal(BaseException):
    """Stands for ``KeyboardInterrupt`` or ``SystemExit`` in a test.

    ``except Exception`` does not catch it, so it reaches what a real signal
    would, without pytest taking it for one.
    """
