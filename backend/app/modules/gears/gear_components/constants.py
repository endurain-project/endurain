"""Component types each kind of gear can carry."""

import modules.gears.gear.schema as gears_schema

BIKE_COMPONENT_TYPES: list[str] = [
    "back_break",
    "back_break_cable",
    "back_break_lever",
    "back_break_oil",
    "back_break_pads",
    "back_break_rotor",
    "back_tire",
    "back_tube",
    "back_tubeless_sealant",
    "back_tubeless_rim_tape",
    "back_wheel",
    "back_wheel_valve",
    "bottom_bracket",
    "bottle_cage",
    "cassette",
    "chain",
    "chainrings",
    "computer_mount",
    "crank_left_power_meter",
    "crank_right_power_meter",
    "crankset",
    "crankset_power_meter",
    "fork",
    "frame",
    "front_break",
    "front_break_cable",
    "front_break_lever",
    "front_break_oil",
    "front_break_pads",
    "front_break_rotor",
    "front_derailleur",
    "front_shifter",
    "front_shifter_cable",
    "front_shock",
    "front_tire",
    "front_tube",
    "front_tubeless_sealant",
    "front_tubeless_rim_tape",
    "front_wheel",
    "front_wheel_valve",
    "grips",
    "handlebar",
    "handlebar_tape",
    "headset",
    "pedals",
    "pedals_left_power_meter",
    "pedals_power_meter",
    "pedals_right_power_meter",
    "rear_derailleur",
    "rear_shifter",
    "rear_shifter_cable",
    "rear_shock",
    "saddle",
    "seatpost",
    "shift_levers",
    "stem",
]

SHOES_COMPONENT_TYPES: list[str] = [
    "cleats",
    "insoles",
    "laces",
]

RACQUET_COMPONENT_TYPES: list[str] = [
    "basegrip",
    "bumpers",
    "grommets",
    "overgrip",
    "strings",
]

WINDSURF_COMPONENT_TYPES: list[str] = [
    "sail",
    "board",
    "mast",
    "boom",
    "mast_extension",
    "mast_base",
    "mast_universal_joint",
    "fin",
    "footstraps",
    "harness_lines",
    "rigging_lines",
    "footpad",
    "impact_vest",
    "lifeguard_vest",
    "helmet",
    "wing",
    "front_foil",
    "stabilizer",
    "fuselage",
]

#: Component types a gear type restricts its components to. A gear type absent here accepts any type; a treadmill and
#: a bike trainer take none.
COMPONENT_TYPES_BY_GEAR_TYPE: dict[gears_schema.GearType, list[str]] = {
    gears_schema.GearType.BIKE: BIKE_COMPONENT_TYPES,
    gears_schema.GearType.SHOES: SHOES_COMPONENT_TYPES,
    gears_schema.GearType.RACQUET: RACQUET_COMPONENT_TYPES,
    gears_schema.GearType.WINDSURF: WINDSURF_COMPONENT_TYPES,
    gears_schema.GearType.TREADMILL: [],
    gears_schema.GearType.BIKE_TRAINER: [],
}

#: Name of the gear components section in a profile archive (``data/gear_components.json``).
PROFILE_ARCHIVE_KEY = "gear_components"
