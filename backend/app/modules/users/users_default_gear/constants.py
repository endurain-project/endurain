"""Domain constants for user default gear."""

#: The default-gear fields of a profile archive written before v0.23, and the activity types each one set, so such an
#: archive still restores.
LEGACY_ARCHIVE_GEAR_FIELDS: dict[str, tuple[int, ...]] = {
    "run_gear_id": (1,),
    "trail_run_gear_id": (2,),
    "virtual_run_gear_id": (3,),
    "ride_gear_id": (4,),
    "gravel_ride_gear_id": (5,),
    "mtb_ride_gear_id": (6,),
    "virtual_ride_gear_id": (7,),
    "ows_gear_id": (9,),
    "walk_gear_id": (11, 31),
    "hike_gear_id": (12,),
    "alpine_ski_gear_id": (15,),
    "nordic_ski_gear_id": (16,),
    "snowboard_gear_id": (17,),
    "tennis_gear_id": (21,),
    "windsurf_gear_id": (30,),
}
