class Cancelled(RuntimeError):
    """Cooperative cancellation, including during resource copies."""


def check(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled("用户取消")
