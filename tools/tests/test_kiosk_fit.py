"""The page on the kiosk itself: 1024x768, read from about 2 m (owner, 2026-12-09; docs/plans/WEB-PAGES-PLAN.md).

Rendered at exactly that size in a headless browser. Operasi must fill the screen without the page scrolling. No call
card may be cut off out of reach, and no queued call may vanish without "+N lagi" counting it. The operator's text stays
large. test_screen.py reads what the page says; this reads whether it fits.
"""
import copy
import json
import re

import pytest

from helpers import ROOT, dump_dom, find_browser
from test_screen import AGV, CALL, CASES, traffic, two_agvs_case

pytestmark = pytest.mark.skipif(find_browser() is None, reason="no Chrome or Edge on this PC")


def _agv2(current, trip):
    return dict(AGV, serial="agv2", current=current, trip=trip)


def _two_busy():
    doc = two_agvs_case(current1={"machine": "BTU18", "type": "F", "state": "AT_PICKUP"}, queue=[
        {"seq": 31, "machine": "MRU2", "type": "A", "owner": "agv1", "pair_wait_until": "08:21"},
        {"seq": 32, "machine": "BTU12", "type": "E", "owner": "agv1"},
        {"seq": 33, "machine": "STU8", "type": "G", "owner": "agv2"},
        {"seq": 34, "machine": "BTU3", "type": "C", "owner": "agv2"},
        {"seq": 35, "machine": "MRU4", "type": "F", "owner": "agv1"},
        {"seq": 36, "machine": "STU2", "type": "B", "owner": "agv2"},
        {"seq": 37, "machine": "BTU20", "type": "A", "owner": "agv1"}])
    near = dict(CALL, seq=21, machine="STU7", type="A", state="AT_RELEASE", order_id="STU7+STU9-1", pair=["STU9"])
    far = dict(CALL, seq=20, machine="STU9", type="C", state="TO_MACHINE", order_id="STU7+STU9-1", pair=["STU7"])
    doc["agvs"][1] = _agv2(near, [near, far])
    return doc


def _with_banners(doc):
    doc = copy.deepcopy(doc)
    doc["banners"] = [{"id": 1, "kind": "aborted", "seq": 2, "raised_at": "",
                       "text": "MRU2: trip terhenti di ATT. Pulihkan AGV secara manual."}]
    doc["traffic"] = traffic(state="unconfirmed", holder="agv2", request_id="BTU5-1:CLUSTER:2")
    return doc


def _both_lost():
    """What the kiosk showed on 2026-12-09: both AGVs out of contact and a traffic line."""
    doc = two_agvs_case(agv2={"link": "stale", "connection": "CONNECTION_BROKEN", "state_age_s": None})
    doc["agvs"][0].update(link="stale", connection="CONNECTION_BROKEN", state_age_s=None)
    doc["traffic"] = traffic(state="unconfirmed", holder="agv2", request_id="BTU5-1:CLUSTER:2")
    return doc


def _both_ending():
    """The Order tab at its fullest: both AGVs have a pair under way, so both Hentikan order buttons show."""
    doc = copy.deepcopy(CASES["order"])
    for agv, names in zip(doc["agvs"], (("BTU10", "BTU24"), ("BTU8", "STU6"))):
        agv.update(order_id="x", trip=[dict(CALL, machine=m) for m in names], end_trip={"block": None, "last": None})
    return doc


# name: (calling data, tab, every card must fit whole without scrolling)
FIT = {
    "both_lost": (_both_lost(), "operasi", True),
    "idle_reasons": (two_agvs_case(agv2={"not_free_reasons": ["NOT_READY", "NOT_AT_HOME", "TROLLEY_PRESENT"],
                                         "free": False}), "operasi", True),
    "one_pickup": (CASES["at_pickup"], "operasi", True),
    "pair_pickup": (CASES["pair_pickup_ef"], "operasi", True),
    "pair_far_release": (CASES["pair_far_release"], "operasi", True),
    "two_busy_long_queue": (_two_busy(), "operasi", True),
    # Two red lines and both AGVs busy: the cards tighten, and past that their column scrolls rather than cut one off.
    "two_busy_two_banners": (_with_banners(_two_busy()), "operasi", False),
    "glance": (CASES["glance"], "operasi", True),
    "floor_check": (dict(_with_banners(_two_busy()), traffic=traffic(floor_check="x")), "operasi", False),
    "traffic_tab_floor_check": (CASES["traffic_floor_check"], "lalu-lintas", True),
    "traffic_tab": (CASES["traffic_z1"], "lalu-lintas", True),
    "order_tab": (CASES["order"], "order", True),
    "order_tab_ending": (_both_ending(), "order", True),
    "pc_tab": (CASES["pc_ok"], "pc", True),
    "pc_tab_all_bad": (CASES["pc_bad"], "pc", True),
}

