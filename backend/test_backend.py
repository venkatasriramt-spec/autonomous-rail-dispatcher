"""
backend/test_backend.py
Automated verification suite for FastAPI REST endpoints, SQLite queries,
Model B session isolation, track section disruptions with custom durations,
hot-swappable dispatchers, and WebSocket telemetry streaming.
"""

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import pytest
from fastapi.testclient import TestClient

from backend.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as tc:
        yield tc


def test_health_and_network(client: TestClient):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["engine"] == "python_physics_v2"

    r_stn = client.get("/api/network/stations")
    assert r_stn.status_code == 200
    data = r_stn.json()
    assert data["count"] == 149
    assert len(data["stations"]) == 149

    r_net = client.get("/api/network")
    assert r_net.status_code == 200
    net = r_net.json()
    assert net["num_stations"] == 149
    assert len(net["lanes"]) > 10000
    sample_eid = net["lanes"][0]["edge_id"]

    r_edge = client.get(f"/api/network/edge/{sample_eid}")
    assert r_edge.status_code == 200
    assert r_edge.json()["edge_id"] == sample_eid

    r_corrs = client.get("/api/network/corridors")
    assert r_corrs.status_code == 200
    assert r_corrs.json()["count"] >= 100

    r_plats = client.get("/api/network/stations/Altdorf_Junction/platforms")
    assert r_plats.status_code == 200
    assert r_plats.json()["count"] == 8


def test_timetable_and_analytics(client: TestClient):
    r_flt = client.get("/api/timetable/filters")
    assert r_flt.status_code == 200
    assert len(r_flt.json()["corridors"]) > 0
    assert len(r_flt.json()["service_classes"]) > 0

    r_svcs = client.get("/api/timetable/services?page=1&page_size=25")
    assert r_svcs.status_code == 200
    svcs = r_svcs.json()
    assert svcs["count"] == 1060
    assert len(svcs["services"]) == 25
    assert "corridors" not in svcs

    r_wknd = client.get("/api/timetable/services?day=sat&page=1&page_size=25")
    assert r_wknd.status_code == 200
    assert r_wknd.json()["count"] == 1032
    assert len(r_wknd.json()["services"]) == 25

    first_tn = svcs["services"][0]["train_number"]
    r_det = client.get(f"/api/timetable/services/{first_tn}")
    assert r_det.status_code == 200
    assert r_det.json()["train_number"] == first_tn

    r_rakes = client.get("/api/timetable/rakes?page=1&page_size=25")
    assert r_rakes.status_code == 200
    rakes_json = r_rakes.json()
    assert rakes_json["count"] == 122
    assert len(rakes_json["rakes"]) == 25
    assert "services" not in rakes_json["rakes"][0]

    first_rake = rakes_json["rakes"][0]["rake_id"]
    r_rk_svcs = client.get(f"/api/timetable/rakes/{first_rake}/services")
    assert r_rk_svcs.status_code == 200
    assert r_rk_svcs.json()["count"] > 0

    r_rs = client.get("/api/timetable/rolling-stock")
    assert r_rs.status_code == 200
    assert r_rs.json()["count"] == 12

    r_ana = client.get("/api/analytics/summary")
    assert r_ana.status_code == 200
    ana = r_ana.json()
    assert len(ana["models"]) == 6
    assert "aggregate" in ana["full_timetable_7day"]
    assert "aggregate" in ana["slice_and_peak_benchmark"]


