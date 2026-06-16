import pytest


class FakeTracker:
    """Stands in for metis.track(...): an async context manager yielding a run-like
    object that records set_output / set_metrics calls."""

    def __init__(self):
        self.output = None
        self.metrics = {}
        self.failed = None
        self.entered = False

    def __call__(self, **kw):
        self.kwargs = kw
        return self

    async def __aenter__(self):
        self.entered = True
        return self

    async def __aexit__(self, *a):
        return False

    def set_output(self, o):
        self.output = o

    def set_metrics(self, **kw):
        self.metrics.update(kw)

    def fail(self, e):
        self.failed = e


@pytest.fixture
def fake_tracker():
    return FakeTracker()


class FakeSynthClient:
    class _Block:
        def __init__(self, t):
            self.text = t

    class _Msg:
        def __init__(self, t):
            self.content = [FakeSynthClient._Block(t)]
            self.usage = type("U", (), {"input_tokens": 1, "output_tokens": 1})()
            self.model = "claude-haiku-4-5-20251001"

    class _Messages:
        async def create(self, **kw):
            return FakeSynthClient._Msg("SYNTH")

    def __init__(self):
        self.messages = FakeSynthClient._Messages()


@pytest.fixture
def fake_client():
    return FakeSynthClient()