# Headless Chrome's --window-size is the outer window, so the page gets a taller window and is held to the kiosk's
# 1024x768 here: body.tabbed is the one box sized from the viewport (100vh).
HARNESS = """
  const kiosk = document.createElement("style");
  kiosk.textContent = "body.tabbed { height: 768px !important; }";
  document.head.append(kiosk);
  const fit = %s;
  const out = {};
  const visible = (node) => node.offsetParent !== null && getComputedStyle(node).visibility !== "hidden";
  for (const [name, [data, tabName]] of Object.entries(fit)) {
    for (const key of Object.keys(lastBuilt)) delete lastBuilt[key];
    showTab(tabName);
    renderCalling(data, 13, 13, data._pc);
    const box = currentsBox.getBoundingClientRect();
    const queueArea = queueBox.parentElement.getBoundingClientRect();
    const rows = [...queueBox.querySelectorAll(".queue-row")];
    const page = document.querySelector(`.page[data-tab="${tabName}"]`);
    const sizes = [];
    for (const node of [...page.querySelectorAll("*"), ...document.querySelectorAll("#global *, #tabs .main *")]) {
      if (!visible(node)) continue;
      const own = [...node.childNodes].some((child) => child.nodeType === 3 && child.textContent.trim());
      // the step bar's labels are size 0 on purpose: only the step it is at shows its words
      if (own && parseFloat(getComputedStyle(node).fontSize) > 0) sizes.push([parseFloat(getComputedStyle(node).fontSize), node.className || node.tagName,
                           node.textContent.trim().slice(0, 30)]);
    }
    let badgedRow = 0;
    if (tabName === "order") {  // the widest the technician row gets: every tab shown, a number on each
      pcButton.hidden = false;
      for (const tech of TECH_TABS.slice(1)) setBadge(tech, 3, "bad");
      badgedRow = tabsNav.querySelector(".tab-row.sub").getBoundingClientRect().height;
      order.type = "F";
      chooseOrder("BTU13", "F");
      orderSays("BTU13: belum pasti masuk. Cek antrian dulu sebelum mencoba lagi.", true);
    }
    out[name] = {
      badgedRow,
      buttonsCut: [...page.querySelectorAll("button")].filter(visible).filter((b) => b.scrollWidth > b.clientWidth).map((b) => b.textContent),
      buttonHeights: [...page.querySelectorAll("button")].filter(visible).map((b) => b.getBoundingClientRect().height),
      viewport: [innerWidth, document.body.getBoundingClientRect().height],
      page: [document.body.scrollWidth, document.body.scrollHeight],
      cards: [...document.querySelectorAll(".current-panel")].filter(visible).map((card) => {
        const r = card.getBoundingClientRect();
        return [Math.round(r.top - box.top), Math.round(r.bottom - box.top)];
      }),
      cardsBox: [Math.round(box.height), currentsBox.scrollHeight, getComputedStyle(currentsBox).overflowY],
      tight: [...currentsBox.classList].filter((name) => name.startsWith("tight")),
      queueShown: rows.filter((row) => !row.hidden).map((row) => row.getBoundingClientRect().bottom <= queueArea.bottom + 1),
      queueHidden: rows.filter((row) => row.hidden).length,
      queueMore: queueBox.querySelector(".queue-more") ? queueBox.querySelector(".queue-more").textContent : "",
      queueMoreInside: queueBox.querySelector(".queue-more")
        ? queueBox.querySelector(".queue-more").getBoundingClientRect().bottom <= queueArea.bottom + 1 : true,
      pageBox: [page.clientWidth, page.clientHeight, page.scrollWidth, page.scrollHeight],
      subRow: tabsNav.querySelector(".tab-row.sub").getBoundingClientRect().height,
      cardOrder: [...document.querySelectorAll(".current-panel")].filter(visible).sort((a, b) =>
        a.getBoundingClientRect().top - b.getBoundingClientRect().top).map((card) => card.className.split(" ").pop()),
      has: CSS.supports("selector(:has(*))"),
      tabsRow: tabsNav.querySelector(".tab-row.main").getBoundingClientRect().height,
      minFont: sizes.reduce((low, item) => (item[0] < low[0] ? item : low), [999, "", ""]),
      fonts: Object.fromEntries([".hitch .trolley-type", ".later .trolley-type", ".call-state", ".idle-title", ".banner", ".trolley-type", ".queue-who", ".call-machine",
        ".traffic-row"].map((sel) => [sel, [...document.querySelectorAll(sel)].filter(visible)
          .map((node) => parseFloat(getComputedStyle(node).fontSize))])),
    };
  }
  const results = document.createElement("pre");
  results.id = "results";
  results.textContent = JSON.stringify(out);
  document.body.append(results);
"""


