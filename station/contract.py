"""Values fixed by the interface contract (docs/CODING-PLAN.md, end of file). Changing one is a contract change."""

VERSION = "3.0.0"
TOPIC_ROOT = "vda5050/v3"
CLIENT_ID = "gvi-station"

FRESH_S = 3.0           # a state newer than this counts as fresh (AGV free, check 2)
RESEND_S = 2.0          # an order or cancelOrder is resent this often
CANCEL_WATCH_S = 6.0    # the AGV's 5 s window plus 1 s (section 9)
KEEPALIVE_S = 10
RECONNECT_S = 2

REQUEUE_LIMIT = 3       # section 11 item 11. The owner may change it.

RETRYABLE_REFUSALS = ("DEPARTURE_REFUSED", "STALE_ORDER")
STOPPING_REFUSALS = (
    "VALIDATION_FAILURE", "INVALID_ORDER_ACTION", "SAME_ORDER_UPDATE_ID", "OTHER_ORDER_ACTIVE",
    "MOBILE_ROBOT_NOT_AVAILABLE", "START_NODE_OUT_OF_RANGE", "NO_ROUTE_TO_TARGET",
)


def topic(manufacturer, serial, name):
    return f"{TOPIC_ROOT}/{manufacturer}/{serial}/{name}"
