"""Turns an LED intent and a clock into a desired output. Pure. All blinking LEDs share one phase."""
from .calls import OPEN_STATES
from .mapping import BLINK, LED_BY_STATE, OFF, SOLID


def desired(intent, now, on_s, off_s):
    if intent == SOLID:
        return True
    if intent == BLINK:
        return (now % (on_s + off_s)) < on_s
    return False


def intent_for(machine, open_calls):
    """Off, blink or solid for one machine. With an adopted call beside another, the stronger one shows."""
    intents = {LED_BY_STATE[call.state] for call in open_calls
               if call.machine == machine and call.state in OPEN_STATES}
    for intent in (SOLID, BLINK):
        if intent in intents:
            return intent
    return OFF
