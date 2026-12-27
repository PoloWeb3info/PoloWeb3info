import pytest

from trend_bot.ban_guard import reset


@pytest.fixture(autouse=True)
def _reset_binance_pause():
    reset()
    yield
    reset()
