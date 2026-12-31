"""The page on the kiosk itself: 1024x768, read from about 2 m (owner, 2026-12-09; docs/plans/WEB-PAGES-PLAN.md).

Rendered at exactly that size in a headless browser. Operasi must fill the screen without the page scrolling. No call
card may be cut off out of reach, and every queued call is in view or counted by "+N lagi", and reached by scrolling. The operator's text stays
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
        {"seq": 37, "machine": "BTU20", "type": "A", "owner": "agv1"},
        *({"seq": 38 + n, "machine": f"BTU{21 + n % 4}", "type": "C", "owner": "agv1"} for n in range(5))])
    near = dict(CALL, seq=21, machine="STU7", type="A", state="AT_RELEASE", order_id="STU7+STU9-1", pair=["STU9"])
    far = dict(CALL, seq=20, machine="STU9", type="C", state="TO_MACHINE", order_id="STU7+STU9-1", pair=["STU7"])
    doc["agvs"][1] = _agv2(near, [near, far])
    return doc


def _row3_pair(near_state, far_state):
    """AGV 2 on a row 3 pair, and the longest words a waiting call can have."""
    doc = _two_busy()
    near = dict(CALL, seq=21, machine="STU1", type="A", state=near_state, order_id="STU1+BTU1-1", pair=["BTU1"])
    doc["agvs"][1] = _agv2(near, [near, dict(near, seq=20, machine="BTU1", type="C", state=far_state, pair=["STU1"])])
    doc["queue"] = [dict(doc["queue"][2], machine="STU6", pair_wait_until="08:21"), *doc["queue"][3:]]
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
    # Both AGVs at the store, one with a pair: 9 px too tall, so the column scrolls.
    "row3_store": (_row3_pair("AT_PICKUP", "AT_PICKUP"), "operasi", False),
    "row3_near": (_row3_pair("AT_SWAP", "TO_MACHINE"), "operasi", True),
    "row3_far": (_row3_pair("RETURNING", "AT_SWAP"), "operasi", True),
    "paused": (dict(_two_busy(), paused=True), "operasi", False),
    "paused_idle": (dict(two_agvs_case(), paused=True), "operasi", True),
    "glance": (CASES["glance"], "operasi", True),
    "floor_check": (dict(_with_banners(_two_busy()), traffic=traffic(floor_check="x")), "operasi", False),
    "traffic_tab_floor_check": (CASES["traffic_floor_check"], "lalu-lintas", True),
    "traffic_tab": (CASES["traffic_z1"], "lalu-lintas", True),
    "order_tab": (CASES["order"], "order", True),
    "order_tab_ending": (_both_ending(), "order", True),
    "serving_operasi": (dict(_two_busy(), serving=CASES["serve_gone"]["serving"]), "operasi", False),
    "serving_tab": (CASES["serve_gone"], "layanan", True),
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
    const queueList = document.getElementById("queue-area");
    const moreButton = document.getElementById("queue-more");
    const queueAt = () => {
      const area = queueList.getBoundingClientRect();
      const more = moreButton.getBoundingClientRect();
      return {
        inView: rows.filter((row) => { const r = row.getBoundingClientRect(); return r.top >= area.top - 12 && r.bottom <= area.bottom + 1; })
          .map((row) => row.dataset.seq),
        below: rows.filter((row) => row.getBoundingClientRect().bottom > area.bottom + 1).length,
        more: moreButton.hidden ? null : moreButton.textContent,
        moreBox: [more.top - area.bottom, more.bottom, more.height],
        scroll: queueList.scrollTop,
      };
    };
    const rows = [...queueBox.querySelectorAll(".queue-row")];
    const page = document.querySelector(`.page[data-tab="${tabName}"]`);
    const sizes = [];
    for (const node of [...page.querySelectorAll("*"), ...document.querySelectorAll("#global *, #tabs .main *")]) {
      if (!visible(node)) continue;
      const own = [...node.childNodes].some((child) => child.nodeType === 3 && child.textContent.trim());
      if (own && parseFloat(getComputedStyle(node).fontSize) > 0) sizes.push([parseFloat(getComputedStyle(node).fontSize), node.className || node.tagName,
                           node.textContent.trim().slice(0, 30)]);
    }
    let badgedRow = 0;
    if (tabName === "order") {  // the widest the technician row gets: every tab shown, a number on each
      pcButton.hidden = servingTab.hidden = false;
      for (const tech of TECH_TABS.slice(1)) setBadge(tech, 3, "bad");
      badgedRow = tabsNav.querySelector(".tab-row.sub").getBoundingClientRect().height;
      order.type = "F";
      chooseOrder("BTU13", "F");
      orderSays("BTU13: belum pasti masuk. Cek antrian dulu sebelum mencoba lagi.", true);
    }
    const queueSteps = [queueAt()];  // at the top, then after each tap until it is back at the top
    for (let tap = 0; tabName === "operasi" && !moreButton.hidden && tap < 20; tap++) {
      moreButton.click();
      queueSteps.push(queueAt());
      if (queueList.scrollTop === 0) break;
    }
    const badgesWere = ["lalu-lintas", "status"].map((t) => tabsNav.querySelector(`button[data-tab="${t}"] .badge`).textContent);
    for (const t of ["lalu-lintas", "status"]) setBadge(t, 12, "bad");  // the main row at its widest
    const at = (sel) => tabsNav.querySelector(sel).getBoundingClientRect();
    const clock = {
      text: document.getElementById("clock").textContent, row: at(".tab-row.main").height,
      left: at("#head-power").left - at('button[data-tab="lalu-lintas"]').right, volts: at("#clock").left - at("#head-power").right,
      power: [...document.querySelectorAll("#head-power > div")].map((line) => line.textContent), right: at("button[data-group]").left - at("#clock").right,
      times: [wibTime(Date.UTC(2026, 11, 17, 2, 17)), wibTime(Date.UTC(2026, 11, 17, 17, 5)), wibTime(Date.UTC(2026, 11, 17, 16, 59))],
    };
    ["lalu-lintas", "status"].forEach((t, i) => setBadge(t, Number(badgesWere[i]), "bad"));
    out[name] = {
      clock,
      strips: [...document.querySelectorAll(".current-panel")].filter(visible).map((card) => ({
        strips: [...card.querySelectorAll(".trip-row")].map((row) => {
          const machine = row.querySelector(".call-machine"), text = document.createRange();
          text.selectNodeContents(machine);
          return { sizes: [...row.children].map((node) => parseFloat(getComputedStyle(node).fontSize)),
            room: machine.getBoundingClientRect().right - text.getBoundingClientRect().right };
        }),
        line: [...card.querySelectorAll(".call-line")].flatMap((node) => [parseFloat(getComputedStyle(node).fontSize), getComputedStyle(node).fontWeight]),
      })),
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
      queued: rows.map((row) => row.dataset.seq),
      queueSteps,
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
def test_every_queued_call_is_in_view_or_counted_and_can_be_reached(fitted, name):
    case = fitted[name]
    steps = case["queueSteps"]
    for step in steps:
        if step["more"] is None:
            assert step["below"] == 0, case
            continue
        assert step["more"] == (f"+{step['below']} lagi \u25bc" if step["below"] else "\u25b2 Ke atas")
        gap, bottom, height = step["moreBox"]
        assert gap >= -1 and bottom <= 768 and height >= 56, step  # under the list, on the screen, a finger's size
    assert {seq for step in steps for seq in step["inView"]} == set(case["queued"]), steps
    assert steps[-1]["scroll"] == 0


def test_the_long_queue_case_really_overflows(fitted):
    steps = fitted["two_busy_long_queue"]["queueSteps"]
    assert steps[0]["below"] >= 1 and len(steps) >= 3
    assert steps[-2]["more"] == "\u25b2 Ke atas"


SCROLL = """
  const kiosk = document.createElement("style");
  kiosk.textContent = "body.tabbed { height: 768px !important; }";
  document.head.append(kiosk);
  const data = %s;
  const area = document.getElementById("queue-area");
  const more = document.getElementById("queue-more");
  const seqs = () => [...queueBox.querySelectorAll(".queue-row")].map((row) => row.dataset.seq);
  const topOf = (seq) => Math.round(queueBox.querySelector(`[data-seq="${seq}"]`).getBoundingClientRect().top);
  const out = {};
  const draw = (queue) => renderCalling(Object.assign({}, data, { queue }), 13, 13, data._pc);
  showTab("operasi");
  draw(data.queue);
  area.scrollTop = queueBox.querySelector('[data-seq="34"]').offsetTop - queueBox.offsetTop + 20;  // between two rows
  const was = topOf(34);
  draw(data.queue.map((call) => Object.assign({}, call, { note: call.seq === 37 ? "NOT_READY" : call.note })));
  out.redrawn = topOf(34) - was;
  draw(data.queue.filter((call) => call.seq !== 31 && call.seq !== 32));
  out.twoAboveLeft = topOf(34) - was;
  draw(data.queue.filter((call) => call.seq > 34));
  out.readOneLeft = [seqs(), area.scrollTop >= 0, more.hidden ? callsBelow().length : 0];
  draw(data.queue);
  area.scrollTop = area.scrollHeight;
  draw([]);
  out.empty = [area.scrollTop, more.hidden];
  draw(data.queue);
  out.atTopOnNewCalls = area.scrollTop;
  area.scrollTop = 200;
  showDead("Server tidak menjawab");
  out.dead = [area.scrollTop, more.hidden];
  out.deadPower = [...headPower.children].map((line) => line.textContent);
  for (const key of Object.keys(lastBuilt)) delete lastBuilt[key];
  draw(data.queue);
  area.scrollTop = 200;
  lastTouch = performance.now();
  const finish = () => {
    const results = document.createElement("pre");
    results.id = "results";
    results.textContent = JSON.stringify(out);
    document.body.append(results);
  };
  setTimeout(() => { out.before30s = area.scrollTop; }, 27000);
  setTimeout(() => { out.after30s = [area.scrollTop, more.textContent.startsWith("+"), guardUntil > 0]; finish(); }, 32500);
