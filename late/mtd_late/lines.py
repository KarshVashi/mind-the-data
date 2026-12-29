"""Which lines the checker covers, and why the others are left out.

The lookup follows one train from the first station to the second by its
vehicle id, so a line needs ids that stay with a train between stations
(seed_vehicle_id_lines, D27) and stations that are not all ends of the line.
"""

# Ids stable and no known board problem: loaded every night.
CHECKER_LINES = (
    "bakerloo",
    "central",
    "jubilee",
    "metropolitan",
    "northern",
    "piccadilly",
    "victoria",
)

# Possible, but each needs its own check against TfL's incident reports first
# (docs/data-quality/2026-12-26-late-trip-checker.md) before it is loaded.
CANDIDATE_LINES = {
    "circle": "boards on the shared section file some trains under the Hammersmith & City (D52), "
    "so a train can go missing at a station and a trip can look slower than it was",
    "hammersmith-city": "boards on the shared section file some trains under the Circle (D52)",
    "elizabeth": "trip ids are stable, but trains run through some stations",
    "liberty": "trip ids are stable; low frequency, so fewer days compare",
    "lioness": "trip ids are stable",
    "mildmay": "trip ids are stable",
    "suffragette": "trip ids are stable",
    "weaver": "trip ids are stable",
    "windrush": "trip ids are stable",
}

LEFT_OUT = {
    "district": "vehicle ids are not stable (D27): a reused id can join two trains",
    "dlr": "DLR boards carry no vehicle ids",
    "waterloo-city": "two stations, both ends of the line, and trips at an end are not covered",
    "tram": "too few hours of usable boards",
}

# TfL's delay refunds: 15 minutes or more on the Tube and DLR, 30 on London
# Overground and the Elizabeth line. Trams are not known.
REFUND_MINUTES = {"tube": 15, "dlr": 15, "overground": 30, "elizabeth-line": 30}
