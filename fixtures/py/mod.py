def clamp(x):
    if x < 0:  # guarded by test_clamp_negative
        return 0
    return x


def double(x):
    return x * 2  # nothing checks the exact value: a decorative test


def slow():
    return 1
