"""Which team streaks are worth a line in the activity feed. Pure."""

MILESTONES = (3, 7, 14, 30, 50, 100)


def is_milestone(days: int) -> bool:
    return days in MILESTONES
