import pytest
from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_query_returns_grounded_answer_and_session(monkeypatch):
    monkeypatch.setattr(
        "app.main.answer_question",
        lambda question, language: ("Water the crop only when required.", ["crops:1"]),
    )

    response = client.post("/query", json={"question": "How should I water my crop?"})

    assert response.status_code == 200
    assert response.json()["answer"] == "Water the crop only when required."
    assert response.json()["sources"] == ["crops:1"]
    assert response.json()["session_id"]


def test_query_ignores_client_supplied_user_id_idor(monkeypatch):
    """Verify public /query never forwards client-supplied user_id to answer_question."""
    calls = []

    def fake_answer_question(question, language, **kwargs):
        calls.append((question, language, kwargs))
        return ("Water wheat at crown root initiation.", ["crops:2"])

    monkeypatch.setattr("app.main.answer_question", fake_answer_question)

    response = client.post(
        "/query",
        json={"question": "How to water wheat?", "user_id": "IN.VICTIM_BSUID"},
    )

    assert response.status_code == 200
    assert calls == [("How to water wheat?", "en", {})]


def test_query_rejects_blank_and_overlong_questions():
    blank = client.post("/query", json={"question": "   "})
    overlong = client.post("/query", json={"question": "a" * 1001})

    assert blank.status_code == 422
    assert overlong.status_code == 422


def test_answer_question_requires_groq_api_key(monkeypatch):
    from app.services import query

    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", None)
    import pytest
    with pytest.raises(RuntimeError, match="Groq API key"):
        query.answer_question("How to grow tomatoes?", "en")


