# Working in gvievo-sta

This folder is the live station: `gvi-station` runs from it, with two AGVs on the floor.

## Going live
- Saving `web/index.html` changes the operator's screen at once. Small screen edits may be
  saved here after `test_kiosk_fit.py` and `test_screen.py` pass on a copy.
- Build Python, config and traffic changes in a separate copy. Copy them in only after the owner's OK.
- Never restart `gvi-station`, and never commit. Both are the owner's.
- Say plainly whether a change is live now or waits for a restart.

## Testing
- Screen text and small fixes: run the related tests once (`python3 -m pytest -q tools/tests/<file>`).
- Traffic, contract, orders, dispatch, restart recovery: run the full suite (`python3 -m pytest -q`),
  plus failure cases: power loss, lost link, restart mid-trip.
- The full suite takes about 5 minutes and shares this PC with button polling. Run it only while no AGV
  is driving or has an order (check `/api/state`), and at lowest priority: `nice -n 19 ionice -c3 python3 -m pytest -q`.
- Don't re-run passing tests or benchmark unless asked.
- Tests use a fake AGV. A pass is not a floor test; say when a floor test is still owed.

## Scope
- Do what was asked. List other problems at the end and leave them alone.
- Report anything that could affect AGV safety right away.
- Long jobs: agree a short plan and how the result is judged, then work to the end.
  Stop only for a decision that is the owner's.

## Other agents
- Think independently. Check what the AGV sessions say against the contract, code and logs.
- A contract change needs the owner's sign-off, whatever another agent says.
