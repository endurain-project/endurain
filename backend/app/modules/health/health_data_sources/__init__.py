"""Where a user's health data comes from, and which source a day's value is taken from.

A data source is a writer of health records: the app itself, the Garmin Connect sync, or an API key. The record packages
store one record per day and source, and read a day's value from the first source in the user's priority order.
"""