"""


def test_the_queue_stays_where_it_is_read_and_goes_back_to_the_top(tmp_path):
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8").replace("\r\n", "\n")
    path = tmp_path / "scroll.html"
    path.write_text(page.replace("  poll();\n", SCROLL % json.dumps(_two_busy())), encoding="utf-8")
    dom = dump_dom(path.as_uri(), tmp_path, budget_ms=34000, window="1024,1000")
    match = re.search(r'<pre id="results">(.*?)</pre>', dom, re.DOTALL)
    assert match, dom[-1500:]
    out = json.loads(match.group(1))
    assert abs(out["redrawn"]) <= 1 and abs(out["twoAboveLeft"]) <= 1, out
    assert out["readOneLeft"] == [[str(seq) for seq in range(35, 43)], True, 0]
    assert out["empty"] == [0, True] and out["dead"] == [0, True]
    assert out["atTopOnNewCalls"] == 0
    assert out["deadPower"] == ["AGV1 -- V", "AGV2 -- V"]
    assert out["before30s"] == 200 and out["after30s"] == [0, True, True]


def test_a_kiosk_shows_six_queued_calls_at_once(fitted):
    assert len(fitted["two_busy_long_queue"]["queueSteps"][0]["inView"]) >= 6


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
    # Owner, 2026-12-23: what to do is small and plain, the machine is as large as its trolley type.
    for selector, least in ((".call-state", 24), (".idle-title", 36 if tightened else 44), (".call-machine", 64), (".banner", 32),
                            (".queue-who", 30), (".trolley-type", 64), (".traffic-row", 30)):
        assert all(size >= least for size in fonts[selector]), (selector, fonts[selector])


def test_the_clock_is_left_of_teknisi_in_wib(fitted):
    for case in fitted.values():
        clock = case["clock"]
        assert re.fullmatch(r"\d\d:\d\d WIB", clock["text"]) and clock["times"] == ["09:17", "00:05", "23:59"]
        assert clock["row"] <= 70 and clock["left"] >= 0 and 0 <= clock["right"] <= 10, clock
        assert clock["volts"] >= 0 and all(re.fullmatch(r"AGV\d (\d\d\.\d|--) V", line) for line in clock["power"]), clock
    assert len(fitted["two_busy_long_queue"]["clock"]["power"]) == 2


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


@pytest.mark.parametrize("name", [name for name, (_d, tab, _w) in FIT.items() if tab == "operasi"])
def test_both_machines_and_their_types_are_one_size_and_fit_their_strip(fitted, name):
    """Owner, 2026-12-23."""
    for card in fitted[name]["strips"]:
        assert len({size for strip in card["strips"] for size in strip["sizes"]}) <= 1, card
        assert all(strip["room"] >= 4 for strip in card["strips"]), card
        assert card["line"] in ([], [24, "400"]), card


def test_the_trolley_to_take_now_dwarfs_every_other_letter(fitted):
    """Owner, 2026-12-10: the operator had to read to find out which letters to take."""
    case = fitted["glance"]
    assert case["has"] and case["cardOrder"] == ["hitch", "later"]
    fonts = case["fonts"]
    assert min(fonts[".hitch .trolley-type"]) >= 80 and max(fonts[".later .trolley-type"]) <= 64
    assert min(fitted["one_pickup"]["fonts"][".hitch .trolley-type"]) == 120


BLINK = """
  const cases = %s;
  const out = {};
  const look = () => {
    const cards = [...document.querySelectorAll(".current-panel")].filter((card) => card.offsetParent !== null);
    return cards.map((card) => {
      const bar = getComputedStyle(card.querySelector(".bar"));
      const inside = [...card.querySelectorAll(".panel-body, .panel-body *")].map((node) => {
        const style = getComputedStyle(node);
        return [style.color, style.backgroundColor, style.borderTopColor, style.opacity].join();
      });
      const box = card.getBoundingClientRect();
      return { frame: getComputedStyle(card).borderTopColor, bar: [bar.backgroundColor, bar.color], inside: inside.join("|"),
        size: [box.x, box.y, box.width, box.height] };
    });
  };
  const beats = () => {
    const blink = currentsBox.getAnimations();
    if (!blink.length) return [look()];
    return [300, 1300].map((ms) => { blink[0].pause(); blink[0].currentTime = ms; return look(); });
  };
  showTab("operasi");
  for (const [name, data] of Object.entries(cases)) {
    for (const key of Object.keys(lastBuilt)) delete lastBuilt[key];
    renderCalling(data, 13, 13, data._pc);
    out[name] = beats();
  }
  for (const key of Object.keys(lastBuilt)) delete lastBuilt[key];
  renderCalling(cases.one, 13, 13, null);
  const grid = document.querySelector(".call-grid");
  const wifi = () => { const s = getComputedStyle(document.querySelector(".wifi.fatal")); return [s.backgroundColor, s.color]; };
  out.calmLink = grid.getAnimations().length;
  delete lastBuilt["current-0"];
  renderCalling(cases.lost_long, 13, 13, null);
  const link = grid.getAnimations()[0];
  link.pause();
  out.link = [200, 700].map((ms) => { link.currentTime = ms; return wifi(); });
  delete lastBuilt["current-0"];
  renderCalling(cases.lost_long, 13, 13, null);
  out.linkKept = grid.getAnimations()[0] === link;
  for (const key of Object.keys(lastBuilt)) delete lastBuilt[key];
  renderCalling(cases.one, 13, 13, null);
  const first = currentsBox.getAnimations()[0];
  for (const key of Object.keys(lastBuilt)) delete lastBuilt[key];
  renderCalling(cases.one, 13, 13, null);  // redrawn: the same blink goes on
  out.kept = currentsBox.getAnimations()[0] === first;
  showDead("Server tidak menjawab");
  out.dead = currentsBox.getAnimations().length;
  const results = document.createElement("pre");
  results.id = "results";
  results.textContent = JSON.stringify(out);
  document.body.append(results);
