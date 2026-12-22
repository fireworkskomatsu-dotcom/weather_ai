"""Normalize the known October 2026 corporate action in the 1321 feed."""

SPLIT_DATE = "2026-10-07"
RATIO = 100


def comparable_price(date, price):
    # The archived feed adjusted pre-split prices twice. Also accept raw
    # historical quotes and feeds that already use post-split units.
    if date < SPLIT_DATE:
        if price < 50:
            return price * RATIO
        if price >= 10000:
            return price / RATIO
    return price


def session_price(date, price):
    normalized = comparable_price(date, price)
    return normalized * RATIO if date < SPLIT_DATE else normalized
