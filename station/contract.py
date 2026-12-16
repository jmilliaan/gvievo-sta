"""Values fixed by the interface contract (docs/CODING-PLAN.md, end of file). Changing one is a contract change."""

VERSION = "3.0.0"
TOPIC_ROOT = "vda5050/v3"
CLIENT_ID = "gvi-station"

FRESH_S = 3.0           # a state newer than this counts as fresh (AGV free, check 2)
RESEND_S = 2.0          # an order or cancelOrder is resent this often
CANCEL_WATCH_S = 6.0    # the AGV's 5 s window plus 1 s (section 9)
END_TRIP_WATCH_S = 6.0  # an end-trip request without an answer is given up after this long (v1.7 proposal)
KEEPALIVE_S = 10
RECONNECT_S = 2

REQUEUE_LIMIT = 3       # section 11 item 11. The owner may change it.

# Contract v1.6 sections 12 and 13: traffic at HOME (docs/agv/agv-reply-contract-v1.6.md).
ZONE_SET_ID = "SITE103-TRAFFIC-1"
ZONE_ID = "CLUSTER"
Z1_SETTLE_S = 4.0       # Z1 clears this long after the first state that shows <orderId>:ATT FINISHED
TIE_S = 1.0             # two CLUSTER requests this close: the home-bound one first (13.4)
LINK_GAP_S = 60.0       # a longer gap between two states from the holder breaks the link (13.5 rule 3)
OFFLINE_REVOKE_S = 60.0  # an OFFLINE holder may be revoked only after this long (13.8)
RESPONSE_EVERY_S = 1.0  # a response is repeated at most this often per requestId (13.3)
STARTUP_WAIT_S = 3.0    # at start-up, no grant until each AGV has sent a state, or this long (13.9)

RETRYABLE_REFUSALS = ("DEPARTURE_REFUSED", "STALE_ORDER")
STOPPING_REFUSALS = (
    "VALIDATION_FAILURE", "INVALID_ORDER_ACTION", "SAME_ORDER_UPDATE_ID", "OTHER_ORDER_ACTIVE",
    "MOBILE_ROBOT_NOT_AVAILABLE", "START_NODE_OUT_OF_RANGE", "NO_ROUTE_TO_TARGET",
)


def topic(manufacturer, serial, name):
    return f"{TOPIC_ROOT}/{manufacturer}/{serial}/{name}"