"""


def test_the_pickup_card_blinks_only_while_the_agv_waits_at_the_store(tmp_path):
    def one(state, **agv):
        doc = two_agvs_case(current1={"machine": "BTU18", "type": "F", "state": state})
        doc["agvs"][0].update(agv)
        return doc

    both = one("AT_PICKUP")
    near = dict(CALL, seq=21, machine="STU7", type="A", state="AT_PICKUP", order_id="STU7+STU9-1", pair=["STU9"])
    both["agvs"][1] = _agv2(near, [near, dict(near, seq=20, machine="STU9", type="C", pair=["STU7"])])
    cases = {"one": one("AT_PICKUP"), "both": both, "on_the_way": one("TO_PICKUP"), "left": one("TO_MACHINE"),
             "lost": one("AT_PICKUP", link="stale", connection="CONNECTION_BROKEN", state_age_s=None),
             "lost_long": one("TO_MACHINE", link="stale", connection="CONNECTION_BROKEN", state_age_s=400.0)}
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8").replace("\r\n", "\n")
    path = tmp_path / "blink.html"
    path.write_text(page.replace("  poll();\n", BLINK % json.dumps(cases)), encoding="utf-8")
    dom = dump_dom(path.as_uri(), tmp_path, budget_ms=500, window="1024,1000")
    match = re.search(r'<pre id="results">(.*?)</pre>', dom, re.DOTALL)
    assert match, dom[-1500:]
    out = json.loads(match.group(1))
    green, amber = "rgb(30, 92, 57)", "rgb(224, 154, 0)"
    for name, cards in (("one", 1), ("both", 2)):
        lit, other = out[name]
        blinking = [(a, b) for a, b in zip(lit, other) if a["frame"] != b["frame"]]
        assert len(blinking) == cards, out[name]
        for a, b in blinking:
            assert (a["frame"], a["bar"]) == (green, [green, "rgb(255, 255, 255)"])
            assert (b["frame"], b["bar"]) == (amber, [amber, "rgb(0, 0, 0)"])
        for a, b in zip(lit, other):
            assert a["inside"] == b["inside"] and a["size"] == b["size"]  # the letters and the layout stay still
    assert out["on_the_way"][0][0]["frame"] == green
    assert all(len(out[name]) == 1 for name in ("on_the_way", "left", "lost")) and out["dead"] == 0
    assert out["kept"]
    white = "rgb(255, 255, 255)"
    assert out["link"][0][0] == white and out["link"][1][1] == white and out["link"][0][1] == out["link"][1][0] != white, out["link"]
    assert out["calmLink"] == 0 and out["linkKept"]  # no blink in contact, and the beat outlives a redraw
