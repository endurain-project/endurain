"""Activity calorie estimation.

Gives an activity whose file or provider recorded no calories an estimate, from its average power, its average heart
rate and its owner's weight, age and sex, or its type's metabolic equivalent and its owner's weight. The estimate is
derived from stored values, so it is made after the activity is stored: on ``activity.created``, again when the owner's
birthdate, sex or weight change, and by a daily sweep that catches what an event missed and estimates the activities
stored before estimates existed. Recorded calories are never replaced.
"""