@pytest.fixture(scope="module")
def fitted(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("kiosk")
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert "  poll();\n" in page
    cases = {name: [data, tab] for name, (data, tab, _whole) in FIT.items()}
    path = tmp / "kiosk.html"
    path.write_text(page.replace("  poll();\n", HARNESS % json.dumps(cases)), encoding="utf-8")
    dom = dump_dom(path.as_uri(), tmp, budget_ms=500, window="1024,1000")
    match = re.search(r'<pre id="results">(.*?)</pre>', dom, re.DOTALL)
    assert match, dom[:2000]
    text = match.group(1).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
    return json.loads(text)


def test_the_check_runs_at_the_kiosks_size(fitted):
    assert {tuple(case["viewport"]) for case in fitted.values()} == {(1024, 768)}


@pytest.mark.parametrize("name", FIT)
def test_the_page_itself_never_scrolls(fitted, name):
    width, height = fitted[name]["page"]
    assert width <= 1024 and height <= 768


@pytest.mark.parametrize("name", [name for name, (_d, tab, _w) in FIT.items() if tab == "operasi"])
def test_no_call_card_is_cut_off(fitted, name):
    case = fitted[name]
    height, content, overflow = case["cardsBox"]
    whole = all(bottom <= height + 1 for _top, bottom in case["cards"])
    if FIT[name][2]:
        assert whole, case
    else:
        assert whole or (overflow == "auto" and content > height), case  # out of view, but the column scrolls to it


@pytest.mark.parametrize("name", [name for name, (_d, tab, _w) in FIT.items() if tab == "operasi"])
def test_every_queued_call_is_shown_or_counted(fitted, name):
    case = fitted[name]
    assert all(case["queueShown"]), case
    assert case["queueMoreInside"]
    if case["queueHidden"]:
        assert case["queueMore"] == f"+{case['queueHidden']} lagi"
    else:
        assert case["queueMore"] == ""


def test_the_long_queue_case_really_overflows(fitted):
    assert fitted["two_busy_long_queue"]["queueHidden"] >= 1


def test_one_call_is_never_tightened(fitted):
    for name in ("one_pickup", "pair_pickup", "pair_far_release", "both_lost", "idle_reasons"):
        assert fitted[name]["tight"] == [], name


@pytest.mark.parametrize("name", FIT)
def test_the_operators_text_is_large(fitted, name):
    """2 m away (owner, 2026-12-09): about 40 px or more for what is read from there, at least 22 px for anything."""
    case = fitted[name]
    # The Order tab is used with a finger, at arm's length: a machine's small state line may be smaller.
    assert case["minFont"][0] >= (16 if name.startswith("order_tab") else 22), case["minFont"]
    fonts = case["fonts"]
    tightened = bool(case["tight"])
    for selector, least in ((".call-state", 36 if tightened or fonts[".hitch .trolley-type"] else 44), (".idle-title", 36 if tightened else 44),
                            (".call-machine", 48 if tightened or fonts[".hitch .trolley-type"] else 64), (".banner", 32), (".queue-who", 40),
                            (".trolley-type", 56), (".traffic-row", 30)):
        assert all(size >= least for size in fonts[selector]), (selector, fonts[selector])


def test_three_tabs_fit_one_row(fitted):
    assert all(case["tabsRow"] <= 70 for case in fitted.values())


@pytest.mark.parametrize("name", ["pc_tab", "pc_tab_all_bad"])
def test_the_pc_page_fits_without_scrolling(fitted, name):
    width, height, content_width, content_height = fitted[name]["pageBox"]
    assert content_width <= width and content_height <= height
    assert fitted[name]["subRow"] <= 60  # five technician tabs on one row


@pytest.mark.parametrize("name,ends", [("order_tab", 0), ("order_tab_ending", 2)])
def test_the_order_page_fits_and_its_buttons_are_large(fitted, name, ends):
    case = fitted[name]
    width, height, content_width, content_height = case["pageBox"]
    assert content_width <= width and content_height <= height
    assert len(case["buttonHeights"]) == 38 + 6 + 2 + ends and min(case["buttonHeights"]) >= 56
    assert case["badgedRow"] <= 60 and case["buttonsCut"] == []


def test_the_trolley_to_take_now_dwarfs_every_other_letter(fitted):
    """Owner, 2026-12-10: the operator had to read to find out which letters to take."""
    case = fitted["glance"]
    assert case["has"] and case["cardOrder"] == ["hitch", "later"]
    fonts = case["fonts"]
    assert min(fonts[".hitch .trolley-type"]) >= 150 and max(fonts[".later .trolley-type"]) <= 56
    assert min(fitted["one_pickup"]["fonts"][".hitch .trolley-type"]) == 190
