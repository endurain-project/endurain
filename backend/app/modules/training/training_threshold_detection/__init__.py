"""Training threshold detection.

Derives an athlete's max heart rate, threshold heart rate and FTP from the best efforts of their activities, and their
threshold pace from the heart rate of their recent runs or their best 45 minutes. Stores them as detected threshold
values, each with the activity that set it. The package is purely reactive: it settles a user when an activity is
created or changes sport and when the user's entered values change, and sweeps every user daily.
"""
