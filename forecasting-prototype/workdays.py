"""Allocate effort against daily capacity over an inclusive work window."""
from datetime import timedelta


DAY = timedelta(days=1)


def is_workday(day, holidays=()):
    return day.weekday() < 5 and day not in holidays


def allocate_effort(start, end, effort, capacity_on, workday=is_workday):
    allocations = {}
    current = start
    while effort > 0 and current <= end:
        if workday(current):
            used = min(effort, capacity_on(current))
            if used > 0:
                allocations[current] = used
                effort -= used
        if current == end:
            break
        current += DAY
    return allocations, effort
