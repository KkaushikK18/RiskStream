"""Pure id helpers shared by the Locust workloads and the tests (no Locust or gevent import here)."""


def unique_id(original: str, suffix: str, pass_no: int) -> str:
    """Ladder ids: <original>_<suffix>p<pass>, so a reused body never repeats an id across levels or passes."""
    return f"{original}_{suffix}p{pass_no}"