def test_session_isolation_model_switch_and_disruptions(client: TestClient):
    # Create two isolated Model B sessions
    s1 = client.post("/api/sim/sessions/new").json()["session"]["session_id"]
    s2 = client.post("/api/sim/sessions/new").json()["session"]["session_id"]
    assert s1 != s2

    # Fresh session 1 starts idle: all KPIs zero, no dispatcher selected, AI log empty
    r_tel1 = client.get(f"/api/sim/telemetry?sessionId={s1}")
    assert r_tel1.status_code == 200
    frame1 = r_tel1.json()
    assert frame1["sim_status"] == "STOPPED"
    assert frame1["dispatcher_model"] == ""
    assert frame1["start_day"] == ""
    assert frame1["end_day"] == ""
    assert frame1["start_time_sec"] == 0.0
    assert frame1["end_time_sec"] == 0.0
    assert frame1["recent_actions"] == []
    assert frame1["kpis"]["sim_time_sec"] == 0.0
    assert frame1["kpis"]["active_trains_count"] == 0
    assert frame1["kpis"]["completed_trains_count"] == 0
    assert frame1["kpis"]["punctuality_pct"] == 0.0
    assert frame1["kpis"]["mean_delay_sec"] == 0.0
    assert frame1["kpis"]["max_delay_sec"] == 0.0
    assert frame1["kpis"]["signal_stops"] == 0
    assert frame1["kpis"]["total_actions_taken"] == 0
    assert frame1["pure_timetable"] is True
    assert frame1["active_disruptions"] == []

    # Starting without choosing a dispatcher model should fail with 400
    r_no_pol = client.post(f"/api/sim/control?sessionId={s1}", json={"action": "play"})
    assert r_no_pol.status_code == 400

    # Switching to Friday with pure_timetable=True also yields 0 auto-disruptions
    r_fri_pure = client.post(
        f"/api/sim/day?sessionId={s1}",
        json={"day": "fri", "pure_timetable": True},
    )
    assert r_fri_pure.status_code == 200
    assert r_fri_pure.json()["frame"]["pure_timetable"] is True
    assert r_fri_pure.json()["frame"]["active_disruptions"] == []

    # Switching to Friday with pure_timetable=False enables benchmark outages/TSRs
    r_fri_bm = client.post(
        f"/api/sim/day?sessionId={s1}",
        json={"day": "fri", "pure_timetable": False},
    )
    assert r_fri_bm.status_code == 200
    assert r_fri_bm.json()["frame"]["pure_timetable"] is False
    assert len(r_fri_bm.json()["frame"]["active_disruptions"]) > 0

    # Restore Monday nominal for subsequent tests
    client.post(f"/api/sim/day?sessionId={s1}", json={"day": "mon", "pure_timetable": True})

    # Multi-day window (Mon 13:00 -> Wed 23:00 = 58h, window_end_sec = 2*86400 + 23*3600)
    r_win = client.post(
        f"/api/sim/day?sessionId={s1}",
        json={
            "start_day": "mon",
            "start_time_sec": 13 * 3600.0,
            "end_day": "wed",
            "end_time_sec": 23 * 3600.0,
            "pure_timetable": True,
        },
    )
    assert r_win.status_code == 200
    w_frame = r_win.json()["frame"]
    assert w_frame["start_day"] == "mon"
    assert w_frame["end_day"] == "wed"
    assert w_frame["start_time_sec"] == 13 * 3600.0
    assert w_frame["window_end_sec"] == 2 * 86400.0 + 23 * 3600.0
    assert w_frame["current_day_name"] == "mon"
    assert w_frame["kpis"]["total_trains_count"] > 3000
    assert w_frame["trains"][0]["commercial_number"] != ""

    # Week wrap-around window (Sat 18:00 -> Mon 10:00)
    r_wrap = client.post(
        f"/api/sim/day?sessionId={s1}",
        json={
            "start_day": "sat",
            "start_time_sec": 18 * 3600.0,
            "end_day": "mon",
            "end_time_sec": 10 * 3600.0,
            "pure_timetable": True,
        },
    )
    assert r_wrap.status_code == 200
    wrap_frame = r_wrap.json()["frame"]
    assert wrap_frame["start_day"] == "sat"
    assert wrap_frame["end_day"] == "mon"
    assert wrap_frame["window_end_sec"] == 2 * 86400.0 + 10 * 3600.0

    for m in ("static", "fifo", "priority_greedy", "smart_lookahead", "ai_entity_ppo", "hybrid_ai"):
        r_m = client.post(f"/api/sim/model?sessionId={s1}", json={"model": m})
        assert r_m.status_code == 200
        assert r_m.json()["dispatcher_model"] == m

    # Verify session 2 remained on unselected default ("")
    r_st2 = client.get(f"/api/sim/status?sessionId={s2}")
    assert r_st2.status_code == 200
    assert r_st2.json()["dispatcher_model"] == ""

    # Step session 1 on Monday nominal to populate active trains for disruption/override tests
    client.post(f"/api/sim/day?sessionId={s1}", json={"day": "mon", "pure_timetable": True})
    r_init_step = client.post(f"/api/sim/control?sessionId={s1}", json={"action": "step"})
    assert r_init_step.status_code == 200
    started_frame = r_init_step.json()["frame"]
    assert started_frame["kpis"]["active_trains_count"] > 0

    # Find an unoccupied mainline edge and apply a short 2-second TSR & closure
    net = client.get("/api/network").json()
    occupied_edges = {t["edge_id"] for t in started_frame["trains"]}
    free_lane = next(
        l for l in net["lanes"]
        if l["role"] in ("mainline", "fast") and l["edge_id"] not in occupied_edges
    )

    r_tsr = client.post(
        f"/api/disruption/track?sessionId={s1}",
        json={
            "edge_id": free_lane["edge_id"],
            "disruption_type": "tsr",
            "duration_sec": 2.0,
            "speed_cap_kmh": 45.0,
            "include_reverse": False,
        },
    )
    assert r_tsr.status_code == 200
    tsr_id = r_tsr.json()["disruption"]["id"]

    # Session 2 should not have session 1's disruption
    r_act2 = client.get(f"/api/disruption/active?sessionId={s2}")
    assert all(d["id"] != tsr_id for d in r_act2.json()["disruptions"])

    # Step session 1 past 2.0s and confirm timed TSR auto-expires
    r_step = client.post(f"/api/sim/control?sessionId={s1}", json={"action": "step"})
    assert r_step.status_code == 200
    r_step = client.post(f"/api/sim/control?sessionId={s1}", json={"action": "step"})
    assert r_step.status_code == 200
    active_ids_s1 = [d["id"] for d in r_step.json()["frame"]["active_disruptions"]]
    assert tsr_id not in active_ids_s1

    # Manual train intervention (hold + release_hold)
    active_tid = started_frame["trains"][0]["train_number"]
    r_hold = client.post(
        f"/api/override/train?sessionId={s1}",
        json={"train_id": active_tid, "action": "hold", "duration_sec": 60.0},
    )
    assert r_hold.status_code == 200
    r_rel = client.post(
        f"/api/override/train?sessionId={s1}",
        json={"train_id": active_tid, "action": "release_hold"},
    )
    assert r_rel.status_code == 200

    # High-level station outage + corridor TSR endpoints
    r_st_dis = client.post(
        f"/api/disruption/station?sessionId={s1}",
        json={"station_id": "Altdorf_Junction", "platform_id": None, "duration_sec": 900.0, "force": True},
    )
    assert r_st_dis.status_code == 200
    st_did = r_st_dis.json()["disruption"]["id"]
    assert client.delete(f"/api/disruption/clear/{st_did}?sessionId={s1}").status_code == 200

    r_corr_dis = client.post(
        f"/api/disruption/corridor?sessionId={s1}",
        json={"corridor_id": "Alpine_Descent", "disruption_type": "tsr", "direction": "both", "duration_sec": 600.0, "speed_cap_kmh": 50.0, "force": True},
    )
    assert r_corr_dis.status_code == 200
    corr_did = r_corr_dis.json()["disruption"]["id"]
    assert client.delete(f"/api/disruption/clear/{corr_did}?sessionId={s1}").status_code == 200

    # Operations log export is disallowed before window completion (returns 409)
    r_premature = client.get(f"/api/sim/logs/export?format=json&sessionId={s1}")
    assert r_premature.status_code == 409

    # Run a short 2-second window to completion -> log_available becomes True, then one-time download clears it
    r_short = client.post(
        f"/api/sim/control?sessionId={s1}",
        json={"action": "reset", "start_day": "mon", "start_time_sec": 0, "end_day": "mon", "end_time_sec": 2},
    )
    assert r_short.status_code == 200
    r_fin = client.post(f"/api/sim/control?sessionId={s1}", json={"action": "step"})
    assert r_fin.status_code == 200
    fin_frame = r_fin.json()["frame"]
    assert fin_frame["day_completed"] is True
    assert fin_frame["log_available"] is True
    assert len(fin_frame["recent_actions"]) <= 5

    # First one-time JSON export succeeds
    r_json_exp = client.get(f"/api/sim/logs/export?format=json&sessionId={s1}")
    assert r_json_exp.status_code == 200
    assert "application/json" in r_json_exp.headers["content-type"]
    rep = r_json_exp.json()
    assert "operations_log" in rep and len(rep["operations_log"]) >= 1
    assert "cancelled_trains_count" in rep["kpis"]

    # After download, telemetry reports log_available=False and repeat downloads fail with 410 Gone
    t_after = client.get(f"/api/sim/telemetry?sessionId={s1}").json()
    assert t_after["log_available"] is False
    r_second = client.get(f"/api/sim/logs/export?format=csv&sessionId={s1}")
    assert r_second.status_code == 410

    # Resetting & completing a fresh window re-arms CSV one-time download
    assert client.post(
        f"/api/sim/control?sessionId={s1}",
        json={"action": "reset", "start_day": "mon", "start_time_sec": 0, "end_day": "mon", "end_time_sec": 2},
    ).status_code == 200
    assert client.post(f"/api/sim/control?sessionId={s1}", json={"action": "step"}).status_code == 200
    r_csv_exp = client.get(f"/api/sim/logs/export?format=csv&sessionId={s1}")
    assert r_csv_exp.status_code == 200
    assert "text/csv" in r_csv_exp.headers["content-type"]
    csv_lines = r_csv_exp.text.strip().splitlines()
    assert csv_lines[0].startswith("timestamp_sec,time_24h,event_type")
    assert len(csv_lines) >= 2

    # Clean up temporary sessions (both DELETE and POST /close beacon endpoint)
    assert client.delete(f"/api/sim/sessions/{s1}").status_code == 200
    r_close = client.post(f"/api/sim/sessions/{s2}/close")
    assert r_close.status_code == 200
    assert r_close.json()["closed"] is True
    assert client.post(f"/api/sim/sessions/{s2}/close").json()["closed"] is False


def test_websocket_telemetry(client: TestClient):
    with client.websocket_connect("/ws/telemetry?sessionId=ws_test") as ws:
        frame = ws.receive_json()
        assert "kpis" in frame
        assert "trains" in frame
        assert frame["calendar_day"] == ""
        ws.send_text("ping")
        assert ws.receive_text() == "pong"
    client.delete("/api/sim/sessions/ws_test")
