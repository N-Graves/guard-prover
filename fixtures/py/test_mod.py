import os
import time

from mod import clamp, double, slow


def test_clamp_negative():
    assert clamp(-5) == 0


def test_clamp_positive():
    assert clamp(3) == 3


def test_double_runs():
    assert double(2) >= 0


def test_slow():
    time.sleep(float(os.environ.get('GP_SLOW', '0')))
    assert slow() == 1