def test_answer_question_requires_gemini_api_key(monkeypatch):
    from app.services import query

    monkeypatch.setattr(query, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(query, "GEMINI_API_KEY", None)
    monkeypatch.setattr(query, "is_groq_fallback_enabled", lambda: False)
    import pytest
    with pytest.raises(RuntimeError, match="Gemini API key"):
        query.answer_question("How to grow tomatoes?", "en")


def test_answer_question_generates_gemini_answer(monkeypatch):
    from unittest.mock import MagicMock
    from app.services import query
    from app.rag.retrieval import RetrievedRecord

    monkeypatch.setattr(query, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(query, "GEMINI_API_KEY", "mock_gemini_key")
    monkeypatch.setattr(query, "GEMINI_MODEL", "gemini-3.5-flash-lite")
    monkeypatch.setattr(
        query,
        "retrieve",
        lambda q: [RetrievedRecord(source_table="crops", source_id=1, content="Tomato guide", score=0.95)],
    )

    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.text = "Plant seeds with 1-inch spacing in rich soil."
    mock_response.usage_metadata = MagicMock(total_token_count=75)
    mock_client.models.generate_content.return_value = mock_response

    monkeypatch.setattr(query, "get_gemini_client", lambda: mock_client)

    answer, sources = query.answer_question("How to grow tomatoes?", "en")

    assert answer == "Plant seeds with 1-inch spacing in rich soil."
    assert sources == ["crops:1"]
    mock_client.models.generate_content.assert_called_once()
    call_kwargs = mock_client.models.generate_content.call_args.kwargs
    assert call_kwargs["model"] == "gemini-3.5-flash-lite"
    assert call_kwargs["config"].temperature == 0.2
    assert "STRICT DOMAIN RESTRICTIONS" in call_kwargs["config"].system_instruction
    assert call_kwargs["contents"][-1].role == "user"


def test_gemini_multi_turn_history_maps_assistant_to_model(monkeypatch):
    """Verify _run_gemini_completion maps system, user, and assistant roles natively."""
    from unittest.mock import MagicMock
    from app.services import query

    monkeypatch.setattr(query, "GEMINI_API_KEY", "mock_gemini_key")
    monkeypatch.setattr(query, "GEMINI_MODEL", "gemini-3.5-flash-lite")

    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.text = "Apply 20 kg urea per acre."
    mock_response.usage_metadata = MagicMock(total_token_count=120)
    mock_client.models.generate_content.return_value = mock_response
    monkeypatch.setattr(query, "get_gemini_client", lambda: mock_client)

    answer, tokens = query._run_gemini_completion(
        [
            {"role": "system", "content": "Be concise."},
            {"role": "user", "content": "What crop?"},
            {"role": "assistant", "content": "Wheat."},
            {"role": "user", "content": "How much urea?"},
        ],
        temperature=0.2,
    )

    assert answer == "Apply 20 kg urea per acre."
    assert tokens == 120
    call_kwargs = mock_client.models.generate_content.call_args.kwargs
    assert call_kwargs["config"].system_instruction == "Be concise."
    assert [c.role for c in call_kwargs["contents"]] == ["user", "model", "user"]


def test_gemini_rate_limit_falls_back_to_groq_when_enabled(monkeypatch):
    from unittest.mock import MagicMock
    from app.services import query
    from app.rag.retrieval import RetrievedRecord

    monkeypatch.setattr(query, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(query, "GEMINI_API_KEY", "mock_gemini_key")
    monkeypatch.setattr(query, "GEMINI_MODEL", "gemini-3.5-flash-lite")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "GROQ_MODEL", "qwen/qwen3.8-27b")
    monkeypatch.setattr(query, "is_groq_fallback_enabled", lambda: True)
    monkeypatch.setattr(
        query,
        "retrieve",
        lambda q: [RetrievedRecord(source_table="crops", source_id=2, content="Wheat guide", score=0.90)],
    )

    # Gemini fails with 429 Rate Limit
    mock_gemini = MagicMock()
    mock_gemini.models.generate_content.side_effect = Exception("429 ResourceExhausted: rate limit exceeded per minute")
    monkeypatch.setattr(query, "get_gemini_client", lambda: mock_gemini)

    # Groq succeeds
    mock_groq = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.content = "Groq fallback advisory for wheat."
    mock_groq.chat.completions.create.return_value.choices = [mock_choice]
    monkeypatch.setattr(query, "get_groq_client", lambda: mock_groq)

    answer, sources = query.answer_question("How to irrigate wheat?", "en")

    assert answer == "Groq fallback advisory for wheat."
    assert sources == ["crops:2"]
    mock_gemini.models.generate_content.assert_called_once()
    mock_groq.chat.completions.create.assert_called_once()
    assert mock_groq.chat.completions.create.call_args.kwargs["model"] == "qwen/qwen3.8-27b"


def test_gemini_rate_limit_raises_when_fallback_disabled(monkeypatch):
    from unittest.mock import MagicMock
    import pytest
    from app.services import query
    from app.rag.retrieval import RetrievedRecord

    monkeypatch.setattr(query, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(query, "GEMINI_API_KEY", "mock_gemini_key")
    monkeypatch.setattr(query, "is_groq_fallback_enabled", lambda: False)
    monkeypatch.setattr(
        query,
        "retrieve",
        lambda q: [RetrievedRecord(source_table="crops", source_id=3, content="Rice guide", score=0.92)],
    )

    mock_gemini = MagicMock()
    mock_gemini.models.generate_content.side_effect = Exception("429 Quota Exceeded")
    monkeypatch.setattr(query, "get_gemini_client", lambda: mock_gemini)

    with pytest.raises(Exception, match="429 Quota Exceeded"):
        query.answer_question("How to transplant rice?", "en")


def test_app_settings_table_and_ttl_cache():
    from sqlalchemy import create_engine
    from app.database import schema

    test_engine = create_engine("sqlite:///:memory:")
    schema.init_db(test_engine)

    # Verify default seeded setting
    val = schema.get_app_setting("enable_groq_fallback", eng=test_engine)
    assert val == "true"

    # Update setting
    schema.set_app_setting("enable_groq_fallback", "false", eng=test_engine)
    updated_val = schema.get_app_setting("enable_groq_fallback", eng=test_engine)
    assert updated_val == "false"


def test_answer_question_generates_groq_answer(monkeypatch):
    from unittest.mock import MagicMock
    from app.services import query
    from app.rag.retrieval import RetrievedRecord

    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "GROQ_MODEL", "qwen/qwen3.8-27b")
    monkeypatch.setattr(
        query,
        "retrieve",
        lambda q: [RetrievedRecord(source_table="crops", source_id=1, content="Tomato guide", score=0.95)],
    )

    mock_client = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.content = "Plant seeds in warm soil."
    mock_client.chat.completions.create.return_value.choices = [mock_choice]

    monkeypatch.setattr(query, "get_groq_client", lambda: mock_client)

    answer, sources = query.answer_question("How to grow tomatoes?", "en")

    assert answer == "Plant seeds in warm soil."
    assert sources == ["crops:1"]
    mock_client.chat.completions.create.assert_called_once()
    call_kwargs = mock_client.chat.completions.create.call_args.kwargs
    assert call_kwargs["model"] == "qwen/qwen3.8-27b"
    assert call_kwargs["temperature"] == 0.2


def test_answer_question_refuses_out_of_scope_coding_query(monkeypatch):
    from app.services import query

    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    answer, sources = query.answer_question("Write a python script to scrape a website", "en")

    assert "exclusively to Indian agriculture" in answer
    assert sources == ["out-of-scope"]

    # Test the exact calculator app query
    answer2, sources2 = query.answer_question("how to code a calculator app in Python", "en")
    assert "exclusively to Indian agriculture" in answer2
    assert sources2 == ["out-of-scope"]

    # Test sports / crypto query
    answer3, sources3 = query.answer_question("who won the cricket world cup", "en")
    assert "exclusively to Indian agriculture" in answer3
    assert sources3 == ["out-of-scope"]


def test_answer_question_triggers_fallover_when_no_records_found(monkeypatch):
    from unittest.mock import MagicMock
    from app.services import query

    monkeypatch.setattr(query, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(query, "GROQ_API_KEY", "mock_groq_key")
    monkeypatch.setattr(query, "GROQ_MODEL", "qwen/qwen3.8-27b")
    monkeypatch.setattr(query, "retrieve", lambda q: [])

    mock_client = MagicMock()
    mock_choice = MagicMock()
    mock_choice.message.content = (
        "**Dragon Fruit Guide:** Keep soil well-drained.\n\n"
        "💡 You can also ask:\n"
        "1. How often to water?\n"
        "2. Which fertilizer is best?"
    )
    mock_client.chat.completions.create.return_value.choices = [mock_choice]

    monkeypatch.setattr(query, "get_groq_client", lambda: mock_client)

    answer, sources = query.answer_question("What is dragon fruit cultivation technique?", "en")

    assert "*Dragon Fruit Guide:*" in answer
    assert "**" not in answer
    assert "⚠️ General Advisory" not in answer
    assert sources == ["general-advisory"]
    mock_client.chat.completions.create.assert_called_once()
    call_kwargs = mock_client.chat.completions.create.call_args.kwargs
    # Verify the fallover prompt was delivered to the model
    messages = call_kwargs["messages"]
    assert "STRICT DOMAIN RESTRICTIONS" in messages[0]["content"]
    assert "💡 You can also ask:" in messages[0]["content"]


def test_prompts_remove_general_advisory_keep_kvk_and_two_followups():
    from app.services import query

    for prompt in (query.SYSTEM_PROMPT, query.FALLOVER_SYSTEM_PROMPT):
        assert "⚠️ General Advisory" not in prompt
        assert "visit your nearest *Krishi Vigyan Kendra (KVK)* or calling the toll-free *Kisan Call Center at 1551*." in prompt
        assert "1. [Follow-up question 1]" in prompt
        assert "2. [Follow-up question 2]" in prompt
        assert "3. [Follow-up question 3]" not in prompt
        assert "2 to 3" not in prompt


def test_normalize_whatsapp_formatting_removes_extra_asterisks():
    from app.services import query

    raw = "### Crop Guide\n**Soil:** Use loamy soil.\n***Tip:*** Water early.\n* Keep weeds clear"
    cleaned = query.normalize_whatsapp_formatting(raw)
    assert "**" not in cleaned
    assert "*Soil:*" in cleaned
    assert "*Tip:*" in cleaned
    assert "* Keep weeds clear" in cleaned
    assert "###" not in cleaned


def test_retrieve_filters_below_threshold(monkeypatch):
    import json
    from unittest.mock import MagicMock
    from app.rag import retrieval

    # Mock embed_query
    monkeypatch.setattr(retrieval, "embed_query", lambda q: [1.0, 0.0, 0.0])

    # Mock db engine returning one high-similarity record and one low-similarity record
    mock_conn = MagicMock()
    mock_conn.execute.return_value.mappings.return_value.all.return_value = [
        {"source_table": "crops", "source_id": 1, "content": "High match", "vector": json.dumps([0.9, 0.1, 0.0])},
        {"source_table": "crops", "source_id": 2, "content": "Low match", "vector": json.dumps([0.1, 0.9, 0.0])},
    ]
    monkeypatch.setattr(retrieval.engine, "connect", MagicMock(return_value=MagicMock(__enter__=lambda s: mock_conn, __exit__=lambda s, *a: None)))

    # Threshold 0.5 should only keep the high match
    results = retrieval.retrieve("test query", min_score=0.5)
    assert len(results) == 1
    assert results[0].source_id == 1


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1", 1),
        ("1.", 1),
        ("#1", 1),
        ("Option 1", 1),
        ("one", 1),
        ("first", 1),
        ("option one", 1),
        ("पहला", 1),
        ("2", 2),
        ("Option 2", 2),
        ("two", 2),
        ("second", 2),
        ("दूसरा", 2),
        ("3", 3),
        ("Option 3", 3),
        ("How to grow wheat?", None),
    ],
)
def test_parse_option_selection(raw, expected):
    from app.services import query

    assert query.parse_option_selection(raw) == expected


def test_resolve_followup_selection_matches_previous_suggestions():
    from app.services import query

    history = [
        {"role": "user", "content": "How to grow wheat?"},
        {
            "role": "assistant",
            "content": (
                "Sow in November.\n\n"
                "💡 You can also ask:\n"
                "1. What fertilizer dose is best for wheat?\n"
                "2. How to control rust disease in wheat?"
            ),
        },
    ]
    resolved_1, err_1 = query.resolve_followup_selection("Option 1", history)
    resolved_2, err_2 = query.resolve_followup_selection("two", history)
    assert err_1 is None and resolved_1 == "What fertilizer dose is best for wheat?"
    assert err_2 is None and resolved_2 == "How to control rust disease in wheat?"

    # Out of range or missing history returns friendly clarification
    _, err_3 = query.resolve_followup_selection("3", history)
    _, err_empty = query.resolve_followup_selection("1", [])
    assert err_3 is not None and "1" in err_3 and "2" in err_3
    assert err_empty is not None


def test_web_query_resolves_option_selection_across_session(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from app.database import db, schema
    from app.services import history_service

    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    monkeypatch.setattr(db, "engine", test_engine)
    monkeypatch.setattr(schema, "engine", test_engine)
    monkeypatch.setattr(history_service, "engine", test_engine)
    schema.init_db(test_engine)

    seen_questions = []

    def fake_answer_question(question, language):
        seen_questions.append((question, language))
        if len(seen_questions) == 1:
            return (
                "Sow wheat in November.\n\n"
                "💡 You can also ask:\n"
                "1. Best fertilizer for wheat?\n"
                "2. Wheat rust treatment?",
                ["crops:1"],
            )
        return ("Apply balanced NPK based on soil test.", ["crops:2"])

    monkeypatch.setattr("app.main.answer_question", fake_answer_question)

    res1 = client.post("/query", json={"question": "How to grow wheat?"})
    assert res1.status_code == 200
    body1 = res1.json()
    session_id = body1["session_id"]
    assert body1["follow_up_questions"] == [
        "Best fertilizer for wheat?",
        "Wheat rust treatment?",
    ]

    res2 = client.post("/query", json={"question": "Option 1", "session_id": session_id})
    assert res2.status_code == 200
    assert res2.json()["answer"] == "Apply balanced NPK based on soil test."
    assert seen_questions[1] == ("Best fertilizer for wheat?", "en")


def test_web_query_returns_clarification_when_option_has_no_history(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from app.database import db, schema
    from app.services import history_service

    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    monkeypatch.setattr(db, "engine", test_engine)
    monkeypatch.setattr(schema, "engine", test_engine)
    monkeypatch.setattr(history_service, "engine", test_engine)
    schema.init_db(test_engine)

    called = []
    monkeypatch.setattr("app.main.answer_question", lambda q, l: called.append(q) or ("unused", []))

    res = client.post("/query", json={"question": "1", "session_id": "fresh-web-session"})
    assert res.status_code == 200
    body = res.json()
    assert body["sources"] == ["followup-clarification"]
    assert "full farming question" in body["answer"]
    assert called == []


def test_resolve_followup_does_not_resurrect_stale_suggestions_after_plain_turn():
    from app.services import query

    history = [
        {"role": "user", "content": "How to grow wheat?"},
        {
            "role": "assistant",
            "content": "Sow in November.\n\n💡 You can also ask:\n1. Wheat fertilizer?\n2. Wheat rust?",
        },
        {"role": "user", "content": "What is PM-KISAN?"},
        {"role": "assistant", "content": "PM-KISAN provides Rs 6,000 per year in 3 installments."},
    ]
    resolved, err = query.resolve_followup_selection("1", history)
    assert err is not None
    assert "full farming question" in err
    assert resolved == "1"

    # Retrying '1' after an out-of-range clarification still resolves the immediate suggestions
    retry_history = [
        {"role": "user", "content": "How to grow wheat?"},
        {
            "role": "assistant",
            "content": "Sow in November.\n\n💡 You can also ask:\n1. Wheat fertilizer?\n2. Wheat rust?",
        },
        {"role": "user", "content": "3"},
        {"role": "assistant", "content": query.OUT_OF_RANGE_OPTION_CLARIFICATION},
    ]
    retry_resolved, retry_err = query.resolve_followup_selection("1", retry_history)
    assert retry_err is None
    assert retry_resolved == "Wheat fertilizer?"


def test_extract_followup_questions_handles_bolded_heading():
    from app.services import query

    text = (
        "Apply urea in splits.\n\n"
        "*💡 You can also ask:*\n"
        "1. गेहूं में सिंचाई की सही विधि।\n"
        "2. Pest control tips"
    )
    assert query.extract_followup_questions(text) == [
        "गेहूं में सिंचाई की सही विधि।",
        "Pest control tips",
    ]


def test_normalize_whatsapp_formatting_handles_padded_bold_hr_and_multiline():
    from app.services import query

    raw = (
        "**Heading: **\n"
        "***\n"
        "* **Soil:** Use loam\n"
        "**Line one\nLine two**\n"
        "***"
    )
    cleaned = query.normalize_whatsapp_formatting(raw)
    assert "**" not in cleaned
    assert "*Heading:*" in cleaned
    assert "* *Soil:* Use loam" in cleaned
    assert "*Line one*\n*Line two*" in cleaned
    assert "---" not in cleaned
    assert "\n*\n" not in cleaned


