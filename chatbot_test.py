import asyncio
import json
from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
import zoneinfo

import pytest
from fastapi.testclient import TestClient

import chatbot as bot


class FakeQuery:
    """Minimal chainable query builder mimicking supabase-py responses."""

    def __init__(self, data=None):
        self._data = data if data is not None else []

    def select(self, *args, **kwargs):
        return self

    def insert(self, payload, *args, **kwargs):
        self._data = payload if isinstance(payload, list) else [payload]
        return self

    def update(self, payload, *args, **kwargs):
        self._data = payload if isinstance(payload, list) else [payload]
        return self

    def upsert(self, payload, *args, **kwargs):
        self._data = payload if isinstance(payload, list) else [payload]
        return self

    def eq(self, *args, **kwargs):
        return self

    def neq(self, *args, **kwargs):
        return self

    def gt(self, *args, **kwargs):
        return self

    def gte(self, *args, **kwargs):
        return self

    def lt(self, *args, **kwargs):
        return self

    def lte(self, *args, **kwargs):
        return self

    def ilike(self, *args, **kwargs):
        return self

    def order(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def execute(self):
        res = MagicMock()
        res.data = self._data
        return res


class FakeSupabase:
    def __init__(self, table_data=None):
        self.table_data = table_data or {}
        self.inserted = []
        self.updated = []
        self.upserted = []

    def table(self, name):
        rows = self.table_data.get(name, [])
        fake = FakeQuery(rows)

        orig_insert = fake.insert
        orig_update = fake.update
        orig_upsert = fake.upsert

        def track_insert(payload, *args, **kwargs):
            self.inserted.append((name, payload))
            return orig_insert(payload, *args, **kwargs)

        def track_update(payload, *args, **kwargs):
            self.updated.append((name, payload))
            return orig_update(payload, *args, **kwargs)

        def track_upsert(payload, *args, **kwargs):
            self.upserted.append((name, payload))
            return orig_upsert(payload, *args, **kwargs)

        fake.insert = track_insert
        fake.update = track_update
        fake.upsert = track_upsert
        return fake


@pytest.fixture
def client():
    bot.PENDING_LOGS.clear()
    bot.ACTIVE_EXERCISE_SESSIONS.clear()
    return TestClient(bot.app)


def _groq_json_response(payload_dict):
    resp = MagicMock()
    resp.choices = [MagicMock()]
    resp.choices[0].message.content = json.dumps(payload_dict)
    return resp

def test_normalize_and_match_exercise_aliases():
    assert bot.match_exercise("db lateral raise") == "dumbbell lateral raise"
    assert bot.match_exercise("machine-hip-adduction") == "machine hip adduction"
    assert bot.match_exercise("nonexistent lift") is None


def test_warmup_guide_standard_assisted_and_zero():
    assert "No warm-up sets required" in bot.generate_warmup_guide(0, 100, "cable crunch")
    assert "60.0 lbs" in bot.generate_warmup_guide(1, 100, "machine hip adduction")
    assisted_guide = bot.generate_warmup_guide(1, 100, "assisted pull-up")
    assert "140.0 lbs" in assisted_guide


def test_superset_keyboard_phase_1_vs_phase_2():
    p1_kb = bot.get_superset_keyboard("machine hip adduction", 1)
    assert p1_kb["inline_keyboard"][0][0]["callback_data"] == "p1l2_sissy-squat"

    p1_back_kb = bot.get_superset_keyboard("sissy squat", "Phase 1")
    assert p1_back_kb["inline_keyboard"][0][0]["callback_data"] == "p1l2_machine-hip-adduction"

    p2_kb = bot.get_superset_keyboard("machine hip adduction", 2)
    assert p2_kb["inline_keyboard"][0][0]["callback_data"] == "p2l2_machine-hip-abduction"

    p2_back_kb = bot.get_superset_keyboard("machine hip abduction", "Phase 2")
    assert p2_back_kb["inline_keyboard"][0][0]["callback_data"] == "p2l2_machine-hip-adduction"


def test_session_targets_first_time_exercise():
    fake_db = FakeSupabase({
        "user_profiles": [{"current_phase": "Phase 1", "current_week": 1}],
        "user_exercise_notes": [],
        "exercise_logs": [],
    })
    with patch.object(bot, "supabase", fake_db):
        msg = asyncio.run(bot.build_exercise_session_targets("machine hip adduction", chat_id=123))
        assert "Current Plan: Phase 1 (Week 1)" in msg
        assert "No history found" not in msg  # last_session_block is commented out in build_exercise_session_targets
        assert "establish your baseline" in msg or "comfortable weight" in msg


def test_session_targets_increments_when_all_sets_hit_rep_cap():
    yesterday = (date.today() - timedelta(days=1)).isoformat() + "T14:00:00-06:00"
    fake_db = FakeSupabase({
        "user_profiles": [{"current_phase": "Phase 1", "current_week": 2}],
        "user_exercise_notes": [{"note": "Seat setting 3"}],
        "exercise_logs": [
            {"weight": 100, "reps": 12, "set_number": 1, "created_at": yesterday},
            {"weight": 100, "reps": 12, "set_number": 2, "created_at": yesterday},
            {"weight": 100, "reps": 12, "set_number": 3, "created_at": yesterday},
        ],
    })
    with patch.object(bot, "supabase", fake_db):
        msg = asyncio.run(bot.build_exercise_session_targets("machine hip adduction", chat_id=123))
        assert "Progression Earned!" in msg
        assert "Setup Note:** Seat setting 3" in msg


def test_session_targets_holds_weight_when_rep_target_missed():
    yesterday = (date.today() - timedelta(days=1)).isoformat() + "T14:00:00-06:00"
    fake_db = FakeSupabase({
        "user_profiles": [{"current_phase": "Phase 1", "current_week": 2}],
        "user_exercise_notes": [],
        "exercise_logs": [
            {"weight": 225, "reps": 6, "set_number": 1, "created_at": yesterday},
            {"weight": 225, "reps": 8, "set_number": 2, "created_at": yesterday},
            {"weight": 225, "reps": 8, "set_number": 3, "created_at": yesterday},
        ],
    })
    with patch.object(bot, "supabase", fake_db):
        msg = asyncio.run(bot.build_exercise_session_targets("low incline smith machine press", chat_id=123))
        assert "Progression Earned!" not in msg
        assert "Keep the weight steady at *225 lbs*" in msg


def test_handle_workout_completion_increments_sessions_and_rolls_week():
    fake_db = FakeSupabase({
        "user_profiles": [{"workouts_completed_this_week": 5, "current_week": 1, "current_phase": 1}]
    })
    with patch.object(bot, "supabase", fake_db):
        out = asyncio.run(bot.handle_workout_completion(chat_id=123))
        assert "Workout Complete!" in out
        assert fake_db.updated[-1][1] == {
            "workouts_completed_this_week": 1,
            "current_week": 2,
            "current_phase": 1,
        }


def test_superset_pairing_follows_active_phase():
    assert bot.get_superset_keyboard("machine hip adduction", "Phase 1")["inline_keyboard"][0][0]["callback_data"] == "p1l2_sissy-squat"
    assert bot.get_superset_keyboard("sissy squat", "phase 1")["inline_keyboard"][0][0]["callback_data"] == "p1l2_machine-hip-adduction"
    assert bot.get_superset_keyboard("machine hip adduction", "Phase 2")["inline_keyboard"][0][0]["callback_data"] == "p2l2_machine-hip-abduction"
    assert bot.get_superset_keyboard("machine hip abduction", 2)["inline_keyboard"][0][0]["callback_data"] == "p2l2_machine-hip-adduction"


def test_webhook_superset_callback_switches_active_exercise_session(client):
    fake_db = FakeSupabase({
        "user_profiles": [{"current_phase": "Phase 1", "current_week": 1}],
        "user_exercise_notes": [],
        "exercise_logs": [],
    })
    mock_http_client = AsyncMock()
    mock_http_client.__aenter__.return_value = mock_http_client
    mock_http_client.__aexit__.return_value = None
    mock_http_client.post.return_value = MagicMock(status_code=200)

    with patch.object(bot, "supabase", fake_db), \
         patch("httpx.AsyncClient", return_value=mock_http_client):

        res = client.post("/api/v1/webhook", json={
            "callback_query": {
                "id": "cb_1",
                "data": "p1l2_sissy-squat",
                "message": {
                    "message_id": 55,
                    "chat": {"id": 999},
                    "reply_markup": {"inline_keyboard": []},
                },
            }
        })
        assert res.status_code == 200
        assert bot.ACTIVE_EXERCISE_SESSIONS[999] == "sissy squat"


def test_webhook_final_set_completes_exercise_without_rest_timer(client):
    # machine hip adduction has 3 sets; simulate 2 already logged today so this is Set 3
    fake_db = FakeSupabase({
        "user_profiles": [{"current_phase": "Phase 1", "current_week": 1}],
        "exercise_logs": [{"id": 1}, {"id": 2}],
    })
    bot.ACTIVE_EXERCISE_SESSIONS[999] = "machine hip adduction"
    mock_groq = MagicMock()
    mock_groq.chat.completions.create.return_value = _groq_json_response({
        "exercise_name": "machine hip adduction",
        "weight": 110,
        "reps": 12,
    })

    with patch.object(bot, "supabase", fake_db), \
         patch.object(bot, "groq_client", mock_groq), \
         patch.object(bot, "send_telegram_reply", new_callable=AsyncMock) as mock_reply, \
         patch.object(bot, "delayed_rest_reminder", new_callable=AsyncMock) as mock_timer:

        res = client.post("/api/v1/webhook", json={
            "message": {"chat": {"id": 999}, "text": "110 lbs for 12 reps"}
        })
        assert res.status_code == 200
        assert "Exercise Complete!" in mock_reply.call_args[0][1]
        assert 999 not in bot.ACTIVE_EXERCISE_SESSIONS
        mock_timer.assert_not_called()


def test_delayed_rest_reminder_skips_when_next_set_already_logged():
    # next_set=2, and 2 sets already exist today -> reminder should not be sent
    fake_db = FakeSupabase({
        "exercise_logs": [{"id": 1}, {"id": 2}],
    })
    with patch.object(bot, "supabase", fake_db), \
         patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep, \
         patch.object(bot, "send_telegram_reply", new_callable=AsyncMock) as mock_reply:
         

        asyncio.run(bot.delayed_rest_reminder(
            chat_id=999,
            exercise_name="machine hip adduction",
            next_set=2,
            target_desc="12 reps",
            next_set_advice="Set 2 target",
        ))
        mock_sleep.assert_awaited_once_with(60)
        mock_reply.assert_not_awaited()
def test_deload_week_label_shown_on_every_fifth_week():
    fake_db = FakeSupabase({
        "user_profiles": [{"current_phase": "Phase 1", "current_week": 5}],
        "user_exercise_notes": [],
        "exercise_logs": [],
    })
    with patch.object(bot, "supabase", fake_db):
        msg = asyncio.run(bot.build_exercise_session_targets("machine hip adduction", chat_id=123))
        assert "Phase 1 (Week 5 - Semi-Deload Week)" in msg


def test_non_deload_week_omits_semi_deload_label():
    fake_db = FakeSupabase({
        "user_profiles": [{"current_phase": "Phase 1", "current_week": 4}],
        "user_exercise_notes": [],
        "exercise_logs": [],
    })
    with patch.object(bot, "supabase", fake_db):
        msg = asyncio.run(bot.build_exercise_session_targets("machine hip adduction", chat_id=123))
        assert "Phase 1 (Week 4)" in msg
        assert "Semi-Deload Week" not in msg


def test_workout_completion_rolls_phase_after_week_5():
    fake_db = FakeSupabase({
        "user_profiles": [{"workouts_completed_this_week": 5, "current_week": 5, "current_phase": 1}]
    })
    with patch.object(bot, "supabase", fake_db):
        out = asyncio.run(bot.handle_workout_completion(chat_id=123))
        assert "Phase Complete" in out
        assert fake_db.updated[-1][1] == {
            "workouts_completed_this_week": 1,
            "current_week": 1,
            "current_phase": 2,
        }


def test_sunday_weekly_reset_behavior_placeholder():
    # Current implementation increments workouts_completed_this_week up to 5 before rolling week;
    # update this assertion once a Sunday-specific reset rule is added to chatbot.py.
    fake_db = FakeSupabase({
        "user_profiles": [{"workouts_completed_this_week": 2, "current_week": 1, "current_phase": 1}]
    })
    with patch.object(bot, "supabase", fake_db):
        out = asyncio.run(bot.handle_workout_completion(chat_id=123))
        assert "Sessions this week: 3/5" in out


def test_webhook_handles_supabase_failure_gracefully(client):
    broken_db = MagicMock()
    broken_db.table.side_effect = RuntimeError("Supabase connection refused")

    with patch.object(bot, "supabase", broken_db), \
         patch.object(bot, "send_telegram_reply", new_callable=AsyncMock) as mock_reply:

        res = client.post("/api/v1/webhook", json={
            "message": {"chat": {"id": 999}, "text": "/phase_1_lower_1"}
        })
        assert res.status_code == 200
        assert res.json()["status"] == "success"
        mock_reply.assert_awaited_once()
        assert "Webhook Error" in mock_reply.call_args[0][1]

# ---------------------------------------------------------------------------
# 3. Webhook Logging, Notes & Edge Cases
# ---------------------------------------------------------------------------

def test_webhook_logs_set_and_schedules_rest_timer(client):
    fake_db = FakeSupabase({
        "user_profiles": [{"current_phase": 1, "current_week": 1}],
        "exercise_logs": [],
    })
    mock_groq = MagicMock()
    mock_groq.chat.completions.create.return_value = _groq_json_response({
        "exercise_name": "machine hip adduction",
        "weight": 110,
        "reps": 11,
    })

    with patch.object(bot, "supabase", fake_db), \
         patch.object(bot, "groq_client", mock_groq), \
         patch.object(bot, "send_telegram_reply", new_callable=AsyncMock) as mock_reply, \
         patch.object(bot, "delayed_rest_reminder", new_callable=AsyncMock):

        res = client.post("/api/v1/webhook", json={
            "message": {"chat": {"id": 999}, "text": "machine hip adduction 110 lbs for 11 reps"}
        })
        assert res.status_code == 200
        assert any(name == "exercise_logs" and row["set_number"] == 1 for name, row in fake_db.inserted)
        mock_reply.assert_awaited_once()
        sent_text = mock_reply.call_args[0][1]
        assert "110.0 lbs × 11 reps" in sent_text
        assert "Set 1" in sent_text


def test_webhook_note_requires_active_session(client):
    fake_db = FakeSupabase({"user_profiles": []})
    with patch.object(bot, "supabase", fake_db), \
         patch.object(bot, "send_telegram_reply", new_callable=AsyncMock) as mock_reply:

        res = client.post("/api/v1/webhook", json={
            "message": {"chat": {"id": 999}, "text": "note: keep feet high on sled"}
        })
        assert res.status_code == 200
        assert "select or log an exercise first" in mock_reply.call_args[0][1]


def test_webhook_handles_invalid_json_gracefully(client):
    res = client.post(
        "/api/v1/webhook",
        content="not-json",
        headers={"Content-Type": "application/json"},
    )
    assert res.status_code == 200
    assert res.json()["status"] == "error"

def test_get_usda_macros_uses_household_serving_rather_than_100g():
    mock_response = MagicMock()
    mock_response.json.return_value = {
        "foods": [
            {
                "description": "GREEK YOGURT",
                "householdServingFullText": "0.75 cup (170g)",
                "servingSize": 170.0,
                "servingSizeUnit": "g",
                "labelNutrients": {
                    "calories": {"value": 100.0},
                    "protein": {"value": 18.0},
                    "carbohydrates": {"value": 6.0},
                    "fat": {"value": 0.0},
                },
            }
        ]
    }

    mock_http_client = AsyncMock()
    mock_http_client.__aenter__.return_value = mock_http_client
    mock_http_client.__aexit__.return_value = None
    mock_http_client.get.return_value = mock_response

    with patch("httpx.AsyncClient", return_value=mock_http_client):
        options = asyncio.run(bot.get_usda_macros("greek yogurt"))
        assert len(options) == 1
        assert options[0]["serving_size"] == "0.75 cup (170g)"
        assert options[0]["calories"] == 100
        assert options[0]["protein"] == 18.0